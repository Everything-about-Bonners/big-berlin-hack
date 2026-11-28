#!/usr/bin/env python3
"""Always-on brain for the hackathon repo. Humans only prompt and answer; agents do all code and git.

Every POLL_SEC it:
  1. Issues labelled `agent-plan` / `agent-ready` → planner / implementer agent on that issue's lane
     (lane:head|core|experience|proof). Only if the label was added by someone with write access.
  2. Open PRs → keeps them moving: conflicts and red CI get a fix agent; green PRs get a review agent;
     approved PRs are squash-merged. 2 failed attempts → `needs-human` + `hold`.
  3. `needs-human` issues/PRs where a human replied → follow-up agent acts on the answer.
  4. Idle lanes (autopilot) → lane agent opens its next 1–3 issues from BRIEF/STATUS (once the brief is filled).
  5. Escalates unanswered `needs-human` flags on Discord.

Lanes run on their own engine and credentials (LANES_FILE, JSON):
  {"core": {"engine": "codex", "max": 2, "home": "/srv/bbh/agents/fux4ik"}, ...}
  engine: claude | gemini | codex. home: per-teammate CLI login dir (CLAUDE_CONFIG_DIR / CODEX_HOME).
  Missing lanes default to DEFAULT_ENGINE with max 1.
Needs on PATH: git, gh (GH_TOKEN), and the CLIs used. Stdlib only.
"""
import collections, html, http.server, json, os, re, subprocess, threading, time, traceback, urllib.request
from datetime import datetime, timezone

REPO = os.environ["REPO"]
os.environ["PATH"] = os.path.expanduser("~/.local/bin") + os.pathsep + os.environ.get("PATH", "")
WORKDIR = os.environ.get("WORKDIR", "/srv/bbh")
TASK_TIMEOUT_MIN = int(os.environ.get("TASK_TIMEOUT_MIN", "45"))
POLL_SEC = int(os.environ.get("POLL_SEC", "60"))
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "")
ESCALATE_MIN = [int(x) for x in os.environ.get("ESCALATE_MIN", "20,45").split(",")]
ONCE = os.environ.get("ONCE") == "1"                       # one cycle, wait for tasks (testing)
DEFAULT_ENGINE = os.environ.get("ENGINE", "claude")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-pro-preview")
LANES_FILE = os.environ.get("LANES_FILE", "/etc/bbh/lanes.json")
AUTOPILOT = os.environ.get("AUTOPILOT", "1") == "1"
AUTOPILOT_EVERY_MIN = int(os.environ.get("AUTOPILOT_EVERY_MIN", "20"))
LANE_NAMES = ["head", "core", "experience", "proof"]
APP_URL = os.environ.get("APP_URL", "")
APP_ENV_FILE = os.environ.get("APP_ENV_FILE", "/etc/bbh/app.env")
DASH_PORT = int(os.environ.get("DASH_PORT", "8090"))
QA_EVERY_MIN = int(os.environ.get("QA_EVERY_MIN", "30"))     # at least this often, and after every deploy
QA_MIN_GAP_MIN = int(os.environ.get("QA_MIN_GAP_MIN", "10"))
QA_PYTHON = os.environ.get("QA_PYTHON", "/srv/bbh/venv/bin/python")   # has playwright + chromium

CLONE = os.path.join(WORKDIR, "repo")
TREES = os.path.join(WORKDIR, "worktrees")
LOGS = os.path.join(WORKDIR, "logs")
running: dict[str, tuple[str, str]] = {}      # key -> (lane, branch or "")
last_autopilot: dict[str, float] = {}
lock = threading.Lock()
started: dict[str, float] = {}
events = collections.deque(maxlen=60)
snapshot = {"issues": [], "prs": [], "deploy": "never", "updated": "", "qa": "not run yet"}
DASH_BASE = os.environ.get("DASH_BASE", "/brain")
stream_cv = threading.Condition()
stream_buf = collections.deque(maxlen=3000)   # (seq, task, kind, text)
stream_seq = [0]


def emit(task, kind, text):
    text = (text or "").strip()
    if not text:
        return
    with stream_cv:
        stream_seq[0] += 1
        stream_buf.append((stream_seq[0], task, kind, text[:4000], time.strftime("%H:%M:%S")))
        stream_cv.notify_all()
BOT = "🤖"
COMMENT_RULE = f"Start EVERY GitHub comment you post with {BOT} (that is how humans and bots are told apart)."


# ---------- helpers ----------
def log(msg):
    line = f"{datetime.now():%H:%M:%S} {msg}"
    print(line, flush=True)
    events.appendleft(line)


def sh(*args, cwd=None, check=True, timeout=120, env=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}… failed: {r.stderr.strip()[:500]}")
    return r.stdout


def gh_json(*args):
    return json.loads(sh("gh", *args) or "null")


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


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
    sh("gh", "issue", "comment", str(n), "-R", REPO, "-b", f"{BOT} {text}", check=False)


def edit_labels(n, add=(), remove=()):
    args = ["gh", "issue", "edit", str(n), "-R", REPO]
    for l in add:
        args += ["--add-label", l]
    for l in remove:
        args += ["--remove-label", l]
    sh(*args, check=False)


def labeller(n, label):
    who = None
    for e in gh_json("api", f"repos/{REPO}/issues/{n}/events?per_page=100") or []:
        if e.get("event") == "labeled" and e.get("label", {}).get("name") == label:
            who = (e.get("actor") or {}).get("login")
    return who


def can_write(login):
    if not login:
        return False
    perm = sh("gh", "api", f"repos/{REPO}/collaborators/{login}/permission", "--jq", ".permission", check=False).strip()
    return perm in ("admin", "maintain", "write")


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "task"


def lane_of(labels):
    for l in labels:
        name = l["name"] if isinstance(l, dict) else l
        if name.startswith("lane:") and name[5:] in LANE_NAMES:
            return name[5:]
    return "head"


def lanes_cfg():
    try:
        with open(LANES_FILE) as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    return {ln: {"engine": DEFAULT_ENGINE, "max": 1, **cfg.get(ln, {})} for ln in LANE_NAMES}


def busy(lane):
    with lock:
        return sum(1 for (l, _) in running.values() if l == lane)


def busy_branches():
    with lock:
        return {b for (_, b) in running.values() if b}


def ensure_clone():
    os.makedirs(TREES, exist_ok=True)
    os.makedirs(LOGS, exist_ok=True)
    if not os.path.isdir(os.path.join(CLONE, ".git")):
        sh("gh", "repo", "clone", REPO, CLONE, timeout=300)
    sh("git", "fetch", "--prune", "origin", cwd=CLONE, timeout=300)
    sh("git", "checkout", "-q", "--detach", "origin/main", cwd=CLONE, check=False)


def worktree(branch, new_from_main):
    wt = os.path.join(TREES, branch.replace("/", "_"))
    sh("git", "worktree", "prune", cwd=CLONE)
    if os.path.isdir(wt):
        sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)
    if new_from_main:
        sh("git", "branch", "-D", branch, cwd=CLONE, check=False)
        sh("git", "worktree", "add", "-b", branch, wt, "origin/main", cwd=CLONE)
    else:
        sh("git", "worktree", "add", "-B", branch, wt, f"origin/{branch}", cwd=CLONE)
    return wt


def thread_text(n, is_pr=False):
    kind = "pr" if is_pr else "issue"
    d = gh_json(kind, "view", str(n), "-R", REPO, "--json", "title,body,comments")
    parts = [f"Title: {d['title']}", "Body:", d.get("body") or "(empty)", "", "Comments (oldest first):"]
    for c in d.get("comments", [])[-15:]:
        parts.append(f"- {c['author']['login']} at {c['createdAt']}: {c['body'][:1500]}")
    return "\n".join(parts)


# ---------- running an agent ----------
def agent_cmd(engine, prompt, cwd, out_file):
    if engine == "gemini":
        return ["gemini", "-p", prompt, "-m", GEMINI_MODEL, "--approval-mode", "yolo", "--skip-trust", "--output-format", "stream-json"]
    if engine == "codex":
        return ["codex", "exec", prompt, "-C", cwd, "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check",
                "--json", "-o", out_file]
    return ["claude", "-p", prompt, "--permission-mode", "auto", "--output-format", "stream-json", "--verbose"]


def short(v, n=300):
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    v = str(v)
    return v if len(v) <= n else v[:n] + "…"


def parse_event(engine, ev, task, acc):
    """Turn one JSON line from a CLI into dashboard lines; collect the final answer in acc."""
    t = ev.get("type", "")
    if engine == "claude":
        if t == "assistant":
            for c in ev.get("message", {}).get("content", []):
                if c.get("type") == "thinking":
                    emit(task, "think", c.get("thinking", ""))
                elif c.get("type") == "text":
                    emit(task, "say", c.get("text", ""))
                elif c.get("type") == "tool_use":
                    inp = c.get("input", {})
                    desc = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("url") or inp.get("query") or inp
                    emit(task, "tool", f"{c.get('name')}: {short(desc)}")
        elif t == "user":
            for c in ev.get("message", {}).get("content", []):
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    out = c.get("content")
                    if isinstance(out, list):
                        out = " ".join(x.get("text", "") for x in out if isinstance(x, dict))
                    emit(task, "result", short(out, 240))
        elif t == "result":
            acc["final"] = ev.get("result", "")
            acc["error"] = bool(ev.get("is_error"))
    elif engine == "gemini":
        if t == "message" and ev.get("role") == "assistant":
            acc["text"] = acc.get("text", "") + (ev.get("content") or "")
            acc["buf"] = acc.get("buf", "") + (ev.get("content") or "")
            if "\n" in acc["buf"] or len(acc["buf"]) > 300:
                emit(task, "say", acc["buf"]); acc["buf"] = ""
        elif t == "tool_use":
            emit(task, "tool", f"{ev.get('tool_name')}: {short(ev.get('parameters'))}")
        elif t == "tool_result":
            emit(task, "result", short(ev.get("output") or ev.get("status"), 240))
        elif t == "result":
            emit(task, "say", acc.pop("buf", ""))
            acc["final"] = acc.get("text", "")
            acc["error"] = ev.get("status") not in (None, "success")
        elif t == "error":
            emit(task, "error", short(ev))
    else:  # codex
        item = ev.get("item") or {}
        it = item.get("type", "")
        if t == "item.completed" or t == "item.started":
            if it == "reasoning":
                emit(task, "think", item.get("text", ""))
            elif it == "agent_message":
                emit(task, "say", item.get("text", ""))
            elif it == "command_execution" and t == "item.started":
                emit(task, "tool", f"shell: {short(item.get('command'))}")
            elif it == "command_execution":
                emit(task, "result", short(item.get("aggregated_output"), 240))
            elif it in ("file_change", "web_search", "mcp_tool_call"):
                emit(task, "tool", f"{it}: {short(item)}")
        elif t == "error" or t == "turn.failed":
            emit(task, "error", short(ev))


NOISE = re.compile(r"^(Warning:|YOLO mode|Ripgrep|Loaded cached|Data collection|\[STARTUP\])")


def run_agent(lane, prompt, cwd, tag):
    """Run the lane's engine headless, streaming its events to the dashboard. Returns (ok, text)."""
    tag = re.sub(r"[^a-zA-Z0-9_-]", "_", str(tag))
    cfg = lanes_cfg()[lane]
    engine = cfg["engine"]
    task = threading.current_thread().name
    env = dict(os.environ)
    if cfg.get("home"):
        if engine == "claude":
            env["CLAUDE_CONFIG_DIR"] = os.path.join(cfg["home"], ".claude")
        elif engine == "codex":
            env["CODEX_HOME"] = os.path.join(cfg["home"], ".codex")
    stamp = int(time.time())
    out_file = os.path.join(LOGS, os.path.basename(f"{tag}-{stamp}.last.txt"))
    log(f"{tag}: {engine} on lane {lane}")
    emit(task, "start", f"{tag} · {engine} · lane {lane}")
    p = subprocess.Popen(agent_cmd(engine, prompt, cwd, out_file), cwd=cwd, env=env, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1)
    killer = threading.Timer(TASK_TIMEOUT_MIN * 60, p.kill)
    killer.start()
    acc = {}
    with open(os.path.join(LOGS, os.path.basename(f"{tag}-{stamp}.log")), "w") as f:
        for line in p.stdout:
            f.write(line)
            line = line.strip()
            if not line:
                continue
            try:
                parse_event(engine, json.loads(line), task, acc)
            except ValueError:
                if not NOISE.match(line):
                    emit(task, "raw", short(line, 240))
            except Exception as e:
                emit(task, "raw", f"(parse) {e}")
    p.wait()
    timed_out = not killer.is_alive() and p.returncode != 0
    killer.cancel()
    if timed_out:
        emit(task, "error", f"timed out after {TASK_TIMEOUT_MIN} min")
        raise subprocess.TimeoutExpired(engine, TASK_TIMEOUT_MIN * 60)
    if engine == "codex":
        acc["final"] = open(out_file).read() if os.path.exists(out_file) else ""
    ok = p.returncode == 0 and not acc.get("error")
    emit(task, "end", f"{'finished' if ok else 'FAILED'} (exit {p.returncode})")
    return ok, acc.get("final", "") or acc.get("text", "")


def spawn(key, lane, branch, fn, *args):
    with lock:
        running[key] = (lane, branch)
        started[key] = time.time()

    def wrap():
        try:
            fn(*args)
        except Exception as e:
            log(f"{key}: crashed {e}")
            traceback.print_exc()
        finally:
            with lock:
                running.pop(key, None)
                started.pop(key, None)
    threading.Thread(target=wrap, daemon=True, name=key).start()


# ---------- prompts ----------
COMMON = f"""Follow AGENTS.md and docs/ROLES.md exactly. Never push to main. Never commit secrets. {COMMENT_RULE}
Anything you cannot do or truly verify (real phone/SMS, missing keys, accounts, blocked network, product decisions):
create an issue with `gh issue create -R {{repo}} --label needs-human --label nh:<phone|keys|review|decision|other> --label lane:<lane>`
with what/why/exact test steps/expected result/what it blocks. Then continue with what you can do."""

IMPLEMENT_PROMPT = """You are an autonomous senior engineer (lane: {lane}) on {repo}. Task: GitHub issue #{n}.

{thread}

You are in a fresh git worktree on branch `{branch}` (from origin/main).
1. Read AGENTS.md, docs/BRIEF.md, docs/ARCHITECTURE.md, docs/ROLES.md first.
2. Implement the issue inside its lane's modules. Keep the change small and working.
3. Run ./scripts/check.sh until it passes. Update docs/STATUS.md with one line on what now works.
4. Commit, `git push -u origin {branch}`, then `gh pr create -R {repo} --base main --head {branch}`
   titled "#{n}: <title>", body per .github/pull_request_template.md with "Closes #{n}".
""" + COMMON + "\nFinish with 3 lines: what changed, PR URL, needs-human issues."

PLAN_PROMPT = """You are the planner (lane: {lane}) for {repo}. Split issue #{n} into 3-8 small independent
sub-issues that one agent can finish in under an hour each.

{thread}

Read AGENTS.md, docs/BRIEF.md, docs/ARCHITECTURE.md, docs/ROLES.md first. For each sub-issue run
`gh issue create -R {repo}` with title, body in the format of .github/ISSUE_TEMPLATE/task.md, "Part of #{n}",
labels `todo`, exactly one lane label (lane:head for infra/deploy/merging, lane:core, lane:experience, lane:proof),
and `agent-ready` unless it needs a human. Contracts/stubs first. Do not write code or edit files.
""" + COMMON + "\nFinish with the list of created issues."

FIX_PROMPT = """You are fixing PR #{n} on {repo} (branch `{branch}`, you are in a worktree of it).
Problem: {problem}

{thread}

- Merge conflict: `git fetch origin && git rebase origin/main`, resolve keeping both sides' intent, run ./scripts/check.sh.
- Failing CI: reproduce with ./scripts/check.sh and fix the cause (not the test).
- Review comments: address every point.
Then `git push --force-with-lease origin {branch}`. Do not open a new PR. Comment on the PR what you fixed.
""" + COMMON

REVIEW_PROMPT = """You are the senior reviewer for {repo}. Review PR #{n}. Use `gh pr view {n} -R {repo}` and
`gh pr diff {n} -R {repo}`; read docs/BRIEF.md, docs/ARCHITECTURE.md, .claude/agents/reviewer.md. Do NOT edit files or push.
Block only for real problems: leaked secrets, broken contracts, bugs on the demo path, claims that something works
that was not verified, missing README partner-tech entry for a partner API it touches, or changes far outside its lane.
End your answer with exactly one final line: `VERDICT: APPROVE` or `VERDICT: CHANGES - <short reason>`.
If CHANGES, list concrete fixes above that line."""

FOLLOWUP_PROMPT = """A human wrote to you (an answer to a needs-human item, or a comment mentioning @brain) on {repo}: {kind} #{n}.
Act on their latest comment.

{thread}

- If it resolves the item: comment what happens next and close it (`gh issue close` / for a PR remove labels
  `needs-human` and `hold` with `gh pr edit`). If code work follows, do it: {code_hint}
- If you still need something from a human: ask ONE precise question in a comment and keep the label.
""" + COMMON

AUTOPILOT_PROMPT = """You are the autopilot for lane `{lane}` on {repo}. The lane has no open agent work.
Read docs/BRIEF.md, docs/ARCHITECTURE.md, docs/ROLES.md, docs/STATUS.md, and the open issues and PRs
(`gh issue list -R {repo}`, `gh pr list -R {repo}`). Decide the 1-3 most valuable next steps for this lane toward the
demo script in BRIEF.md (demo path first, then robustness, then polish). For each, create an issue with
`gh issue create -R {repo}` using .github/ISSUE_TEMPLATE/task.md, labels `todo`, `lane:{lane}`, and `agent-ready`
unless it needs a human. Do not duplicate existing issues. If the lane is truly done, create nothing and say so.
Do not write code. """ + COMMON


KICKOFF_PROMPT = """You are the head architect of a 4-person hackathon team on {repo}. Submission: Sunday 14:00.
The team lead wrote this idea:

{thread}

You are in a worktree on branch `{branch}` from origin/main. Turn the idea into a buildable plan and skeleton:
1. Read AGENTS.md, docs/ROLES.md, docs/partners/README.md and the existing docs/BRIEF.md + docs/ARCHITECTURE.md templates.
2. Fill docs/BRIEF.md completely (one sentence, user/problem with a sourced number if you can, track scoring we
   optimise for, at least 4 partner technologies each doing real work, 5-minute demo script with ONE wow moment, out of scope).
3. Fill docs/ARCHITECTURE.md: modules with paths, each mapped to exactly one lane (core / experience / proof; infra and
   deployment belong to head), API contracts between modules (endpoints + JSON), env vars, deployment.
4. Scaffold a minimal RUNNING skeleton with stubs that satisfy the contracts (pick a simple stack, e.g. FastAPI + a
   static or Vite frontend served by it). The app must listen on port 8000 inside docker.
   Add Dockerfile + docker-compose.yml (service on host port 8000, env_file: /etc/bbh/app.env if present),
   scripts/deploy.sh (idempotent: `docker compose up -d --build`, then wait for http://localhost:8000 to answer),
   extend scripts/check.sh to lint/test the stack fast, list new env vars in .env.example.
5. ./scripts/check.sh must pass. Commit, push, open a PR "Kickoff: <name>" with "Closes #{n}".
6. Create one epic issue per lane (core, experience, proof, and head if needed): `gh issue create -R {repo}` with
   a goal, the modules/paths it owns, the demo steps it serves, and acceptance criteria; labels `epic`,
   `lane:<lane>`, `waiting-kickoff`. Do NOT add agent-plan; the brain releases them after this PR merges.
""" + COMMON + "\nFinish with: PR URL, epic URLs, the demo wow moment in one line."


QA_PROMPT = """You are the QA engineer for {repo}. The live app is at {app} (deployed from main@{sha}).
Goal: find what is broken for a real user, fix small safe things, and ticket the rest. Be fast (aim < 20 min).

1. Read docs/BRIEF.md (demo script), docs/ARCHITECTURE.md (API contracts), docs/STATUS.md.
2. Test the LIVE app, not the code:
   - API: hit every contract endpoint in ARCHITECTURE.md with realistic data, starting with the demo question
     "I moved from Bonn to Berlin. How do I register?". Check status codes, response shape, that every checklist item
     has a working official source link (HTTP 200), and response times (> 30 s is a bug).
   - UI: write and run a Playwright script with `{qa_python}` (Chromium is installed): open {app} at 390x844 (phone) and
     1280x800, walk the demo script step by step (type the question, wait for the checklist, open the form, fill it,
     preview the PDF, secure page). Collect console errors, failed network requests, overflow/clipped text, dead buttons.
     Save screenshots under /tmp/qa-{sha}/ and mention what they show.
3. For each problem, first check open issues with label `qa` (`gh issue list -R {repo} -l qa`) to avoid duplicates.
   - SMALL + SAFE (a few lines, obvious cause, no API contract/data model/security/secrets change, tests still pass):
     fix it in this worktree (branch `{branch}`), run ./scripts/check.sh, commit. Put all safe fixes of this run into ONE PR:
     `git push -u origin {branch}` then `gh pr create -R {repo} --base main --head {branch} --title "QA fix: <summary>"
     --label lane:head --body "<what was broken, how verified, Closes #.. if any>"`.
   - Anything else: `gh issue create -R {repo}` titled "Bug: <symptom>", labels `qa`, `agent-ready`, and the lane that owns it
     (lane:core backend/AI, lane:experience UI, lane:proof tests/docs, lane:head infra/deploy). Body: steps to reproduce on the
     live app, expected vs actual, evidence (status code, console error, screenshot description).
   Never create needs-human issues for bugs; only for something that truly needs a person (a real phone, an account).
4. Update the single issue titled "QA status" (create it with label `qa-report` if missing) with `gh issue edit --body-file`:
   date/time, sha, a table of demo steps with ✅/❌, bugs found (links), fixes made (PR link), overall verdict in one line.
""" + COMMON + "\nFinish with: verdict, bugs ticketed, PR URL (if any)."


# ---------- tasks ----------
def task_issue(n, kind, lane, branch):
    wt = None
    try:
        thread = thread_text(n)
        if kind == "kickoff":
            wt = worktree(branch, new_from_main=True)
            prompt = KICKOFF_PROMPT.format(repo=REPO, n=n, thread=thread, branch=branch)
            cwd = wt
        elif kind == "implement":
            wt = worktree(branch, new_from_main=True)
            prompt = IMPLEMENT_PROMPT.format(repo=REPO, n=n, lane=lane, thread=thread, branch=branch)
            cwd = wt
        else:
            prompt = PLAN_PROMPT.format(repo=REPO, n=n, lane=lane, thread=thread)
            cwd = CLONE
        ok, text = run_agent(lane, prompt.replace("{repo}", REPO), cwd, f"i{n}-{kind}")
        if not ok:
            raise RuntimeError(text[-800:])
        comment(n, f"Done ({kind}, lane {lane}).\n\n{text[:3000]}")
        if kind == "plan":
            edit_labels(n, remove=["in-progress"])
    except subprocess.TimeoutExpired:
        flag(n, f"{kind} timed out after {TASK_TIMEOUT_MIN} min", lane)
    except Exception as e:
        flag(n, f"{kind} failed: {e}", lane)
    finally:
        if wt:
            sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)


def flag(n, why, lane, is_pr=False):
    log(f"#{n}: needs human: {why[:200]}")
    comment(n, f"I could not finish this: {why[:1500]}\n\nReply here with guidance and I'll continue.")
    if is_pr:
        sh("gh", "pr", "edit", str(n), "-R", REPO, "--add-label", "needs-human", "--add-label", "nh:review",
           "--add-label", "hold", check=False)
    else:
        edit_labels(n, add=["needs-human", "nh:other", f"lane:{lane}"], remove=["in-progress"])


def task_fix(n, branch, problem, lane):
    wt = None
    try:
        wt = worktree(branch, new_from_main=False)
        prompt = FIX_PROMPT.format(repo=REPO, n=n, branch=branch, problem=problem, thread=thread_text(n, True))
        ok, text = run_agent(lane, prompt.replace("{repo}", REPO), wt, f"pr{n}-fix")
        if not ok:
            raise RuntimeError(text[-800:])
    except Exception as e:
        flag(n, f"fix failed: {e}", lane, is_pr=True)
    finally:
        if wt:
            sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)


def task_review(n, branch, head_sha, lane):
    ok, text = run_agent("head", REVIEW_PROMPT.format(repo=REPO, n=n), CLONE, f"pr{n}-review")
    if not ok:
        flag(n, f"review failed: {text[-500:]}", lane, is_pr=True)
        return
    verdict = (text.strip().splitlines() or [""])[-1]
    if verdict.startswith("VERDICT: APPROVE"):
        out = subprocess.run(["gh", "pr", "merge", str(n), "-R", REPO, "--squash", "--delete-branch",
                              "--match-head-commit", head_sha], capture_output=True, text=True)
        if out.returncode == 0:
            log(f"PR #{n} merged")
            sh("gh", "pr", "comment", str(n), "-R", REPO, "-b", f"{BOT} Reviewed and merged.\n\n{text[:2000]}", check=False)
        else:
            log(f"PR #{n} merge failed: {out.stderr[:200]}")
    else:
        sh("gh", "pr", "comment", str(n), "-R", REPO, "-b", f"{BOT} Review: changes needed.\n\n{text[:3000]}", check=False)
        labels = {l["name"] for l in gh_json("pr", "view", str(n), "-R", REPO, "--json", "labels")["labels"]}
        k = sum(1 for l in labels if l.startswith("attempt-"))
        if k >= 2:
            flag(n, f"reviewer still not satisfied after 2 rounds: {verdict}", lane, is_pr=True)
            return
        sh("gh", "pr", "edit", str(n), "-R", REPO, "--add-label", f"attempt-{k + 1}", check=False)
        task_fix(n, branch, f"Reviewer asked for changes: {verdict}", lane)


def task_followup(n, is_pr, lane, branch):
    wt = None
    try:
        cwd = CLONE
        hint = "work on a new branch `<n>-<slug>` from origin/main and open a PR (Closes #N)."
        if is_pr and branch:
            wt = worktree(branch, new_from_main=False)
            cwd = wt
            hint = f"you are in a worktree of the PR branch `{branch}`; commit and `git push origin {branch}`."
        prompt = FOLLOWUP_PROMPT.format(repo=REPO, n=n, kind="PR" if is_pr else "issue",
                                        thread=thread_text(n, is_pr), code_hint=hint)
        ok, text = run_agent(lane, prompt.replace("{repo}", REPO), cwd, f"{'pr' if is_pr else 'i'}{n}-followup")
        if ok and is_pr:
            sh("gh", "pr", "edit", str(n), "-R", REPO, "--remove-label", "hold", "--remove-label", "attempt-1",
               "--remove-label", "attempt-2", "--remove-label", "needs-human", "--remove-label", "nh:review", check=False)
        comment(n, f"Follow-up {'done' if ok else 'failed'}.\n\n{text[:2000]}")
    finally:
        if wt:
            sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)


def task_qa(sha):
    branch = f"qa-{sha[:7]}-{int(time.time()) % 100000}"
    wt = None
    try:
        wt = worktree(branch, new_from_main=True)
        prompt = QA_PROMPT.format(repo=REPO, app=APP_URL, sha=sha[:7], branch=branch, qa_python=QA_PYTHON)
        ok, text = run_agent("head", prompt.replace("{repo}", REPO), wt, f"qa-{sha[:7]}")
        snapshot["qa"] = f"{datetime.now():%H:%M} {'ok' if ok else 'failed'}: {(text or '').strip().splitlines()[0][:140] if text else ''}"
        log(f"qa {sha[:7]}: {'done' if ok else 'failed'}")
    finally:
        last_qa["t"] = time.time()
        if wt:
            sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)


last_qa = {"t": 0.0, "sha": ""}


def qa(cfg):
    if not APP_URL or not os.path.exists(STATE_FILE):
        return
    sha = open(STATE_FILE).read().strip()
    since = (time.time() - last_qa["t"]) / 60
    with lock:
        if "qa" in running or "deploy" in running:
            return
    new_deploy = sha != last_qa["sha"] and since >= QA_MIN_GAP_MIN
    if not (new_deploy or since >= QA_EVERY_MIN) or busy("head") >= cfg["head"]["max"]:
        return
    if "FAILED" in snapshot.get("deploy", ""):
        return                                      # a failed deploy already has its own fix ticket
    last_qa["sha"] = sha
    spawn("qa", "head", "", task_qa, sha)


def task_autopilot(lane):
    ok, text = run_agent(lane, AUTOPILOT_PROMPT.format(repo=REPO, lane=lane).replace("{repo}", REPO), CLONE, f"auto-{lane}")
    log(f"autopilot {lane}: {'ok' if ok else 'failed'} {text[:200]!r}")


# ---------- loops ----------
def triage_unlabeled(cfg):
    """Issues humans open on GitHub without labels would sit forever: send them to the planner."""
    rows = gh_json("issue", "list", "-R", REPO, "--state", "open", "--json", "number,labels,author", "--limit", "100") or []
    for it in rows:
        if it["labels"] or not can_write((it.get("author") or {}).get("login")):
            continue
        edit_labels(it["number"], add=["agent-plan", "lane:head"])
        comment(it["number"], "No labels found, so I'm planning this and routing the parts to the right lanes.")
        log(f"triaged #{it['number']}")


def claim_issues(cfg):
    for label, kind in (("brain-kickoff", "kickoff"), ("agent-plan", "plan"), ("agent-ready", "implement")):
        issues = gh_json("issue", "list", "-R", REPO, "-l", label, "--state", "open",
                         "--json", "number,title,labels", "--limit", "50") or []
        for it in sorted(issues, key=lambda i: i["number"]):
            n, lane = it["number"], ("head" if kind == "kickoff" else lane_of(it["labels"]))
            key = f"i{n}"
            with lock:
                if key in running:
                    continue
            if busy(lane) >= cfg[lane]["max"]:
                continue
            who = labeller(n, label)
            if not can_write(who):
                comment(n, f"Ignoring `{label}`: added by `{who}`, who has no write access.")
                edit_labels(n, remove=[label])
                continue
            edit_labels(n, add=["in-progress", f"agent:{cfg[lane]['engine']}"] + (["kickoff"] if kind == "kickoff" else []),
                        remove=[label])
            comment(n, f"Picked up ({kind}, lane {lane}, {cfg[lane]['engine']}, requested by @{who}).")
            branch = f"{n}-{slug(it['title'])}" if kind in ("implement", "kickoff") else ""
            spawn(key, lane, branch, task_issue, n, kind, lane, branch)


def ci_state(sha):
    runs = gh_json("api", f"repos/{REPO}/actions/runs?head_sha={sha}&per_page=50") or {}
    runs = [r for r in runs.get("workflow_runs", []) if r.get("event") in ("pull_request", "push")]
    if not runs:
        return "pending"
    if any(r["status"] != "completed" for r in runs):
        return "pending"
    if any(r["conclusion"] in ("failure", "timed_out", "cancelled", "startup_failure", "action_required") for r in runs):
        return "failure"
    return "success"


def checks_state(rollup):
    if not rollup:
        return "pending"
    state = "success"
    for c in rollup:
        if c.get("__typename") == "StatusContext":
            s = c.get("state", "")
            if s in ("FAILURE", "ERROR"):
                return "failure"
            if s == "PENDING":
                state = "pending"
        else:
            if c.get("status") != "COMPLETED":
                state = "pending"
            elif c.get("conclusion") in ("FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"):
                return "failure"
    return state


def manage_prs(cfg):
    prs = gh_json("pr", "list", "-R", REPO, "--state", "open", "--json",
                  "number,headRefName,headRefOid,isDraft,mergeable,labels", "--limit", "50") or []
    branches = busy_branches()
    for pr in prs:
        n, branch = pr["number"], pr["headRefName"]
        labels = {l["name"] for l in pr["labels"]}
        lane = lane_of(pr["labels"])
        if pr["isDraft"] or "hold" in labels or branch in branches:
            continue
        key = f"pr{n}"
        with lock:
            if key in running:
                continue
        attempts = sum(1 for l in labels if l.startswith("attempt-"))
        if pr["mergeable"] == "UNKNOWN":      # GitHub computes this lazily; asking per PR triggers it
            pr["mergeable"] = (gh_json("pr", "view", str(n), "-R", REPO, "--json", "mergeable") or {}).get("mergeable", "UNKNOWN")
            if pr["mergeable"] == "UNKNOWN":
                continue
        state = ci_state(pr["headRefOid"])
        problem = None
        if pr["mergeable"] == "CONFLICTING":
            problem = "merge conflict with main"
        elif state == "failure":
            problem = "CI checks are failing (see `gh pr checks`)"
        if problem == "merge conflict with main":   # main moved; not the PR's fault, never ask a human
            if busy(lane) >= cfg[lane]["max"]:
                continue
            spawn(key, lane, branch, task_fix, n, branch, problem, lane)
            continue
        if problem:
            if attempts >= 2:
                flag(n, f"still blocked after 2 automatic attempts: {problem}", lane, is_pr=True)
                continue
            if busy(lane) >= cfg[lane]["max"]:
                continue
            sh("gh", "pr", "edit", str(n), "-R", REPO, "--add-label", f"attempt-{attempts + 1}", check=False)
            spawn(key, lane, branch, task_fix, n, branch, problem, lane)
        elif state == "success" and pr["mergeable"] == "MERGEABLE":
            if busy("head") >= cfg["head"]["max"]:
                continue
            spawn(key, "head", branch, task_review, n, branch, pr["headRefOid"], lane)


UNHOLD_LABELS = ("hold", "attempt-1", "attempt-2", "needs-human", "nh:review")
GH_TIMEOUT = 30                                  # seconds per gh call in the un-hold pass
_bot_login = []


def bot_login():
    """GitHub login the dispatcher acts as (BOT_LOGIN env, else whoever GH_TOKEN belongs to)."""
    if not _bot_login:
        _bot_login.append(os.environ.get("BOT_LOGIN") or
                          sh("gh", "api", "user", "--jq", ".login", timeout=GH_TIMEOUT).strip())
    return _bot_login[0]


def should_unhold(pr, hold_time, hold_actor, bot):
    """Pure decision: put a held PR back into the review loop? Returns (yes, reason).

    pr: dict from `gh pr view --json labels,isDraft,mergeable,statusCheckRollup,commits,latestReviews,reviewDecision`.
    hold_time / hold_actor: when and by whom the newest `hold` label was added (None if unknown).
    """
    labels = {l["name"] for l in pr.get("labels") or []}
    if "hold" not in labels:
        return False, "not held"
    if pr.get("isDraft"):
        return False, "draft"
    open_q = sorted(l for l in labels if l.startswith("nh:") and l != "nh:review")
    if open_q:
        return False, f"open human question ({', '.join(open_q)})"
    if not hold_time or not hold_actor:
        return False, "hold event unknown"
    if hold_actor != bot:
        return False, f"held by human {hold_actor}"
    if pr.get("mergeable") != "MERGEABLE":
        return False, f"mergeable={pr.get('mergeable')}"
    if checks_state(pr.get("statusCheckRollup")) != "success":
        return False, "checks not green"
    if pr.get("reviewDecision") == "CHANGES_REQUESTED" or any(
            r.get("state") == "CHANGES_REQUESTED" for r in pr.get("latestReviews") or []):
        return False, "changes requested in review"
    commits = pr.get("commits") or []
    pushed = commits[-1].get("committedDate") if commits else None
    if not pushed or ts(pushed) <= hold_time:
        return False, "no new commit since hold"
    return True, "branch updated and green"


def last_hold(n):
    """(time, login): time of the newest `hold` or `needs-human` label event on #n, login of who added
    the newest `hold`. (None, None) if #n was never held."""
    rows = [r.split() for r in sh(
        "gh", "api", "--paginate", f"repos/{REPO}/issues/{n}/events?per_page=100", "--jq",
        '.[] | select(.event == "labeled" and (.label.name == "hold" or .label.name == "needs-human"))'
        ' | "\\(.created_at) \\(.actor.login) \\(.label.name)"', timeout=GH_TIMEOUT).splitlines() if r.strip()]
    holds = [r for r in rows if len(r) == 3 and r[2] == "hold"]
    if not holds:
        return None, None
    return max(ts(r[0]) for r in rows if len(r) == 3), holds[-1][1]


def unhold_prs(cfg):
    """Held PRs fixed outside the follow-up path (rebase issue, human, integrator) go back into review."""
    prs = gh_json("pr", "list", "-R", REPO, "-l", "hold", "--state", "open", "--json", "number,isDraft",
                  "--limit", "50") or []
    for p in prs:
        n = p["number"]
        if p["isDraft"]:
            continue
        with lock:
            if f"pr{n}" in running or f"f{n}" in running:
                continue
        try:
            pr = json.loads(sh("gh", "pr", "view", str(n), "-R", REPO, "--json",
                               "labels,isDraft,mergeable,statusCheckRollup,commits,latestReviews,reviewDecision",
                               timeout=GH_TIMEOUT) or "null") or {}
            hold_time, hold_actor = last_hold(n)
            ok, why = should_unhold(pr, hold_time, hold_actor, bot_login())
            if not ok:
                continue
            args = ["gh", "pr", "edit", str(n), "-R", REPO]
            for l in UNHOLD_LABELS:
                args += ["--remove-label", l]
            sh(*args, timeout=GH_TIMEOUT)
            sh("gh", "pr", "comment", str(n), "-R", REPO, "-b",
               f"{BOT} Un-held: branch was updated and is green, back in review.", timeout=GH_TIMEOUT)
            log(f"PR #{n} un-held ({why})")
        except Exception as e:
            log(f"unhold PR #{n} skipped: {e}")


def answered(items, since_label_events):
    """Yield items where the newest human comment is newer than the newest bot comment and the flag."""
    for it in items:
        flagged = since_label_events(it["number"])
        human = [ts(c["createdAt"]) for c in it["comments"] if not c["body"].startswith(BOT)]
        bot = [ts(c["createdAt"]) for c in it["comments"] if c["body"].startswith(BOT)]
        if human and (not flagged or max(human) > flagged) and (not bot or max(human) > max(bot)):
            yield it


def flag_time(n):
    times = [ts(e["created_at"]) for e in gh_json("api", f"repos/{REPO}/issues/{n}/events?per_page=100") or []
             if e.get("event") == "labeled" and e["label"]["name"] == "needs-human"]
    return times[-1] if times else None


def mentioned(items):
    """Items whose newest human comment mentions @brain and is newer than the newest bot comment."""
    for it in items:
        human = [c for c in it["comments"] if not c["body"].startswith(BOT)]
        bot = [ts(c["createdAt"]) for c in it["comments"] if c["body"].startswith(BOT)]
        if human and "@brain" in human[-1]["body"].lower() and (not bot or ts(human[-1]["createdAt"]) > max(bot)):
            yield it


def followups(cfg):
    issues = gh_json("issue", "list", "-R", REPO, "-l", "needs-human", "--state", "open",
                     "--json", "number,labels,comments", "--limit", "50") or []
    prs = gh_json("pr", "list", "-R", REPO, "-l", "needs-human", "--state", "open",
                  "--json", "number,labels,comments,headRefName", "--limit", "50") or []
    all_issues = gh_json("issue", "list", "-R", REPO, "--state", "open",
                         "--json", "number,labels,comments", "--limit", "100") or []
    all_prs = gh_json("pr", "list", "-R", REPO, "--state", "open",
                      "--json", "number,labels,comments,headRefName", "--limit", "50") or []
    todo = {}
    for is_pr, items in ((False, list(answered(issues, flag_time)) + list(mentioned(all_issues))),
                         (True, list(answered(prs, flag_time)) + list(mentioned(all_prs)))):
        for it in items:
            todo[it["number"]] = (is_pr, it)
    for n, (is_pr, it) in todo.items():
        lane = lane_of(it["labels"])
        key = f"f{n}"
        with lock:
            if key in running or f"pr{n}" in running or f"i{n}" in running:
                continue
        if busy(lane) >= cfg[lane]["max"]:
            continue
        spawn(key, lane, it.get("headRefName", "") if is_pr else "", task_followup,
              n, is_pr, lane, it.get("headRefName", ""))


def brief_ready():
    try:
        s = open(os.path.join(CLONE, "docs", "BRIEF.md")).read()
        return "<!-- e.g." not in s and len(s) > 800
    except Exception:
        return False


def autopilot(cfg):
    if not AUTOPILOT or not brief_ready():
        return
    issues = gh_json("issue", "list", "-R", REPO, "--state", "open", "--json", "number,labels", "--limit", "200") or []
    for lane in LANE_NAMES:
        if busy(lane) or time.time() - last_autopilot.get(lane, 0) < AUTOPILOT_EVERY_MIN * 60:
            continue
        open_work = [i for i in issues if lane_of(i["labels"]) == lane and
                     {l["name"] for l in i["labels"]} & {"agent-ready", "in-progress", "agent-plan"}]
        if open_work:          # lane still has agent work queued or running
            continue
        last_autopilot[lane] = time.time()
        spawn(f"auto-{lane}", lane, "", task_autopilot, lane)


def release_epics(cfg):
    waiting = gh_json("issue", "list", "-R", REPO, "-l", "waiting-kickoff", "--state", "open",
                      "--json", "number,title,url,labels", "--limit", "20") or []
    if not waiting:
        return
    if gh_json("issue", "list", "-R", REPO, "-l", "kickoff", "--state", "open", "--json", "number"):
        return                                   # kickoff PR not merged yet
    owners = load_owners()
    lines = []
    for ep in waiting:
        lane = lane_of(ep["labels"])
        edit_labels(ep["number"], add=["agent-plan"], remove=["waiting-kickoff"])
        who = ", ".join(owners.get("lanes", {}).get(lane, [])) or "team"
        lines.append(f"- **{lane}** ({who}): {ep['title']} {ep['url']}")
    discord("Kickoff merged. Architecture is on main and the brain is planning each lane now. "
            "Lanes are OPEN, start prompting your agents on your lane's issues:\n" + "\n".join(lines)
            + (f"\nApp: {APP_URL}  Brain: {APP_URL}/brain" if APP_URL else ""))
    log("epics released")


DEPLOY_DIR = os.path.join(WORKDIR, "deploy")
STATE_FILE = os.path.join(WORKDIR, "deployed_sha")


def deploy_if_needed(cfg):
    sha = sh("git", "rev-parse", "origin/main", cwd=CLONE).strip()
    last = open(STATE_FILE).read().strip() if os.path.exists(STATE_FILE) else ""
    with lock:
        if sha == last or "deploy" in running:
            return
    if not os.path.exists(os.path.join(CLONE, "scripts", "deploy.sh")):
        return
    spawn("deploy", "deploy", "", task_deploy, sha)


def task_deploy(sha):
    if not os.path.isdir(os.path.join(DEPLOY_DIR, ".git")):
        sh("git", "clone", "-q", os.path.join(CLONE), DEPLOY_DIR, timeout=300)
        sh("git", "remote", "set-url", "origin", f"https://github.com/{REPO}.git", cwd=DEPLOY_DIR)
    sh("git", "fetch", "-q", "origin", cwd=DEPLOY_DIR, timeout=300)
    sh("git", "checkout", "-q", "--force", sha, cwd=DEPLOY_DIR)
    log(f"deploying {sha[:7]}")
    r = subprocess.run(["bash", "scripts/deploy.sh"], cwd=DEPLOY_DIR, capture_output=True, text=True, timeout=900)
    with open(STATE_FILE, "w") as f:
        f.write(sha)
    if r.returncode == 0:
        snapshot["deploy"] = f"{sha[:7]} ok at {datetime.now():%H:%M}"
        log(f"deployed {sha[:7]}")
        return
    snapshot["deploy"] = f"{sha[:7]} FAILED at {datetime.now():%H:%M}"
    tail = ((r.stdout or "") + (r.stderr or ""))[-2500:]
    if not gh_json("issue", "list", "-R", REPO, "--search", "Deploy failed in:title", "--state", "open", "--json", "number"):
        sh("gh", "issue", "create", "-R", REPO, "-t", f"Deploy failed at {sha[:7]}", "-l", "agent-ready", "-l", "lane:head",
           "-b", f"`scripts/deploy.sh` failed on the VM for main@{sha}.\n\n```\n{tail}\n```\nFix the deploy so main runs at port 8000.",
           check=False)
    log(f"deploy {sha[:7]} failed")


def refresh_snapshot():
    snapshot["issues"] = gh_json("issue", "list", "-R", REPO, "--state", "open",
                                 "--json", "number,title,url,labels,assignees", "--limit", "200") or []
    snapshot["prs"] = gh_json("pr", "list", "-R", REPO, "--state", "open",
                              "--json", "number,title,url,labels,author", "--limit", "50") or []
    snapshot["updated"] = f"{datetime.now():%H:%M:%S}"
    try:
        req = urllib.request.Request("http://127.0.0.1:8000/api/metrics/funnel")
        with urllib.request.urlopen(req, timeout=2) as r:
            snapshot["funnel"] = json.loads(r.read())
    except Exception:
        snapshot["funnel"] = None


def render_dashboard():
    e = html.escape
    cfg = lanes_cfg()
    with lock:
        run = {k: (v, started.get(k, 0)) for k, v in running.items()}
    issues, prs = snapshot["issues"], snapshot["prs"]
    names = lambda it: {l["name"] for l in it["labels"]}
    lane_cols = []
    for ln in LANE_NAMES:
        mine = [i for i in issues if lane_of(i["labels"]) == ln]
        rows = "".join(
            f'<li class="{"nh" if "needs-human" in names(i) else ("run" if "in-progress" in names(i) else "")}">'
            f'<a href="{e(i["url"])}">#{i["number"]}</a> {e(i["title"])}</li>' for i in mine[:25])
        active = [f"{k} ({int((time.time() - t) / 60)}m)" for k, ((l, _), t) in run.items() if l == ln]
        lane_cols.append(f'<section><h2>{ln}</h2><p class="meta">{e(cfg[ln]["engine"])} · max {cfg[ln]["max"]} · '
                         f'running: {e(", ".join(active) or "idle")}</p><ul>{rows or "<li class=meta>no open issues</li>"}</ul></section>')
    nh = [i for i in issues if "needs-human" in names(i)]
    pr_rows = "".join(f'<li><a href="{e(p["url"])}">#{p["number"]}</a> {e(p["title"])} '
                      f'<span class="meta">{e(", ".join(sorted(names(p))))}</span></li>' for p in prs)
    nh_rows = "".join(f'<li><a href="{e(i["url"])}">#{i["number"]}</a> {e(i["title"])}</li>' for i in nh)
    ev = "".join(f"<li>{e(x)}</li>" for x in list(events)[:40])
    app = f'<a href="{e(APP_URL)}">{e(APP_URL)}</a>' if APP_URL else "—"
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="15">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Brain</title><style>
:root{{--bg:#0f1514;--fg:#e4ecea;--mut:#94a5a2;--card:#162020;--line:#2a3735;--acc:#4fc2b8;--warn:#f0ad4e;--bad:#ef8a82}}
body{{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif;margin:0;padding:16px}}
a{{color:var(--acc)}}h1{{margin:0 0 4px}}h2{{margin:0 0 4px;text-transform:uppercase;font-size:13px;letter-spacing:.08em}}
.meta{{color:var(--mut);font-size:12px}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin-top:12px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px;min-width:0}}
ul{{margin:6px 0 0;padding-left:18px}}li{{margin:2px 0;word-break:break-word}}li.run{{color:var(--warn)}}li.nh{{color:var(--bad)}}
</style></head><body><h1>Brain · {e(REPO)}</h1>
<p class="meta">App: {app} · deploy: {e(snapshot["deploy"])} · updated {e(snapshot["updated"])} · auto-refresh 15s ·
<span style="color:var(--warn)">in progress</span> · <span style="color:var(--bad)">needs human</span></p>
<div class="grid">{"".join(lane_cols)}</div><div class="grid">
<section><h2>Needs human ({len(nh)})</h2><ul>{nh_rows or "<li class=meta>nothing</li>"}</ul></section>
<section><h2>Open PRs ({len(prs)})</h2><ul>{pr_rows or "<li class=meta>none</li>"}</ul></section>
<section><h2>Brain log</h2><ul class="meta">{ev}</ul></section></div></body></html>"""


LIVE_JS = """
<section style="margin-top:12px"><h2>Live agents <span class="meta" id="conn">connecting…</span></h2>
<div id="live" class="grid"></div></section>
<script>
const B = "%BASE%", live = document.getElementById("live"), conn = document.getElementById("conn");
const boxes = {}, col = {think:"#b9a6ff", say:"#e4ecea", tool:"#4fc2b8", result:"#94a5a2", error:"#ef8a82",
  start:"#f0ad4e", end:"#f0ad4e", raw:"#94a5a2"};
function box(task){
  if(boxes[task]) return boxes[task];
  const s=document.createElement("section"); s.innerHTML='<h2>'+task+'</h2><div class="feed"></div>';
  live.prepend(s); boxes[task]=s.querySelector(".feed"); return boxes[task];
}
function add(ev){
  const f=box(ev.task), d=document.createElement("div");
  d.className="ln"; d.style.color=col[ev.kind]||"#e4ecea";
  d.textContent=ev.ts+" "+(ev.kind==="think"?"💭 ":ev.kind==="tool"?"🔧 ":ev.kind==="result"?"↳ ":"")+ev.text;
  const stick=f.scrollTop+f.clientHeight>=f.scrollHeight-30; f.appendChild(d);
  while(f.childNodes.length>400) f.removeChild(f.firstChild);
  if(stick) f.scrollTop=f.scrollHeight;
}
const es=new EventSource(B+"/stream");
es.onopen=()=>conn.textContent="● live"; es.onerror=()=>conn.textContent="reconnecting…";
es.onmessage=m=>add(JSON.parse(m.data));
setInterval(()=>fetch(B+"/board").then(r=>r.text()).then(h=>{document.getElementById("board").innerHTML=h}).catch(()=>{}),10000);
</script>"""


def render_board():
    e = html.escape
    cfg = lanes_cfg()
    with lock:
        run = {k: (v, started.get(k, 0)) for k, v in running.items()}
    issues, prs = snapshot["issues"], snapshot["prs"]
    names = lambda it: {l["name"] for l in it["labels"]}
    cols = []
    for ln in LANE_NAMES:
        mine = [i for i in issues if lane_of(i["labels"]) == ln]
        rows = "".join(
            f'<li class="{"nh" if "needs-human" in names(i) else ("run" if "in-progress" in names(i) else "")}">'
            f'<a href="{e(i["url"])}" target="_blank">#{i["number"]}</a> {e(i["title"])}</li>' for i in mine[:25])
        active = [f"{k} ({int((time.time() - t) / 60)}m)" for k, ((l, _), t) in run.items() if l == ln]
        cols.append(f'<section><h2>{ln}</h2><p class="meta">{e(cfg[ln]["engine"])} · max {cfg[ln]["max"]} · '
                    f'running: {e(", ".join(active) or "idle")}</p><ul>{rows or "<li class=meta>no open issues</li>"}</ul></section>')
    nh = [i for i in issues if "needs-human" in names(i)]
    pr_rows = "".join(f'<li><a href="{e(p["url"])}" target="_blank">#{p["number"]}</a> {e(p["title"])} '
                      f'<span class="meta">{e(", ".join(sorted(names(p))))}</span></li>' for p in prs)
    nh_rows = "".join(f'<li><a href="{e(i["url"])}" target="_blank">#{i["number"]}</a> {e(i["title"])}</li>' for i in nh)
    app = f'<a href="{e(APP_URL)}" target="_blank">{e(APP_URL)}</a>' if APP_URL else "—"

    funnel = snapshot.get("funnel")
    if funnel:
        f_rows = "".join(f'<li style="display:flex;justify-content:space-between"><span class="meta">{e(k)}</span> <strong>{e(str(v))}</strong></li>' for k, v in funnel.items())
        funnel_html = f'<section><h2>Funnel</h2><ul style="list-style:none;padding:0">{f_rows}</ul></section>'
    else:
        funnel_html = '<section><h2>Funnel</h2><ul style="list-style:none;padding:0"><li class="meta">unavailable</li></ul></section>'

    return (f'<p class="meta">App: {app} · deploy: {e(snapshot["deploy"])} · QA: {e(snapshot["qa"])} · board updated {e(snapshot["updated"])} · '
            f'<span style="color:var(--warn)">in progress</span> · <span style="color:var(--bad)">needs human</span></p>'
            f'<div class="grid">{"".join(cols)}</div><div class="grid">'
            f'{funnel_html}'
            f'<section><h2>Needs human ({len(nh)})</h2><ul>{nh_rows or "<li class=meta>nothing</li>"}</ul></section>'
            f'<section><h2>Open PRs ({len(prs)})</h2><ul>{pr_rows or "<li class=meta>none</li>"}</ul></section></div>')


def render_dashboard():
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Brain</title><style>
:root{{--bg:#0f1514;--fg:#e4ecea;--mut:#94a5a2;--card:#162020;--line:#2a3735;--acc:#4fc2b8;--warn:#f0ad4e;--bad:#ef8a82}}
body{{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif;margin:0;padding:16px}}
a{{color:var(--acc)}}h1{{margin:0 0 4px}}h2{{margin:0 0 4px;text-transform:uppercase;font-size:13px;letter-spacing:.08em}}
.meta{{color:var(--mut);font-size:12px}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;margin-top:12px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px;min-width:0}}
ul{{margin:6px 0 0;padding-left:18px}}li{{margin:2px 0;word-break:break-word}}li.run{{color:var(--warn)}}li.nh{{color:var(--bad)}}
.feed{{height:340px;overflow:auto;font:12px/1.45 ui-monospace,monospace;white-space:pre-wrap;word-break:break-word}}
.ln{{padding:1px 0;border-bottom:1px solid #1c2827}}
</style></head><body><h1>Brain · {html.escape(REPO)}</h1><div id="board">{render_board()}</div>
{LIVE_JS.replace("%BASE%", DASH_BASE)}</body></html>"""


class Dash(http.server.BaseHTTPRequestHandler):
    def send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")
        if path.endswith("/stream"):
            return self.stream()
        if path.endswith("/board"):
            return self.send(render_board().encode(), "text/html; charset=utf-8")
        self.send(render_dashboard().encode(), "text/html; charset=utf-8")

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        with stream_cv:
            backlog = list(stream_buf)[-400:]
        last = backlog[-1][0] if backlog else stream_seq[0]
        try:
            for (seq, task, kind, text, t) in backlog:
                self.wfile.write(f"data: {json.dumps({'task': task, 'kind': kind, 'text': text, 'ts': t})}\n\n".encode())
            self.wfile.flush()
            while True:
                with stream_cv:
                    stream_cv.wait(timeout=15)
                    new = [x for x in stream_buf if x[0] > last]
                if not new:
                    self.wfile.write(b": ping\n\n")
                for (seq, task, kind, text, t) in new:
                    last = seq
                    self.wfile.write(f"data: {json.dumps({'task': task, 'kind': kind, 'text': text, 'ts': t})}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    def log_message(self, *a):
        pass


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
    who = mention(owners, owners["backup"]) if owners.get("backup") else "@here"
    issues = gh_json("issue", "list", "-R", REPO, "-l", "needs-human", "--state", "open",
                     "--json", "number,title,url,labels,comments", "--limit", "100") or []
    now = datetime.now(timezone.utc)
    for it in issues:
        labels = {l["name"] for l in it["labels"]}
        if "esc-2" in labels:
            continue
        since = flag_time(it["number"])
        if not since or any(not c["body"].startswith(BOT) and ts(c["createdAt"]) > since for c in it["comments"]):
            continue
        age = (now - since).total_seconds() / 60
        if age >= ESCALATE_MIN[1]:
            discord(f"{who} STILL WAITING {int(age)} min — needs human: {it['title']}\n{it['url']}")
            edit_labels(it["number"], add=["esc-2"])
        elif age >= ESCALATE_MIN[0] and "esc-1" not in labels:
            discord(f"{who} no reaction for {int(age)} min: {it['title']}\n{it['url']}")
            edit_labels(it["number"], add=["esc-1"])


def recover_orphans():
    """Issues left `in-progress` by a previous brain run (restart/crash) go back to the queue."""
    issues = gh_json("issue", "list", "-R", REPO, "-l", "in-progress", "--state", "open",
                     "--json", "number,labels,comments", "--limit", "100") or []
    for it in issues:
        bot = [c["body"] for c in it["comments"] if c["body"].startswith(BOT)]
        if not bot or not bot[-1].startswith(f"{BOT} Picked up"):
            continue                       # not ours, or already finished
        names = {l["name"] for l in it["labels"]}
        label = "brain-kickoff" if "kickoff" in names else ("agent-plan" if "epic" in names else "agent-ready")
        edit_labels(it["number"], add=[label], remove=["in-progress"])
        comment(it["number"], f"Brain restarted while this was running; re-queued with `{label}`.")
        log(f"recovered #{it['number']} -> {label}")


def main():
    if not ONCE:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", DASH_PORT), Dash)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        recover_orphans()
    except Exception as e:
        log(f"recover error: {e}")
    log(f"brain for {REPO}: lanes {json.dumps(lanes_cfg())}, timeout {TASK_TIMEOUT_MIN} min, poll {POLL_SEC}s")
    while True:
        try:
            ensure_clone()
            cfg = lanes_cfg()
            for step in (triage_unlabeled, claim_issues, unhold_prs, manage_prs, followups, release_epics, autopilot, deploy_if_needed, qa):
                try:
                    step(cfg)
                except Exception as e:
                    log(f"{step.__name__} error: {e}")
            escalate()
            refresh_snapshot()
        except Exception as e:
            log(f"cycle error: {e}")
        if ONCE:
            while running:
                time.sleep(2)
            return
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
