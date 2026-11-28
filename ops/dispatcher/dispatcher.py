#!/usr/bin/env python3
"""Always-on agent dispatcher for the hackathon repo.

Every POLL_SEC it:
  1. Claims open issues labelled `agent-ready` (implement) or `agent-plan` (split into sub-issues),
     but only if the label was added by someone with write access to the repo.
  2. Runs Claude Code or Gemini CLI headless (ENGINE) on each claimed issue in its own git worktree
     (max MAX_PARALLEL at once, TASK_TIMEOUT_MIN each).
  3. Escalates `needs-human` issues nobody has acted on (Discord ping to backup, then @here).

Needs on PATH: git, gh (authenticated via GH_TOKEN), claude (logged in).
Config via environment (see dispatcher.env.example). Stdlib only.
"""
import json, os, re, subprocess, threading, time, traceback, urllib.request
from datetime import datetime, timezone

REPO = os.environ["REPO"]                                   # owner/name
WORKDIR = os.environ.get("WORKDIR", "/srv/bbh")
MAX_PARALLEL = int(os.environ.get("MAX_PARALLEL", "3"))
TASK_TIMEOUT_MIN = int(os.environ.get("TASK_TIMEOUT_MIN", "45"))
POLL_SEC = int(os.environ.get("POLL_SEC", "60"))
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "")
ESCALATE_MIN = [int(x) for x in os.environ.get("ESCALATE_MIN", "20,45").split(",")]
ONCE = os.environ.get("ONCE") == "1"
ENGINE = os.environ.get("ENGINE", "claude")                # claude | gemini
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-pro-preview")                       # run one cycle and wait for tasks (testing)

CLONE = os.path.join(WORKDIR, "repo")
TREES = os.path.join(WORKDIR, "worktrees")
LOGS = os.path.join(WORKDIR, "logs")
running: dict[int, threading.Thread] = {}
lock = threading.Lock()


def log(msg):
    print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)


def sh(*args, cwd=None, check=True, timeout=120, env=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}… failed: {r.stderr.strip()[:500]}")
    return r.stdout


def gh_json(*args):
    return json.loads(sh("gh", *args) or "null")


def discord(text):
    if not WEBHOOK:
        log(f"(no webhook) {text}")
        return
    body = json.dumps({"content": text[:1900], "allowed_mentions": {"parse": ["everyone", "users", "roles"]}}).encode()
    req = urllib.request.Request(WEBHOOK, data=body, headers={"Content-Type": "application/json", "User-Agent": "bbh-dispatcher"})
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        log(f"discord post failed: {e}")


def comment(n, text):
    sh("gh", "issue", "comment", str(n), "-R", REPO, "-b", text, check=False)


def labeller(n, label):
    """Login of whoever most recently added `label` to issue n."""
    events = gh_json("api", f"repos/{REPO}/issues/{n}/events?per_page=100")
    who = None
    for e in events or []:
        if e.get("event") == "labeled" and e.get("label", {}).get("name") == label:
            who = (e.get("actor") or {}).get("login")
    return who


def can_write(login):
    if not login:
        return False
    perm = sh("gh", "api", f"repos/{REPO}/collaborators/{login}/permission", "--jq", ".permission", check=False).strip()
    return perm in ("admin", "maintain", "write")


def slug(title):
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:40].strip("-") or "task"


def ensure_clone():
    os.makedirs(TREES, exist_ok=True)
    os.makedirs(LOGS, exist_ok=True)
    if not os.path.isdir(os.path.join(CLONE, ".git")):
        sh("gh", "repo", "clone", REPO, CLONE, timeout=300)
    sh("git", "fetch", "--prune", "origin", cwd=CLONE, timeout=300)


IMPLEMENT_PROMPT = """You are an autonomous senior engineer on the hackathon repo {repo}.
Your task is GitHub issue #{n}: "{title}".

Issue body:
---
{body}
---

You are in a fresh git worktree on branch `{branch}` (based on origin/main).
Follow AGENTS.md exactly. In particular:
1. Read AGENTS.md, docs/BRIEF.md and docs/ARCHITECTURE.md first.
2. Implement the issue inside the module it names. Keep the change small.
3. Run ./scripts/check.sh until it passes.
4. Commit, then `git push -u origin {branch}`.
5. Open a PR with `gh pr create -R {repo} --base main --head {branch}`, title prefixed with "#{n}: ",
   body following .github/pull_request_template.md and containing "Closes #{n}". Fill "Made with: claude (dispatcher)".
6. Anything you cannot do or truly verify (real phone/SMS, missing keys, blocked network, accounts,
   decisions): create an issue with `gh issue create -R {repo} --label needs-human --label nh:<phone|keys|review|decision|other>`
   containing what/why/exact test steps/expected result/what it blocks, and mention it in the PR.
7. Never commit secrets. Never push to main.
Finish with a 3-line summary: what changed, PR URL, any needs-human issues."""

PLAN_PROMPT = """You are the planner for the hackathon repo {repo}.
Split GitHub issue #{n} "{title}" into 3-8 small, independent sub-issues that one agent can each finish in under an hour.

Issue body:
---
{body}
---

Read AGENTS.md, docs/BRIEF.md and docs/ARCHITECTURE.md first. For each sub-issue run
`gh issue create -R {repo}` with: a title, the body format of .github/ISSUE_TEMPLATE/task.md
(goal, module, acceptance criteria, contracts touched), "Part of #{n}" at the end, label `todo`,
exactly one lane label (`lane:core`, `lane:experience`, `lane:proof` or `lane:head`, see docs/ROLES.md),
plus label `agent-ready` ONLY if it needs no human (no real phone, no secrets, no design decision).
Order them so contracts/stubs come first. Do not write code. Do not edit files.
Finish by printing the list of created issues with one line each."""


def run_task(n, kind, title, body):
    log_path = os.path.join(LOGS, f"{n}-{kind}-{int(time.time())}.json")
    wt = None
    try:
        if kind == "implement":
            branch = f"{n}-{slug(title)}"
            wt = os.path.join(TREES, branch)
            sh("git", "worktree", "prune", cwd=CLONE)
            if os.path.isdir(wt):
                sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)
            sh("git", "branch", "-D", branch, cwd=CLONE, check=False)
            sh("git", "worktree", "add", "-b", branch, wt, "origin/main", cwd=CLONE)
            prompt = IMPLEMENT_PROMPT.format(repo=REPO, n=n, title=title, body=body or "(empty)", branch=branch)
            cwd = wt
        else:
            prompt = PLAN_PROMPT.format(repo=REPO, n=n, title=title, body=body or "(empty)")
            sh("git", "checkout", "-q", "--detach", "origin/main", cwd=CLONE)
            cwd = CLONE
        log(f"#{n} {kind}: starting {ENGINE}")
        if ENGINE == "gemini":   # dedicated VM + scoped token, so tools are auto-approved
            cmd = ["gemini", "-p", prompt, "-m", GEMINI_MODEL, "--approval-mode", "yolo", "--skip-trust", "--output-format", "json"]
        else:
            cmd = ["claude", "-p", prompt, "--permission-mode", "auto", "--output-format", "json"]
        r = subprocess.run(
            cmd,
            cwd=cwd, capture_output=True, text=True, timeout=TASK_TIMEOUT_MIN * 60,
        )
        with open(log_path, "w") as f:
            f.write(r.stdout or "")
            f.write("\n--- stderr ---\n" + (r.stderr or ""))
        result = ""
        try:
            data = json.loads(r.stdout)
            result = data.get("result") or data.get("response") or ""
            failed = r.returncode != 0 or data.get("is_error") or bool(data.get("error"))
        except Exception:
            failed = True
            result = (r.stdout or r.stderr or "")[-1500:]
        if failed:
            raise RuntimeError(f"{ENGINE} exited {r.returncode}: {result[-800:]}")
        comment(n, f"🤖 Dispatcher finished ({kind}).\n\n{result[:3000]}")
        if kind == "plan":
            sh("gh", "issue", "edit", str(n), "-R", REPO, "--remove-label", "in-progress", check=False)
        log(f"#{n} {kind}: done")
    except subprocess.TimeoutExpired:
        fail(n, kind, f"timed out after {TASK_TIMEOUT_MIN} min")
    except Exception as e:
        fail(n, kind, str(e))
        traceback.print_exc()
    finally:
        if wt:
            sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)
        with lock:
            running.pop(n, None)


def fail(n, kind, why):
    log(f"#{n} {kind}: FAILED {why[:200]}")
    comment(n, f"🤖 Dispatcher could not finish this ({kind}): {why[:1500]}\n\n"
               f"A human needs to look. Fix the issue description and re-add `agent-{'ready' if kind == 'implement' else 'plan'}` to retry.")
    sh("gh", "issue", "edit", str(n), "-R", REPO, "--remove-label", "in-progress",
       "--add-label", "needs-human", "--add-label", "nh:other", check=False)


def claim_new_tasks():
    for label, kind in (("agent-plan", "plan"), ("agent-ready", "implement")):
        issues = gh_json("issue", "list", "-R", REPO, "-l", label, "--state", "open",
                         "--json", "number,title,body,labels", "--limit", "50") or []
        for it in sorted(issues, key=lambda i: i["number"]):
            n = it["number"]
            with lock:
                if n in running or len(running) >= MAX_PARALLEL:
                    continue
            who = labeller(n, label)
            if not can_write(who):
                comment(n, f"🤖 Ignoring `{label}`: it was added by `{who}`, who has no write access.")
                sh("gh", "issue", "edit", str(n), "-R", REPO, "--remove-label", label, check=False)
                continue
            sh("gh", "issue", "edit", str(n), "-R", REPO, "--remove-label", label,
               "--add-label", "in-progress", "--add-label", f"agent:{ENGINE}")
            comment(n, f"🤖 Dispatcher picked this up ({kind}, requested by @{who}). Timeout {TASK_TIMEOUT_MIN} min.")
            t = threading.Thread(target=run_task, args=(n, kind, it["title"], it.get("body", "")), daemon=True)
            with lock:
                running[n] = t
            t.start()


def load_owners():
    try:
        with open(os.path.join(CLONE, "docs", "owners.json")) as f:
            return json.load(f)
    except Exception:
        return {}


def mention(owners, login):
    did = (owners.get("people", {}).get(login) or {}).get("discord_id")
    return f"<@{did}>" if did else f"@{login} (GitHub)"


def escalate():
    owners = load_owners()
    backup = owners.get("backup")
    issues = gh_json("issue", "list", "-R", REPO, "-l", "needs-human", "--state", "open",
                     "--json", "number,title,url,labels,assignees,comments", "--limit", "100") or []
    now = datetime.now(timezone.utc)
    for it in issues:
        labels = {l["name"] for l in it["labels"]}
        if "esc-2" in labels:
            continue
        n = it["number"]
        events = gh_json("api", f"repos/{REPO}/issues/{n}/events?per_page=100") or []
        flagged = [e["created_at"] for e in events if e.get("event") == "labeled" and e["label"]["name"] == "needs-human"]
        if not flagged:
            continue
        since = datetime.fromisoformat(flagged[-1].replace("Z", "+00:00"))
        assignees = {a["login"] for a in it["assignees"]}
        acted = any((not assignees or c["author"]["login"] in assignees)
                    and not c.get("body", "").startswith("🤖")
                    and datetime.fromisoformat(c["createdAt"].replace("Z", "+00:00")) > since
                    for c in it["comments"])
        if acted:
            continue
        age = (now - since).total_seconds() / 60
        if age >= ESCALATE_MIN[1]:
            who = mention(owners, backup) if backup else "@here"
            discord(f"{who} STILL WAITING {int(age)} min — needs human: {it['title']}\n{it['url']}")
            sh("gh", "issue", "edit", str(n), "-R", REPO, "--add-label", "esc-2", check=False)
        elif age >= ESCALATE_MIN[0] and "esc-1" not in labels:
            who = mention(owners, backup) if backup else "@here"
            discord(f"{who} no reaction for {int(age)} min — can you take it? {it['title']}\n{it['url']}")
            sh("gh", "issue", "edit", str(n), "-R", REPO, "--add-label", "esc-1", check=False)


def main():
    log(f"dispatcher for {REPO}: max {MAX_PARALLEL} parallel, timeout {TASK_TIMEOUT_MIN} min, poll {POLL_SEC}s")
    while True:
        try:
            ensure_clone()
            claim_new_tasks()
            escalate()
        except Exception as e:
            log(f"cycle error: {e}")
        if ONCE:
            for t in list(running.values()):
                t.join()
            return
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
