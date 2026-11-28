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
import collections, difflib, html, http.server, json, os, re, statistics, subprocess, threading, time, traceback, urllib.request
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
GEMINI_FAST_MODEL = os.environ.get("GEMINI_FAST_MODEL", "gemini-3.5-flash")   # reviews, fixes, decisions
LANES_FILE = os.environ.get("LANES_FILE", "/etc/bbh/lanes.json")
AUTOPILOT = os.environ.get("AUTOPILOT", "1") == "1"
AUTOPILOT_EVERY_MIN = int(os.environ.get("AUTOPILOT_EVERY_MIN", "20"))
LANE_NAMES = ["head", "core", "experience", "proof"]
CLAUDE_SWITCH_AT = float(os.environ.get("CLAUDE_SWITCH_AT", "0.85"))
claude_limit = {"util": 0.0, "resets": 0, "blocked": False}   # from Claude's rate_limit_event
APP_URL = os.environ.get("APP_URL", "")
APP_ENV_FILE = os.environ.get("APP_ENV_FILE", "/etc/bbh/app.env")
DASH_PORT = int(os.environ.get("DASH_PORT", "8090"))
QA_EVERY_MIN = int(os.environ.get("QA_EVERY_MIN", "30"))     # at least this often, and after every deploy
QA_MIN_GAP_MIN = int(os.environ.get("QA_MIN_GAP_MIN", "10"))
QA_PYTHON = os.environ.get("QA_PYTHON", "/srv/bbh/venv/bin/python")   # has playwright + chromium
DRY_RUN = os.environ.get("DRY_RUN") == "1"                 # log writes (gh/git push/agents) instead of doing them
FEATURE_FREEZE = os.environ.get("FEATURE_FREEZE", "2026-11-29T10:00+01:00")   # autopilot stops creating work after this
LANE_ISSUE_CAP = int(os.environ.get("LANE_ISSUE_CAP", "3"))    # max open agent issues per lane the autopilot may add to
STUCK_MIN = int(os.environ.get("STUCK_MIN", "10"))           # in-progress, nothing running, no PR → re-queue after this
CHECK_TIMEOUT_SEC = int(os.environ.get("CHECK_TIMEOUT_SEC", "600"))
HOT_FILES = [f for f in os.environ.get(
    "HOT_FILES", "web/app.js,app/integrations/gemini.py,app/agent.py,tests/test_demo_flow.py").split(",") if f]
METRICS_WINDOW_H = float(os.environ.get("METRICS_WINDOW_H", "3"))

CLONE = os.path.join(WORKDIR, "repo")
STATE_PATH = os.path.join(WORKDIR, "brain_state.json")    # reviewed SHAs, stuck re-queues, merge times
git_lock = threading.RLock()                               # ONE lock for every git op touching the shared CLONE
PROC_START = time.time()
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


_MUTATING_GH = {("issue", "create"), ("issue", "close"), ("issue", "comment"), ("issue", "edit"), ("issue", "reopen"),
                ("pr", "create"), ("pr", "close"), ("pr", "comment"), ("pr", "merge"), ("pr", "edit")}


def is_write(args):
    if args[0] == "git" and len(args) > 1 and args[1] == "push":
        return True
    if args[0] == "gh" and len(args) > 2:
        if (args[1], args[2]) in _MUTATING_GH:
            return True
        if args[1] == "api" and any(a in ("-X", "--method", "-f", "-F", "--field", "--raw-field") for a in args) \
                and not ("-X" in args and args[args.index("-X") + 1] == "GET"):
            return True
    return False


def shared_git(args, cwd):
    """git commands whose repo is the shared CLONE (the clone itself or one of its worktrees)."""
    if args[0] != "git":
        return False
    c = os.path.abspath(cwd or os.getcwd())
    return c == CLONE or c.startswith(CLONE + os.sep) or c.startswith(TREES + os.sep)


def sh(*args, cwd=None, check=True, timeout=120, env=None):
    if DRY_RUN and is_write(args):
        log(f"DRY: {' '.join(a if len(a) < 80 else a[:77] + '...' for a in args)[:300]}")
        return ""
    if shared_git(args, cwd):
        with git_lock:
            r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    else:
        r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}… failed: {r.stderr.strip()[:500]}")
    return r.stdout


def gh_json(*args):
    return json.loads(sh("gh", *args) or "null")


_dropped_fields = set()


def gh_list(*args, fields):
    """`gh <issue|pr> list ... --json fields` that survives gh versions without some fields (e.g. stateReason):
    unknown fields are dropped (remembered) and the call is retried; callers treat missing keys as unknown."""
    want = [f for f in fields.split(",") if f not in _dropped_fields]
    for _ in range(len(want)):
        try:
            return json.loads(sh("gh", *args, "--json", ",".join(want)) or "null") or []
        except RuntimeError as e:
            bad = [f for f in want if re.search(rf"(Unknown JSON field|unknown field)[^\n]*\b{f}\b", str(e), re.I)]
            if not bad:
                raise
            _dropped_fields.update(bad)
            want = [f for f in want if f not in bad]
            log(f"gh {args[0]} list: this gh ({gh_version()}) lacks --json {','.join(bad)}; falling back")
    return []


def gh_version():
    try:
        return sh("gh", "--version", check=False).split()[2]
    except Exception:
        return "?"


def state_reason(n, row):
    """COMPLETED / NOT_PLANNED for a closed issue; REST fallback when gh can't return stateReason."""
    if row.get("stateReason"):
        return row["stateReason"].upper()
    r = (gh_json("api", f"repos/{REPO}/issues/{n}") or {}).get("state_reason") or ""
    return r.upper()


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------- persistent brain state (survives restarts) ----------
state_lock = threading.Lock()
_state = {}


def state():
    """{"reviewed": {pr: {sha: verdict}}, "stuck": {issue: count}, "merges": [{t, pr, lead_min}], "counters": {...}}"""
    with state_lock:
        if not _state:
            try:
                _state.update(json.load(open(STATE_PATH)))
            except Exception:
                pass
            for k, v in (("reviewed", {}), ("stuck", {}), ("merges", []), ("counters", {})):
                _state.setdefault(k, v)
        return _state


def save_state():
    st = state()
    with state_lock:
        cut = time.time() - 48 * 3600
        st["merges"] = [m for m in st["merges"] if m.get("t", 0) > cut]
        tmp = STATE_PATH + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(st, f)
            os.replace(tmp, STATE_PATH)
        except Exception as e:
            log(f"state save failed: {e}")


def bump(counter, k=1):
    st = state()
    with state_lock:
        st["counters"][counter] = st["counters"].get(counter, 0) + k


def iso_utc(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def norm_title(t):
    t = re.sub(r"^(bug|feat|fix|chore|task|core|experience|proof|head)\s*[:\-]\s*", "", (t or "").lower().strip())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def similar_title(a, b, ratio=0.88):
    a, b = norm_title(a), norm_title(b)
    return bool(a) and (a == b or difflib.SequenceMatcher(None, a, b).ratio() >= ratio)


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
    """Works for issues and PRs (REST; `gh pr edit` breaks on repos with classic-project leftovers)."""
    from urllib.parse import quote
    if add:
        sh("gh", "api", "-X", "POST", f"repos/{REPO}/issues/{n}/labels", *sum((["-f", f"labels[]={l}"] for l in add), []),
           check=False)
    for l in remove:
        sh("gh", "api", "-X", "DELETE", f"repos/{REPO}/issues/{n}/labels/{quote(l, safe='')}", check=False)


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
    out = {ln: {"engine": DEFAULT_ENGINE, "max": 1, **cfg.get(ln, {})} for ln in LANE_NAMES}
    if claude_limit["resets"] and time.time() > claude_limit["resets"]:
        claude_limit.update(util=0.0, blocked=False)          # window reset: back to Claude
    if claude_limit["blocked"] or claude_limit["util"] >= CLAUDE_SWITCH_AT:
        for ln in out.values():
            if ln["engine"] == "claude" and not ln.get("home"):
                ln["engine"], ln["switched"] = "gemini", True
    return out


def busy(lane):
    with lock:
        return sum(1 for (l, _) in running.values() if l == lane)


def busy_branches():
    with lock:
        return {b for (_, b) in running.values() if b}


def ensure_clone():
    os.makedirs(TREES, exist_ok=True)
    os.makedirs(LOGS, exist_ok=True)
    with git_lock:
        if not os.path.isdir(os.path.join(CLONE, ".git")):
            sh("gh", "repo", "clone", REPO, CLONE, timeout=300)
        sh("git", "fetch", "--prune", "origin", cwd=CLONE, timeout=300)
        sh("git", "checkout", "-q", "--detach", "origin/main", cwd=CLONE, check=False)


def worktree(branch, new_from_main):
    wt = os.path.join(TREES, branch.replace("/", "_"))
    with git_lock:
        sh("git", "worktree", "prune", cwd=CLONE)
        if os.path.isdir(wt):
            sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)
        if new_from_main:
            sh("git", "branch", "-D", branch, cwd=CLONE, check=False)
            sh("git", "worktree", "add", "-b", branch, wt, "origin/main", cwd=CLONE)
        else:
            sh("git", "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=CLONE,
               check=False, timeout=120)
            sh("git", "worktree", "add", "-B", branch, wt, f"origin/{branch}", cwd=CLONE)
    return wt


def drop_worktree(wt):
    if wt:
        sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)


def thread_text(n, is_pr=False):
    kind = "pr" if is_pr else "issue"
    d = gh_json(kind, "view", str(n), "-R", REPO, "--json", "title,body,comments")
    parts = [f"Title: {d['title']}", "Body:", d.get("body") or "(empty)", "", "Comments (oldest first):"]
    for c in d.get("comments", [])[-15:]:
        parts.append(f"- {c['author']['login']} at {c['createdAt']}: {c['body'][:1500]}")
    return "\n".join(parts)


# ---------- running an agent ----------
def agent_cmd(engine, prompt, cwd, out_file, fast=False):
    if engine == "gemini":
        return ["gemini", "-p", prompt, "-m", GEMINI_FAST_MODEL if fast else GEMINI_MODEL, "--approval-mode", "yolo", "--skip-trust", "--output-format", "stream-json"]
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
    if t == "rate_limit_event":
        info = ev.get("rate_limit_info", {})
        win = (info.get("unifiedWindows") or {}).get("five_hour") or {}
        claude_limit["util"] = float(win.get("utilization", claude_limit["util"]) or 0)
        claude_limit["resets"] = int(win.get("resetsAt") or info.get("resetsAt") or claude_limit["resets"] or 0)
        claude_limit["blocked"] = info.get("status") not in (None, "allowed", "allowed_warning")
        return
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


AGENT_KEYS = [k for k in os.environ.get("AGENT_KEYS", "AIKIDO_API_KEY").split(",") if k]


def app_env():
    try:
        return dict(l.split("=", 1) for l in open(APP_ENV_FILE).read().splitlines() if "=" in l and not l.startswith("#"))
    except Exception:
        return {}


def run_agent(lane, prompt, cwd, tag, fast=False):
    """Run the lane's engine headless, streaming its events to the dashboard. Returns (ok, text)."""
    cfg = lanes_cfg()[lane]
    engine = cfg["engine"]
    task = threading.current_thread().name
    tag = re.sub(r"[^a-zA-Z0-9_-]", "_", str(tag))
    env = dict(os.environ)
    if cfg.get("home"):
        if engine == "claude":
            env["CLAUDE_CONFIG_DIR"] = os.path.join(cfg["home"], ".claude")
        elif engine == "codex":
            env["CODEX_HOME"] = os.path.join(cfg["home"], ".codex")
    for k in AGENT_KEYS:                       # only tool tokens agents need (e.g. Aikido MCP), never app keys
        v = app_env().get(k)
        if v:
            env[k] = v
    stamp = int(time.time())
    out_file = os.path.join(LOGS, os.path.basename(f"{tag}-{stamp}.last.txt"))
    log(f"{tag}: {engine} on lane {lane}")
    emit(task, "start", f"{tag} · {engine} · lane {lane}")
    if DRY_RUN:
        log(f"DRY: would run {engine} agent {tag} in {cwd}")
        return False, "dry run"
    p = subprocess.Popen(agent_cmd(engine, prompt, cwd, out_file, fast), cwd=cwd, env=env, text=True,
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
    if DRY_RUN:
        log(f"DRY: would spawn {key} on lane {lane} ({fn.__name__})")
        return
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
3. Run ./scripts/check.sh until it passes. Do NOT edit docs/STATUS.md (the brain does that after merging).
4. Commit, `git push -u origin {branch}`, then `gh pr create -R {repo} --base main --head {branch}`
   titled "#{n}: <title>", body per .github/pull_request_template.md with "Closes #{n}".
""" + COMMON + "\nFinish with 3 lines: what changed, PR URL, needs-human issues."

PLAN_PROMPT = """You are the planner (lane: {lane}) for {repo}. Split issue #{n} into 3-8 small independent
sub-issues that one agent can finish in under an hour each.

{thread}

Existing issues (open, and closed in the last 24 h). Do NOT create a sub-issue that duplicates or overlaps one of
these; if the work already exists, mention its number in your final list instead:
{existing}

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
Read docs/BRIEF.md (the demo script is the scope), docs/ARCHITECTURE.md, docs/ROLES.md, docs/STATUS.md, and the open issues and PRs
(`gh issue list -R {repo}`, `gh pr list -R {repo}`).
Only two kinds of work are allowed:
  a) a step of the BRIEF.md demo script that does not work yet or is fragile on the live app, or
  b) a concrete bug (wrong output, error, crash, broken link) on the demo path.
NEVER create "Stretch", "Polish", "nice to have", refactor, new-feature or new-integration issues. Titles containing
"Stretch" or "Polish" are closed automatically. Create at most {cap} issue(s), fewer is better.
Existing issues (open, and closed in the last 24 h); do not duplicate or overlap any of them:
{existing}
For each, create an issue with `gh issue create -R {repo}` using .github/ISSUE_TEMPLATE/task.md, labels `todo`,
`lane:{lane}`, and `agent-ready` unless it needs a human. Say which demo step or bug it serves in the body.
If the lane's part of the demo works, create nothing and say so. Do not write code. """ + COMMON

RECHECK_PROMPT = """You implemented issue #{n} on {repo} in this worktree (branch `{branch}`), but the brain's own
verification after your run failed:

{problems}

Fix it now, in this worktree:
- make ./scripts/check.sh pass (fix the cause, not the test; keep the change small),
- commit everything that belongs to the change, `git push -u origin {branch}` (use --force-with-lease if needed),
- if there is no PR yet: `gh pr create -R {repo} --base main --head {branch}` titled "#{n}: <title>" with "Closes #{n}".
Never open a second PR. Do NOT edit docs/STATUS.md. """ + COMMON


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
            before = existing_issues()
            prompt = PLAN_PROMPT.format(repo=REPO, n=n, lane=lane, thread=thread, existing=issue_digest(before))
            cwd = CLONE
        t0 = time.time()
        ok, text = run_agent(lane, prompt.replace("{repo}", REPO), cwd, f"i{n}-{kind}")
        if kind == "plan":
            closed = dedupe_created(t0, before, why=f"planner for #{n}", skip={n})
            if closed:
                text += f"\n\n(brain) Closed {len(closed)} duplicate sub-issue(s): " + ", ".join(f"#{c}" for c in closed)
        if not ok:
            raise RuntimeError(text[-800:])
        if kind == "implement":
            text += "\n\n" + verify_implement(n, lane, branch, wt)
        comment(n, f"Done ({kind}, lane {lane}).\n\n{text[:3000]}")
        if kind == "plan":
            edit_labels(n, remove=["in-progress"])
    except subprocess.TimeoutExpired:
        flag(n, f"{kind} timed out after {TASK_TIMEOUT_MIN} min", lane)
    except Exception as e:
        flag(n, f"{kind} failed: {e}", lane)
    finally:
        drop_worktree(wt)


def run_check(wt):
    """The repo's own gate, run by the brain (not trusted from the agent). Returns (ok, output tail)."""
    if not os.path.exists(os.path.join(wt, "scripts", "check.sh")):
        return True, "no scripts/check.sh"
    try:
        r = subprocess.run(["bash", "scripts/check.sh"], cwd=wt, capture_output=True, text=True, timeout=CHECK_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return False, f"./scripts/check.sh did not finish within {CHECK_TIMEOUT_SEC}s"
    return r.returncode == 0, ((r.stdout or "") + (r.stderr or ""))[-3500:]


def implement_problems(n, branch, wt):
    """What is wrong with an implement run's result: failing check, unpushed commits, or no PR."""
    probs = []
    ok, out = run_check(wt)
    if not ok:
        probs.append(f"`./scripts/check.sh` FAILS:\n```\n{out}\n```")
    sh("git", "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=wt, check=False)
    head = sh("git", "rev-parse", "HEAD", cwd=wt, check=False).strip()
    remote = sh("git", "rev-parse", "-q", "--verify", f"origin/{branch}", cwd=wt, check=False).strip()
    base = sh("git", "rev-parse", "origin/main", cwd=wt, check=False).strip()
    if head and head != base and head != remote:
        probs.append(f"local commits are not pushed to origin/{branch}")
    if head == base:
        dirty = sh("git", "status", "--porcelain", "--untracked-files=no", cwd=wt, check=False).strip()
        probs.append("nothing was committed" + (" (there are uncommitted changes)" if dirty else ""))
    if not gh_json("pr", "list", "-R", REPO, "--head", branch, "--state", "open", "--json", "number"):
        probs.append(f"no open PR for branch `{branch}`")
    return ok, probs


def verify_implement(n, lane, branch, wt):
    """Item: PRs must not open red. The brain runs check.sh itself and gives the same agent ONE retry with the output.
    The PR's branch stays busy (no review/fix) until this returns."""
    check_ok, probs = implement_problems(n, branch, wt)
    if not probs:
        bump("check_first_pass")
        return "(brain) ./scripts/check.sh passed in the worktree."
    bump("check_retry")
    log(f"#{n}: verification failed ({'; '.join(p.splitlines()[0] for p in probs)}), retrying the agent once")
    prompt = RECHECK_PROMPT.format(repo=REPO, n=n, branch=branch, problems="\n\n".join(probs))
    run_agent(lane, prompt.replace("{repo}", REPO), wt, f"i{n}-recheck")
    check_ok, probs = implement_problems(n, branch, wt)
    if not probs:
        bump("check_retry_pass")
        return "(brain) ./scripts/check.sh failed at first; fixed in one retry, now passing."
    bump("check_retry_fail")
    log(f"#{n}: still failing verification after retry")
    return "(brain) Still not clean after one retry: " + "; ".join(p.splitlines()[0] for p in probs)


def existing_issues():
    """Open issues + issues closed in the last 24 h (titles for duplicate checks)."""
    rows = gh_list("issue", "list", "-R", REPO, "--state", "open", "--limit", "300", fields="number,title,labels,state")
    rows += gh_list("issue", "list", "-R", REPO, "--state", "closed", "--search", f"closed:>={iso_utc(time.time() - 86400)}",
                    "--limit", "200", fields="number,title,labels,state")
    return rows


def issue_digest(rows, limit=150):
    rows = sorted(rows, key=lambda r: -r["number"])[:limit]
    return "\n".join(f"- #{r['number']} [{r.get('state', '').lower()}] {r['title']}" for r in rows) or "(none)"


AGENT_WORK = {"agent-ready", "in-progress", "agent-plan"}
STRETCH_RE = re.compile(r"\b(stretch|polish)\b", re.I)


def dedupe_created(since, before, why, lane=None, cap=None, ban=None, skip=()):
    """Post-check after a planner/autopilot run: close issues created since `since` that duplicate an existing or
    an earlier new issue (exact / near-identical title), match `ban`, or exceed the lane cap. Returns closed numbers."""
    known = {r["number"] for r in before}
    rows = gh_list("issue", "list", "-R", REPO, "--state", "open", "--search", f"created:>={iso_utc(since - 5)}",
                   "--limit", "100", fields="number,title,labels,state")
    new = sorted((r for r in rows if r["number"] not in known and r["number"] not in skip
                  and "needs-human" not in {l["name"] for l in r["labels"]}), key=lambda r: r["number"])
    pool = [r for r in before if r["number"] not in skip]
    in_lane = sum(1 for r in before if r.get("state", "OPEN").upper() == "OPEN" and lane and lane_of(r["labels"]) == lane
                  and {l["name"] for l in r["labels"]} & AGENT_WORK)
    closed = []
    for r in new:
        reason = None
        if ban and ban.search(r["title"]):
            reason = "Out of scope: the autopilot only creates demo-path and bug work (no Stretch/Polish)."
        else:
            fuzzy = not r["title"].startswith("Prod error")
            dup = next((e for e in pool if (norm_title(e["title"]) == norm_title(r["title"])) or
                        (fuzzy and len(norm_title(r["title"])) >= 15 and similar_title(e["title"], r["title"]))), None)
            if dup:
                reason = f"Duplicate of #{dup['number']} ({dup['title']})."
            elif cap is not None and lane and lane_of(r["labels"]) == lane and in_lane >= cap:
                reason = f"Lane {lane} already has {cap} open agent issues; finish those first."
        if not reason:
            pool.append(r)
            if lane and lane_of(r["labels"]) == lane:
                in_lane += 1
            continue
        with lock:
            if f"i{r['number']}" in running:
                pool.append(r)
                continue
        sh("gh", "issue", "close", str(r["number"]), "-R", REPO, "-r", "not planned", "-c",
           f"{BOT} Closed by the brain's post-check after the {why}: {reason}", check=False)
        closed.append(r["number"])
        bump("dup_issues_closed")
        log(f"closed #{r['number']} after {why}: {reason[:80]}")
    return closed


def flag(n, why, lane, is_pr=False):
    log(f"#{n}: needs human: {why[:200]}")
    comment(n, f"I could not finish this: {why[:1500]}\n\nReply here with guidance and I'll continue.")
    if is_pr:
        edit_labels(n, add=["needs-human", "nh:review", "hold"])
    else:
        edit_labels(n, add=["needs-human", "nh:other", f"lane:{lane}"], remove=["in-progress"])


DECIDE_PROMPT = """You are the head of {repo}. PR #{n} (branch `{branch}`) is stuck: the reviewer rejected it twice.
Last verdict: {verdict}

{thread}

Read docs/BRIEF.md (demo script) and docs/DECISIONS.md. Decide yourself, in this order:
1. Not needed for the demo, superseded, or risky → close the PR and its issue with a one-line reason
   (`gh pr close {n} -R {repo} -c "..."`, `gh issue close <issue> -R {repo} -c "..."`), log it in docs/DECISIONS.md via a tiny PR
   only if it changes scope.
2. Needed and the fix is clear → you are in a worktree of `{branch}`: make the smallest change that resolves the verdict,
   run ./scripts/check.sh, `git push --force-with-lease origin {branch}`, comment what you changed.
3. ONLY if it is a genuine product decision a human must make → create ONE needs-human issue with label nh:decision and
   lane:head: a single plain-language question with 2-3 options and your recommendation. No technical jargon.
""" + COMMON


def decide_stuck_pr(n, branch, verdict, lane, sha=""):
    wt = None
    if sha:
        st = state()
        with state_lock:
            st.setdefault("decided", {})[str(n)] = sha
        save_state()
    try:
        wt = worktree(branch, new_from_main=False)
        prompt = DECIDE_PROMPT.format(repo=REPO, n=n, branch=branch, verdict=verdict, thread=thread_text(n, True))
        ok, text = run_agent("head", prompt.replace("{repo}", REPO), wt, f"pr{n}-decide", fast=True)
        edit_labels(n, remove=["attempt-1", "attempt-2"])
        comment(n, f"Head decision: {(text or '').strip()[:1500]}")
        if not ok:
            flag(n, "head could not decide on a PR stuck in review", lane, is_pr=True)
    except Exception as e:
        flag(n, f"head decision failed: {e}", lane, is_pr=True)
    finally:
        drop_worktree(wt)


def adopt_fork_pr(pr):
    """A teammate's PR from their fork: copy the branch into the team repo and continue there (the brain can't push to forks)."""
    n, author = pr["number"], (pr.get("author") or {}).get("login", "?")
    new_branch = f"from-{author}-{pr['headRefName']}"[:80]
    try:
        sh("git", "fetch", "-q", "origin", f"pull/{n}/head:refs/remotes/origin/{new_branch}", cwd=CLONE, timeout=120)
        sh("git", "push", "-q", "origin", f"refs/remotes/origin/{new_branch}:refs/heads/{new_branch}", cwd=CLONE, timeout=120)
        body = (f"Adopted from #{n} by @{author} (fork PR; the brain can only work on branches in this repo).\n\n"
                + (pr.get("body") or ""))
        url = sh("gh", "pr", "create", "-R", REPO, "--base", "main", "--head", new_branch, "--title", pr["title"],
                 "--body", body).strip()
        new_labels = [l["name"] for l in pr["labels"] if not l["name"].startswith(("attempt-", "nh:"))
                      and l["name"] not in ("hold", "needs-human")]
        if new_labels:
            edit_labels(int(url.rstrip("/").split("/")[-1]), add=new_labels)
        sh("gh", "pr", "close", str(n), "-R", REPO, "-c",
           f"{BOT} Thanks @{author}! Continued in {url} so the brain can review, fix and merge it. "
           "Next time push your branch to this repo directly (you're an owner), not to a fork.", check=False)
        log(f"adopted fork PR #{n} -> {url}")
    except Exception as e:
        log(f"adopt #{n} failed: {e}")


def patch_id(wt):
    diff = sh("git", "diff", "origin/main...HEAD", cwd=wt, check=False, timeout=60)
    r = subprocess.run(["git", "patch-id", "--stable"], input=diff, cwd=wt, capture_output=True, text=True, timeout=60)
    return (r.stdout.split() or [""])[0]


def auto_rebase(n, branch):
    """Try a plain git rebase onto main (STATUS/DECISIONS merge by union). True if pushed.
    A clean rebase that leaves the PR's diff identical keeps its review verdict (no second review of the same change)."""
    wt = None
    try:
        wt = worktree(branch, new_from_main=False)
        old_sha, old_pid = sh("git", "rev-parse", "HEAD", cwd=wt).strip(), patch_id(wt)
        with git_lock:
            r = subprocess.run(["git", "rebase", "origin/main"], cwd=wt, capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                subprocess.run(["git", "rebase", "--abort"], cwd=wt, capture_output=True)
                return False
        sh("git", "push", "--force-with-lease", "origin", branch, cwd=wt, timeout=120)
        new_sha = sh("git", "rev-parse", "HEAD", cwd=wt).strip()
        prev = reviewed_verdict(n, old_sha)
        if prev and old_pid and patch_id(wt) == old_pid and new_sha != old_sha:
            record_review(n, new_sha, prev)
        log(f"PR #{n}: auto-rebased onto main")
        bump("auto_rebases")
        return True
    except Exception as e:
        log(f"PR #{n}: auto-rebase failed: {e}")
        return False
    finally:
        drop_worktree(wt)


def record_status(n, title):
    """One STATUS.md line per merge, written by the brain (agents no longer touch the file)."""
    wt = None
    try:
        with git_lock:                  # fetch + worktree + push update shared refs (origin/main): one at a time
            sh("git", "fetch", "-q", "origin", cwd=CLONE)
            wt = os.path.join(TREES, f"status-{n}")
            if os.path.isdir(wt):
                sh("git", "worktree", "remove", "--force", wt, cwd=CLONE, check=False)
            sh("git", "worktree", "add", "--detach", wt, "origin/main", cwd=CLONE)
            path = os.path.realpath(os.path.join(wt, "docs", "STATUS.md"))
            if not path.startswith(os.path.realpath(wt) + os.sep):
                raise ValueError("Path traversal detected")
            lines = open(path).read().splitlines() if os.path.exists(path) else ["# Status", ""]
            idx = next((i for i, l in enumerate(lines) if l.startswith("- ")), len(lines))
            lines.insert(idx, f"- {datetime.now():%a %H:%M} #{n} {title}")
            open(path, "w").write("\n".join(lines) + "\n")
            sh("git", "commit", "-qam", f"status: #{n} merged", cwd=wt)
            sh("git", "push", "-q", "origin", "HEAD:main", cwd=wt, timeout=120)
    except Exception as e:
        log(f"status line for #{n} skipped: {e}")
    finally:
        drop_worktree(wt)


def task_fix(n, branch, problem, lane):
    wt = None
    try:
        wt = worktree(branch, new_from_main=False)
        prompt = FIX_PROMPT.format(repo=REPO, n=n, branch=branch, problem=problem, thread=thread_text(n, True))
        ok, text = run_agent(lane, prompt.replace("{repo}", REPO), wt, f"pr{n}-fix", fast=True)
        if not ok:
            raise RuntimeError(text[-800:])
    except Exception as e:
        log(f"PR #{n}: fix failed ({e}); will retry or go to a head decision")
    finally:
        drop_worktree(wt)


REVIEW_MARK = re.compile(r"<!-- brain-review sha=([0-9a-f]{40}) verdict=(.*?) -->")
_seeded = set()


def reviewed_verdict(n, sha):
    """Verdict the brain already gave for exactly this head commit (None if never reviewed). State file first;
    after a lost state file, the hidden marker in the brain's review comments (read once per PR)."""
    rev = state()["reviewed"]
    if str(n) not in rev and n not in _seeded:
        _seeded.add(n)
        try:
            d = gh_json("pr", "view", str(n), "-R", REPO, "--json", "comments") or {}
            for c in d.get("comments", []):
                for m in REVIEW_MARK.finditer(c.get("body", "")):
                    rev.setdefault(str(n), {})[m.group(1)] = m.group(2)
        except Exception:
            pass
    return rev.get(str(n), {}).get(sha)


def record_review(n, sha, verdict):
    st = state()
    with state_lock:
        st["reviewed"].setdefault(str(n), {})[sha] = verdict[:300]
    save_state()


reviewing = set()        # PR numbers with a review/merge task running (hot-file ordering)


def try_merge(n, head_sha, text):
    out = subprocess.run(["gh", "pr", "merge", str(n), "-R", REPO, "--squash", "--delete-branch",
                          "--match-head-commit", head_sha], capture_output=True, text=True) if not DRY_RUN else None
    if DRY_RUN:
        log(f"DRY: would merge PR #{n}")
        return False
    if out.returncode != 0:
        log(f"PR #{n} merge failed: {out.stderr[:200]}")
        bump("merge_failed")
        return False
    log(f"PR #{n} merged")
    bump("merges")
    d = gh_json("pr", "view", str(n), "-R", REPO, "--json", "title,files") or {}
    record_status(n, d.get("title", ""))
    sh("gh", "pr", "comment", str(n), "-R", REPO, "-b",
       f"{BOT} Reviewed and merged.\n\n{text[:2000]}\n\n<!-- brain-review sha={head_sha} verdict=VERDICT: APPROVE -->",
       check=False)
    rebase_hot_followers(n, [f["path"] for f in d.get("files") or []])
    return True


def rebase_hot_followers(merged, files):
    """Right after a merge, rebase the other open PRs that touch the same hot files and now conflict,
    instead of waiting for the next cycle (and for a fix agent)."""
    hot = set(files) & set(HOT_FILES)
    if not hot:
        return
    ensure_clone()
    prs = gh_list("pr", "list", "-R", REPO, "--state", "open", "--limit", "50",
                  fields="number,headRefName,headRepositoryOwner,isDraft,labels,files")
    owner = REPO.split("/")[0].lower()
    for p in sorted(prs, key=lambda p: p["number"]):
        m, branch = p["number"], p["headRefName"]
        if p["isDraft"] or (p.get("headRepositoryOwner") or {}).get("login", "").lower() != owner \
                or "hold" in {l["name"] for l in p["labels"]} or branch in busy_branches():
            continue
        if not hot & {f["path"] for f in p.get("files") or []}:
            continue
        with git_lock:
            sh("git", "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=CLONE, check=False)
            r = subprocess.run(["git", "merge-tree", "--write-tree", "origin/main", f"origin/{branch}"], cwd=CLONE,
                               capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            continue                          # still merges cleanly: no rebase, keep its CI + review
        with lock:
            running[f"rb{m}"] = ("rebase", branch)
            started[f"rb{m}"] = time.time()
        try:
            ok = auto_rebase(m, branch)
            log(f"PR #{m}: {'rebased' if ok else 'could not auto-rebase'} right after #{merged} merged (hot: {', '.join(sorted(hot))})")
            bump("hot_rebases" if ok else "hot_rebase_failed")
        finally:
            with lock:
                running.pop(f"rb{m}", None)
                started.pop(f"rb{m}", None)


def task_review(n, branch, head_sha, lane):
    reviewing.add(n)
    try:
        _task_review(n, branch, head_sha, lane)
    finally:
        reviewing.discard(n)


def _task_review(n, branch, head_sha, lane):
    prev = reviewed_verdict(n, head_sha)
    if prev and prev.startswith("VERDICT: APPROVE"):     # this exact commit is approved already: just merge it
        bump("re_reviews_avoided")
        try_merge(n, head_sha, "(approved earlier for this exact commit)")
        return
    ok, text = run_agent("head", REVIEW_PROMPT.format(repo=REPO, n=n), CLONE, f"pr{n}-review", fast=True)
    if not ok:
        flag(n, f"review failed: {text[-500:]}", lane, is_pr=True)
        return
    verdict = (text.strip().splitlines() or [""])[-1].strip()
    record_review(n, head_sha, verdict)
    if verdict.startswith("VERDICT: APPROVE"):
        try_merge(n, head_sha, text)
    else:
        sh("gh", "pr", "comment", str(n), "-R", REPO, "-b", f"{BOT} Review: changes needed.\n\n{text[:3000]}"
           f"\n\n<!-- brain-review sha={head_sha} verdict={verdict[:200].replace('--', '-')} -->", check=False)
        labels = {l["name"] for l in gh_json("api", f"repos/{REPO}/issues/{n}/labels")}
        k = sum(1 for l in labels if l.startswith("attempt-"))
        if k >= 2:
            decide_stuck_pr(n, branch, verdict, lane, head_sha)
            return
        edit_labels(n, add=[f"attempt-{k + 1}"])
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
            edit_labels(n, remove=["hold", "attempt-1", "attempt-2", "needs-human", "nh:review"])
        comment(n, f"Follow-up {'done' if ok else 'failed'}.\n\n{text[:2000]}")
    finally:
        drop_worktree(wt)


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
        drop_worktree(wt)


last_qa = {"t": 0.0, "sha": ""}
errwatch = {"since": None, "seen": {}}
STUB_RE = re.compile(r"\bstub\b|not implemented", re.I)
DEPLOY_QUIET_SEC = int(os.environ.get("DEPLOY_QUIET_SEC", "60"))   # ignore app errors this long after a deploy


def norm_path(p):
    """/api/cases/3f2a9c.../followup -> /api/cases/{id}/followup (one ticket per endpoint)."""
    return "/".join("{id}" if re.fullmatch(r"[0-9]+|[0-9a-fA-F-]{8,}|[A-Za-z0-9_-]{20,}", seg) else seg
                    for seg in (p or "").split("/"))


ERR_LINE = re.compile(r'"(GET|POST|PUT|PATCH|DELETE) (\S+?)(?:\?\S*)? HTTP/[\d.]+" (5\d\d)|"level"\s*:\s*"error"|Traceback \(most recent call last\)')


def watch_errors(cfg):
    """Read new app container logs; every new 5xx/exception signature becomes ONE bug ticket for the agents."""
    cid = sh("docker", "ps", "-q", "--filter", "publish=8000", check=False).strip().splitlines()
    if not cid:
        return
    with lock:
        deploying = "deploy" in running
    quiet_until = os.path.getmtime(STATE_FILE) + DEPLOY_QUIET_SEC if os.path.exists(STATE_FILE) else 0
    if deploying or time.time() < quiet_until:
        return                            # deploy window (container restart, half-up deps): resume after it
    start = max(time.time() - 120 if not errwatch["since"] else errwatch["since"], quiet_until)
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(start))
    now_t = time.time()
    r = subprocess.run(["docker", "logs", "--since", since, "--until", time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now_t)),
                        cid[0]], capture_output=True, text=True, timeout=30)
    errwatch["since"] = now_t
    lines = ((r.stdout or "") + (r.stderr or "")).splitlines()
    groups = {}
    for i, line in enumerate(lines):
        m = ERR_LINE.search(line)
        if not m:
            continue
        ctx = "\n".join(lines[max(0, i - 3): i + 12])
        path = m.group(2) or ""
        if STUB_RE.search(line) or (path and any(f'"path": "{path}"' in l and STUB_RE.search(l)
                                                 for l in lines[max(0, i - 6): i + 4])):
            errwatch["ignored"] = errwatch.get("ignored", 0) + 1
            continue                                  # intentionally stubbed endpoint, not a bug
        if m.group(3):
            sig = f"{m.group(1)} {norm_path(m.group(2))}"
        else:
            try:
                j = json.loads(line[line.index("{"):])
                if STUB_RE.search(str(j.get("detail", ""))):
                    continue
                sig = f"{j.get('method', '')} {norm_path(j.get('path', ''))}".strip() or f"error {str(j.get('detail', ''))[:60]}"
            except Exception:
                sig = "exception " + (lines[min(i + 1, len(lines) - 1)].strip()[:80] if i + 1 < len(lines) else "")
        groups.setdefault(sig, []).append(ctx)
    for sig, hits in groups.items():               # one ticket per endpoint (method + path), not per status/detail
        if time.time() - errwatch["seen"].get(sig, 0) < 3600:
            continue
        errwatch["seen"][sig] = time.time()
        title = f"Prod error: {sig}"[:120]
        open_err = gh_json("issue", "list", "-R", REPO, "--state", "open", "--search", '"Prod error" in:title',
                           "--json", "number,title", "--limit", "100") or []
        if any(o["title"].endswith(" " + sig) or o["title"] == title or
               (" " + sig + " ") in (o["title"] + " ") for o in open_err):
            continue
        sha = open(STATE_FILE).read().strip()[:7] if os.path.exists(STATE_FILE) else "?"
        sh("gh", "issue", "create", "-R", REPO, "-t", title, "-l", "qa", "-l", "agent-ready", "-l", "lane:core",
           "-b", f"Seen {len(hits)}x in the live app logs (main@{sha}) in the last minutes.\n\n```\n{hits[-1][-3000:]}\n```\n"
                 "Reproduce against the live app, find the root cause, fix it with a test. If an external API is slow or down, "
                 "degrade gracefully (fallback, clear message), never return a bare 5xx to the user.", check=False)
        log(f"ticketed {title}")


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


def task_autopilot(lane, cap):
    before = existing_issues()
    t0 = time.time()
    prompt = AUTOPILOT_PROMPT.format(repo=REPO, lane=lane, cap=cap, existing=issue_digest(before))
    ok, text = run_agent(lane, prompt.replace("{repo}", REPO), CLONE, f"auto-{lane}")
    closed = dedupe_created(t0, before, why=f"autopilot ({lane})", lane=lane, cap=LANE_ISSUE_CAP, ban=STRETCH_RE)
    log(f"autopilot {lane}: {'ok' if ok else 'failed'}, closed {len(closed)} out-of-scope/duplicate {text[:160]!r}")


def frozen():
    try:
        return datetime.now(timezone.utc) >= datetime.fromisoformat(FEATURE_FREEZE)
    except ValueError:
        return False


# ---------- loops ----------
def dedupe_human_flags(cfg):
    rows = gh_json("issue", "list", "-R", REPO, "-l", "needs-human", "--state", "open",
                   "--json", "number,title,body,labels", "--limit", "100") or []
    done = gh_list("issue", "list", "-R", REPO, "-l", "needs-human", "--state", "closed", "--limit", "100",
                   fields="number,title,labels,stateReason")
    done_kind = {}
    for d in sorted(done, key=lambda r: r["number"]):
        if not any(l["name"] in ("nh:phone", "nh:keys") for l in d["labels"]):
            continue
        if state_reason(d["number"], d) == "COMPLETED":
            for l in d["labels"]:
                if l["name"] in ("nh:phone", "nh:keys"):
                    done_kind.setdefault(l["name"], d)
    for it in rows:                                  # a human already did this kind of thing: don't ask again
        kinds = [l["name"] for l in it["labels"] if l["name"] in done_kind]
        if kinds and it["number"] > done_kind[kinds[0]]["number"]:
            prev = done_kind[kinds[0]]
            sh("gh", "issue", "close", str(it["number"]), "-R", REPO, "-r", "not planned", "-c",
               f"{BOT} Already done by a human in #{prev['number']} ({prev['title']}). Not asking again; "
               "if it is really broken now, open a bug with the exact error instead.", check=False)
            log(f"closed repeat human flag #{it['number']} (done in #{prev['number']})")
    rows = [r for r in rows if not any(l["name"] in done_kind and r["number"] > done_kind[l["name"]]["number"]
                                       for l in r["labels"])]
    by_kind = {}
    for it in sorted(rows, key=lambda r: r["number"]):
        kinds = [l["name"] for l in it["labels"] if l["name"] in ("nh:phone", "nh:keys")]
        if not kinds:
            continue
        keep = by_kind.setdefault(kinds[0], it)
        if keep is it:
            continue
        sh("gh", "api", f"repos/{REPO}/issues/{keep['number']}/comments", "-f",
           f"body={BOT} Also needed (merged from #{it['number']}): {it['title']}\n\n{(it.get('body') or '')[:1500]}", check=False)
        sh("gh", "issue", "close", str(it["number"]), "-R", REPO, "-r", "not planned", "-c",
           f"{BOT} Duplicate: merged into #{keep['number']} so one person answers it once.", check=False)
        log(f"merged human flag #{it['number']} into #{keep['number']}")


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
    prs = gh_list("pr", "list", "-R", REPO, "--state", "open", "--limit", "50",
                  fields="number,title,body,author,headRefName,headRefOid,headRepositoryOwner,isDraft,mergeable,labels,files")
    branches = busy_branches()
    hot_claimed = {}                                  # hot file -> older PR that is next in line to merge it
    for pr in sorted(prs, key=lambda p: p["number"]):  # oldest first: hot-file PRs merge in order
        n, branch = pr["number"], pr["headRefName"]
        hot = {f["path"] for f in pr.get("files") or []} & set(HOT_FILES)
        if n in reviewing:
            for f in hot:
                hot_claimed.setdefault(f, n)
        labels = {l["name"] for l in pr["labels"]}
        if (pr.get("headRepositoryOwner") or {}).get("login", "").lower() != REPO.split("/")[0].lower():
            if not pr["isDraft"]:
                adopt_fork_pr(pr)
            continue
        lane = lane_of(pr["labels"])
        if "needs-human" in labels and "hold" not in labels:   # agents may not park PRs on humans; the brain keeps going
            edit_labels(n, remove=["needs-human"] + [l for l in labels if l.startswith("nh:")])
            log(f"PR #{n}: removed needs-human (brain still handling it)")
        if pr["isDraft"] or "hold" in labels or branch in branches:
            continue
        key = f"pr{n}"
        with lock:
            if key in running:
                continue
        attempts = sum(1 for l in labels if l.startswith("attempt-"))
        if pr["mergeable"] == "UNKNOWN":      # GitHub computes this lazily; the REST endpoint answers reliably
            m = (gh_json("api", f"repos/{REPO}/pulls/{n}") or {}).get("mergeable")
            pr["mergeable"] = {True: "MERGEABLE", False: "CONFLICTING"}.get(m, "UNKNOWN")
            if pr["mergeable"] == "UNKNOWN":
                continue
        sha = pr["headRefOid"]
        state = ci_state(sha)
        problem = None
        verdict = reviewed_verdict(n, sha)
        if pr["mergeable"] == "CONFLICTING":
            problem = "merge conflict with main"
        elif state == "failure":
            problem = "CI checks are failing (see `gh pr checks`)"
        elif verdict and not verdict.startswith("VERDICT: APPROVE") and state == "success":
            # this exact commit was already rejected: never review it again, go straight to a fix (or a decision)
            if (n, sha) not in _skip_logged:
                _skip_logged.add((n, sha))
                bump("re_reviews_avoided")
                log(f"PR #{n}: {sha[:7]} already reviewed ({verdict[:60]}); fixing instead of re-reviewing")
            problem = f"Reviewer asked for changes: {verdict}"
        if problem == "merge conflict with main":   # main moved; not the PR's fault, never ask a human
            if auto_rebase(n, branch):
                continue                              # seconds, no AI needed; CI re-runs on the new head
            if busy(lane) >= cfg[lane]["max"]:
                continue
            spawn(key, lane, branch, task_fix, n, branch, problem, lane)
            continue
        if problem:
            if attempts >= 2:                     # the head decides; humans only get genuine product questions
                if state_decided(n) == sha:       # the head already decided on this exact commit and nothing changed
                    flag(n, f"still blocked on the same commit after a head decision: {problem}", lane, is_pr=True)
                    continue
                if busy("head") < cfg["head"]["max"]:
                    spawn(key, "head", branch, decide_stuck_pr, n, branch, f"still failing after 2 fixes: {problem}", lane, sha)
                continue
            if busy(lane) >= cfg[lane]["max"]:
                continue
            edit_labels(n, add=[f"attempt-{attempts + 1}"])
            spawn(key, lane, branch, task_fix, n, branch, problem, lane)
        elif state == "success" and pr["mergeable"] == "MERGEABLE":
            older = sorted({hot_claimed[f] for f in hot if f in hot_claimed})
            if older:                             # an older PR on the same hot file merges first
                if (n, sha, "hot") not in _skip_logged:
                    _skip_logged.add((n, sha, "hot"))
                    log(f"PR #{n}: waiting for older #{older[0]} (same hot file)")
                continue
            for f in hot:
                hot_claimed.setdefault(f, n)
            if busy("head") >= cfg["head"]["max"]:
                continue
            spawn(key, "head", branch, task_review, n, branch, sha, lane)


_skip_logged = set()


def state_decided(n):
    return state().get("decided", {}).get(str(n))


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
            edit_labels(n, remove=list(UNHOLD_LABELS))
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
    if frozen():
        if not last_autopilot.get("frozen"):
            last_autopilot["frozen"] = time.time()
            log(f"autopilot off: feature freeze since {FEATURE_FREEZE}")
        return
    issues = gh_json("issue", "list", "-R", REPO, "--state", "open", "--json", "number,labels", "--limit", "200") or []
    for lane in LANE_NAMES:
        if busy(lane) or time.time() - last_autopilot.get(lane, 0) < AUTOPILOT_EVERY_MIN * 60:
            continue
        open_work = [i for i in issues if lane_of(i["labels"]) == lane and {l["name"] for l in i["labels"]} & AGENT_WORK]
        if open_work:          # lane still has agent work queued or running (cap: never above LANE_ISSUE_CAP)
            continue
        last_autopilot[lane] = time.time()
        spawn(f"auto-{lane}", lane, "", task_autopilot, lane, max(0, LANE_ISSUE_CAP - len(open_work)))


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
DEPLOY_GAP_SEC = int(os.environ.get("DEPLOY_GAP_SEC", "300"))


def deploy_if_needed(cfg):
    sha = sh("git", "rev-parse", "origin/main", cwd=CLONE).strip()
    last = open(STATE_FILE).read().strip() if os.path.exists(STATE_FILE) else ""
    with lock:
        if sha == last or "deploy" in running:
            return
    if not os.path.exists(os.path.join(CLONE, "scripts", "deploy.sh")):
        return
    if last and os.path.exists(STATE_FILE) and time.time() - os.path.getmtime(STATE_FILE) < DEPLOY_GAP_SEC:
        return                                    # batch merges: fewer restarts, less downtime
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


LOG_RE = re.compile(r"(?:(?:i|pr)\d+-)?([a-z]+)(?:-[a-z0-9]+)?-(\d{9,})\.log$")
metrics = {"html": "", "t": 0.0}
_issue_created = {}


def refresh_metrics(force=False):
    """Dashboard numbers so the team can see if the brain gets better: from agent log files + merged PRs on GitHub."""
    if not force and time.time() - metrics["t"] < 300:
        return
    metrics["t"] = time.time()
    now, win = time.time(), METRICS_WINDOW_H * 3600
    runs = collections.Counter()
    try:
        for f in os.listdir(LOGS):
            m = LOG_RE.match(f)
            if m and now - int(m.group(2)) <= win:
                runs[m.group(1)] += 1
    except OSError:
        pass
    merged = gh_list("pr", "list", "-R", REPO, "--state", "merged", "--search", f"merged:>={iso_utc(now - win)}",
                     "--limit", "300", fields="number,mergedAt,closingIssuesReferences")
    lead = []
    for p in merged:
        refs = p.get("closingIssuesReferences") or []
        if not refs:
            continue
        k = refs[0]["number"]
        if k not in _issue_created:
            d = gh_json("issue", "view", str(k), "-R", REPO, "--json", "createdAt") or {}
            _issue_created[k] = ts(d["createdAt"]).timestamp() if d.get("createdAt") else None
        if _issue_created[k]:
            lead.append((ts(p["mergedAt"]).timestamp() - _issue_created[k]) / 60)
    nm = len(merged)
    queue = collections.Counter()
    for i in snapshot["issues"]:
        if {l["name"] for l in i["labels"]} & {"agent-ready", "agent-plan"}:
            queue[lane_of(i["labels"])] += 1
    c = state()["counters"]
    per = lambda k: f"{runs[k] / nm:.2f}" if nm else "–"
    cells = [("merges/hour", f"{nm / METRICS_WINDOW_H:.1f}"), ("reviews/merge", per("review")),
             ("fixes/merge", per("fix")), ("implements/merge", per("implement")),
             ("median issue→merge", f"{statistics.median(lead):.0f} min" if lead else "–"),
             ("queue (ready+plan)", " · ".join(f"{ln} {queue[ln]}" for ln in LANE_NAMES))]
    since = ("re-reviews avoided", c.get("re_reviews_avoided", 0)), ("check.sh 1st pass / retry ok / still red",
             f'{c.get("check_first_pass", 0)} / {c.get("check_retry_pass", 0)} / {c.get("check_retry_fail", 0)}'), \
        ("stuck re-queued / closed", f'{c.get("stuck_requeued", 0)} / {c.get("stuck_closed", 0)}'), \
        ("dup issues closed", c.get("dup_issues_closed", 0)), ("hot-file rebases", c.get("hot_rebases", 0)), \
        ("stub errors ignored", errwatch.get("ignored", 0))
    e = html.escape
    metrics["html"] = (
        f'<section style="margin-top:12px"><h2>Metrics · last {METRICS_WINDOW_H:g} h</h2><div class="kpis">'
        + "".join(f'<div><b>{e(str(v))}</b><span>{e(k)}</span></div>' for k, v in cells)
        + f'</div><p class="meta">runs: {e(", ".join(f"{k} {v}" for k, v in runs.most_common()))} · merges {nm} · '
        + " · ".join(f"{e(k)}: {e(str(v))}" for k, v in since) + " (counters since state file start)</p></section>")


def refresh_snapshot():
    snapshot["issues"] = gh_json("issue", "list", "-R", REPO, "--state", "open",
                                 "--json", "number,title,url,labels,assignees", "--limit", "200") or []
    snapshot["prs"] = gh_json("pr", "list", "-R", REPO, "--state", "open",
                              "--json", "number,title,url,labels,author", "--limit", "50") or []
    snapshot["updated"] = f"{datetime.now():%H:%M:%S}"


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
    return (metrics["html"] + f'<p class="meta">Claude 5h: {int(claude_limit["util"] * 100)}%{" → on Gemini until reset" if claude_limit["util"] >= CLAUDE_SWITCH_AT or claude_limit["blocked"] else ""} · App: {app} · deploy: {e(snapshot["deploy"])} · QA: {e(snapshot["qa"])} · board updated {e(snapshot["updated"])} · '
            f'<span style="color:var(--warn)">in progress</span> · <span style="color:var(--bad)">needs human</span></p>'
            f'<div class="grid">{"".join(cols)}</div><div class="grid">'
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
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-top:6px}}
.kpis div{{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:8px}}
.kpis b{{display:block;font-size:20px;color:var(--acc)}}.kpis span{{color:var(--mut);font-size:12px}}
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
    did = (owners.get("people", {}).get(login) or {}).get("notify_id")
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


seen_running = {}          # task key -> last time we saw it running


def refs_issue(p, n, closing=False):
    title, body = p.get("title") or "", p.get("body") or ""
    if title.startswith(f"#{n}:") or p.get("headRefName", "").startswith(f"{n}-"):
        return True
    if closing:
        return bool(re.search(rf"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#{n}\b", body, re.I))
    return bool(re.search(rf"#{n}\b", title + " " + body))


def stuck_issues(cfg):
    """Every cycle: `in-progress` issues the brain picked up, with no task running for >STUCK_MIN and no open PR,
    are re-queued once; the second time they are closed as not planned (with the reason)."""
    now = time.time()
    with lock:
        keys = set(running)
    for k in keys:
        seen_running[k] = now
    issues = gh_list("issue", "list", "-R", REPO, "-l", "in-progress", "--state", "open", "--limit", "100",
                     fields="number,title,labels,comments")
    if not issues:
        return
    prs = gh_list("pr", "list", "-R", REPO, "--state", "open", "--limit", "100", fields="number,title,body,headRefName")
    merged = gh_list("pr", "list", "-R", REPO, "--state", "merged", "--search", f"merged:>={iso_utc(now - 86400)}",
                     "--limit", "100", fields="number,title,body,headRefName")
    for it in issues:
        n = it["number"]
        names = {l["name"] for l in it["labels"]}
        if names & {"needs-human", "hold", "epic"}:
            continue
        bot = [c for c in it["comments"] if c["body"].startswith(BOT)]
        if not any(c["body"].startswith(f"{BOT} Picked up") for c in bot):
            continue                                     # not the brain's
        if f"i{n}" in keys or f"f{n}" in keys:
            continue
        idle_since = max(seen_running.get(f"i{n}", PROC_START), seen_running.get(f"f{n}", 0), ts(bot[-1]["createdAt"]).timestamp())
        if now - idle_since < STUCK_MIN * 60:
            continue
        if any(refs_issue(p, n) for p in prs):
            continue                                     # a PR carries it; manage_prs moves that along
        done = next((p for p in merged if refs_issue(p, n, closing=True)), None)
        if done:
            sh("gh", "issue", "close", str(n), "-R", REPO, "-c",
               f"{BOT} Done in #{done['number']} (merged); closing the leftover in-progress issue.", check=False)
            log(f"#{n}: stuck in-progress but done in #{done['number']}; closed")
            continue
        st = state()
        tries = st["stuck"].get(str(n), 0)
        if tries >= 1:
            edit_labels(n, remove=["in-progress"])
            sh("gh", "issue", "close", str(n), "-R", REPO, "-r", "not planned", "-c",
               f"{BOT} Closing as not planned: this got stuck twice (picked up, agent finished or died, but no PR came out "
               f"of it, even after one re-queue). Reopen with more detail / a smaller scope if it is still needed.", check=False)
            log(f"#{n}: stuck twice, closed as not planned")
            bump("stuck_closed")
        else:
            label = "brain-kickoff" if "kickoff" in names else "agent-ready"
            edit_labels(n, add=[label], remove=["in-progress"])
            comment(n, f"Stuck: in progress for >{STUCK_MIN} min with no agent running and no PR. Re-queued once with "
                       f"`{label}`; if it gets stuck again I'll close it.")
            log(f"#{n}: stuck in-progress, re-queued")
            bump("stuck_requeued")
        with state_lock:
            st["stuck"][str(n)] = tries + 1
        save_state()


def main():
    if not ONCE:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", DASH_PORT), Dash)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        recover_orphans()
    except Exception as e:
        log(f"recover error: {e}")
    log(f"claude switch to gemini at {int(CLAUDE_SWITCH_AT * 100)}% of the 5-hour window")
    log(f"brain for {REPO}: lanes {json.dumps(lanes_cfg())}, timeout {TASK_TIMEOUT_MIN} min, poll {POLL_SEC}s")
    log(f"gh {gh_version()}; feature freeze {FEATURE_FREEZE} ({'active' if frozen() else 'not yet'}); "
        f"hot files {', '.join(HOT_FILES)}{'; DRY RUN' if DRY_RUN else ''}")
    while True:
        try:
            ensure_clone()
            cfg = lanes_cfg()
            for step in (dedupe_human_flags, triage_unlabeled, claim_issues, unhold_prs, manage_prs, stuck_issues, followups,
                         release_epics, autopilot, deploy_if_needed, qa, watch_errors):
                try:
                    step(cfg)
                except Exception as e:
                    log(f"{step.__name__} error: {e}")
            escalate()
            refresh_snapshot()
            try:
                refresh_metrics()
            except Exception as e:
                log(f"metrics error: {e}")
        except Exception as e:
            log(f"cycle error: {e}")
        if ONCE:
            while running:
                time.sleep(2)
            return
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
