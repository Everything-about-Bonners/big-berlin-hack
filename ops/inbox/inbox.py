#!/usr/bin/env python3
"""Team inbox: a phone-first web app for the humans of the team.

Each person opens their personal link (…/team/?u=<token>), sees only the questions meant for them
(`needs-human` items in their lane), answers in plain words, or asks the brain for something new.
Answers become GitHub comments, so the brain picks them up. Web push notifies the right person.

Env: REPO, GH_TOKEN (from /etc/bbh/dispatcher.env), INBOX_PORT (8091), INBOX_DIR (/srv/bbh/inbox),
OWNERS_FILE (/srv/bbh/repo/docs/owners.json), ESCALATE_MIN (20).
"""
import json, os, re, subprocess, threading, time, traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pywebpush import WebPushException, webpush

REPO = os.environ["REPO"]
PORT = int(os.environ.get("INBOX_PORT", "8091"))
DIR = os.environ.get("INBOX_DIR", "/srv/bbh/inbox")
OWNERS_FILE = os.environ.get("OWNERS_FILE", "/srv/bbh/repo/docs/owners.json")
ESCALATE_MIN = int(os.environ.get("ESCALATE_MIN", "20").split(",")[0])
STATE = os.path.join(DIR, "state.json")
VAPID_PRIV = os.path.join(DIR, "vapid_private.pem")
VAPID_PUB = open(os.path.join(DIR, "vapid_public.txt")).read().strip()
BASE = "/team"
HUMAN_TYPES = {"nh:phone", "nh:keys", "nh:decision"}   # the only kinds of questions that reach phones
APP_ENV = os.environ.get("APP_ENV_FILE", "/etc/bbh/app.env")
SECRETISH = re.compile(r"(tvly-|f13_|sk-|AIza|ghp_|github_pat_|xox[bp]-|-----BEGIN|password|passwd|pwd\s*[:=]|secret\s*[:=]|api[ _-]?key\s*[:=]|token\s*[:=])"
                       r"|[A-Za-z0-9_\-]{32,}", re.I)
KEY_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
BOT = "🤖"
lock = threading.Lock()


def log(m):
    print(f"{datetime.now():%H:%M:%S} {m}", flush=True)


def gh(*args, inp=None):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, input=inp, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:300])
    return r.stdout


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------- state ----------
def load():
    try:
        return json.load(open(STATE))
    except Exception:
        return {"users": {}, "subs": {}, "notified": {}}


def save(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, STATE)


def owners():
    try:
        return json.load(open(OWNERS_FILE))
    except Exception:
        return {}


def user_lane(login):
    for lane, people in owners().get("lanes", {}).items():
        if login in people:
            return lane
    return "head"


def lane_of(labels):
    for l in labels:
        if l["name"].startswith("lane:"):
            return l["name"][5:]
    return "head"


def recipients(lane):
    lanes = owners().get("lanes", {})
    return lanes.get(lane) or lanes.get("head") or []


# ---------- items ----------
_cache = {"t": 0, "items": []}


def items(force=False):
    if not force and time.time() - _cache["t"] < 15:
        return _cache["items"]
    out = []
    for kind in ("issue", "pr"):
        rows = json.loads(gh(kind, "list", "-R", REPO, "-l", "needs-human", "--state", "open",
                             "--json", "number,title,body,url,labels,comments,createdAt", "--limit", "50") or "[]")
        for r in rows:
            names = {l["name"] for l in r["labels"]}
            if kind == "pr" or not names & HUMAN_TYPES:
                continue        # PRs, reviews and agent failures are the brain's job, not a human question
            comments = r.get("comments", [])
            bot = [c for c in comments if c["body"].startswith(BOT)]
            human = [c for c in comments if not c["body"].startswith(BOT)]
            question = (r.get("body") or "").lstrip(BOT).strip()
            if bot and (not human or ts(bot[-1]["createdAt"]) > ts(human[-1]["createdAt"])) and len(comments) > 1:
                question = bot[-1]["body"].lstrip(BOT).strip() + "\n\n— original —\n" + question
            waiting = bool(human) and (not bot or ts(human[-1]["createdAt"]) > ts(bot[-1]["createdAt"]))
            lane = lane_of(r["labels"])
            out.append({
                "n": r["number"], "kind": kind, "title": r["title"].replace("Needs human:", "").strip(),
                "question": question[:2500], "url": r["url"], "lane": lane, "to": recipients(lane),
                "age_min": int((datetime.now(timezone.utc) - ts(r["createdAt"])).total_seconds() / 60),
                "waiting_for_brain": waiting, "bot_count": len(bot),
                "last_answer": (human[-1]["body"][:300] if human else ""),
            })
    _cache.update(t=time.time(), items=out)
    return out


# ---------- request tracking ----------
_req_cache = {"t": 0, "rows": []}
REQ_MARK = re.compile(r"<!-- requester:([A-Za-z0-9-]+) -->")


def requester_of(body, users_by_name):
    m = REQ_MARK.search(body or "")
    if m:
        return m.group(1)
    m = re.search(r"Requested by \*\*(.+?)\*\* via the team app", body or "")
    return users_by_name.get(m.group(1)) if m else None


def requests(force=False):
    """All team-app requests with their sub-tasks and a status."""
    if not force and time.time() - _req_cache["t"] < 30:
        return _req_cache["rows"]
    st = load()
    by_name = {u["name"]: u["login"] for u in st["users"].values()}
    reqs = json.loads(gh("issue", "list", "-R", REPO, "--state", "all", "--search", "\"via the team app\" in:body",
                         "--json", "number,title,body,state,createdAt,closedAt,labels,comments", "--limit", "60") or "[]")
    allsub = json.loads(gh("issue", "list", "-R", REPO, "--state", "all", "--search", "\"Part of #\" in:body",
                           "--json", "number,title,body,state,labels", "--limit", "300") or "[]")
    rows = []
    for r in reqs:
        who = requester_of(r.get("body"), by_name)
        if not who:
            continue
        n = r["number"]
        subs = [x for x in allsub if re.search(rf"Part of #{n}\b", x.get("body") or "")]
        done = sum(1 for x in subs if x["state"] == "CLOSED")
        names = {l["name"] for l in r["labels"]}
        bot = [c for c in r.get("comments", []) if c["body"].startswith(BOT)]
        human = [c for c in r.get("comments", []) if not c["body"].startswith(BOT)]
        if r["state"] == "CLOSED":
            status = "done"
        elif subs and done == len(subs):
            status = "done"
        elif any("in-progress" in {l["name"] for l in x["labels"]} for x in subs) or (subs and done):
            status = "building"
        elif subs:
            status = "planned"
        elif "in-progress" in names:
            status = "planning"
        else:
            status = "received"
        last = (bot[-1]["body"].lstrip(BOT).strip() if bot else "")
        last = re.sub(r"\s+", " ", re.sub(r"[#*`>]", "", last))[:220]
        rows.append({
            "n": r["number"], "who": who, "title": r["title"].replace("Request: ", ""), "status": status,
            "done": done, "total": len(subs), "created": r["createdAt"], "update": last,
            "waiting_on_human": "needs-human" in names,
            "replies": [re.sub(r"^\*\*.*?\*\* \(team app\): ", "", c["body"])[:200] for c in human][-3:],
            "subs": [{"n": x["number"], "title": x["title"], "state": "done" if x["state"] == "CLOSED" else
                      ("building" if "in-progress" in {l["name"] for l in x["labels"]} else "todo")} for x in subs],
            "open": r["state"] == "OPEN",
        })
    rows.sort(key=lambda x: x["created"], reverse=True)
    _req_cache.update(t=time.time(), rows=rows)
    return rows


def brain_status():
    try:
        rows = json.loads(gh("issue", "list", "-R", REPO, "-l", "in-progress", "--state", "open",
                             "--json", "number,title", "--limit", "30") or "[]")
        prs = json.loads(gh("pr", "list", "-R", REPO, "--state", "open", "--json", "number", "--limit", "50") or "[]")
        merged = json.loads(gh("pr", "list", "-R", REPO, "--state", "merged", "--json", "number,title,mergedAt",
                               "--limit", "5") or "[]")
        return {"working_on": [f"#{r['number']} {r['title']}" for r in rows][:8], "open_prs": len(prs),
                "recently_merged": [f"#{m['number']} {m['title']}" for m in merged]}
    except Exception as e:
        return {"error": str(e)}


# ---------- push ----------
def push(login, title, body, url):
    with lock:
        st = load()
        subs = st["subs"].get(login, [])
    dead = []
    for sub in subs:
        try:
            webpush(subscription_info=sub, data=json.dumps({"title": title, "body": body, "url": url}),
                    vapid_private_key=VAPID_PRIV, vapid_claims={"sub": "mailto:brain@35-234-86-120.sslip.io"}, ttl=3600)
        except WebPushException as e:
            if e.response is not None and e.response.status_code in (404, 410):
                dead.append(sub)
            log(f"push to {login} failed: {e}")
    if dead:
        with lock:
            st = load()
            st["subs"][login] = [s for s in st["subs"].get(login, []) if s not in dead]
            save(st)
    return len(subs) - len(dead)


def notifier():
    while True:
        try:
            st = load()
            users = {u["login"]: tok for tok, u in st["users"].items()}
            head = (owners().get("lanes", {}).get("head") or [None])[0]
            changed = False
            for it in items(force=True):
                if it["waiting_for_brain"]:
                    continue
                key = f'{it["kind"]}{it["n"]}'
                stage = f'q{it["bot_count"]}'
                prev = st["notified"].get(key, "")
                for login in it["to"]:
                    if login in users and not prev.startswith(stage):
                        push(login, f'Question for you ({it["lane"]})', it["title"][:120],
                             f'{BASE}/?u={users[login]}#{key}')
                if not prev.startswith(stage):
                    st["notified"][key] = stage
                    changed = True
                elif it["age_min"] >= ESCALATE_MIN and "esc" not in prev and head in users and head not in it["to"]:
                    push(head, f'Unanswered {it["age_min"]} min', it["title"][:120], f'{BASE}/?u={users[head]}#{key}')
                    st["notified"][key] = prev + "esc"
                    changed = True
            for rq in requests(force=True):
                key = f"req{rq['n']}"
                if rq["open"] and rq["total"] and rq["done"] == rq["total"]:
                    gh("issue", "close", str(rq["n"]), "-R", REPO, "-c",
                       f"{BOT} Done: all {rq['total']} sub-tasks are merged and deployed.")
                    _req_cache["t"] = 0
                if rq["status"] != st["notified"].get(key) and rq["status"] in ("planned", "done"):
                    if rq["who"] in users:
                        msg = (f"Planned into {rq['total']} tasks" if rq["status"] == "planned" else "Done and deployed ✓")
                        push(rq["who"], f"Your request: {msg}", rq["title"][:120], f"{BASE}/?u={users[rq['who']]}#req{rq['n']}")
                    st["notified"][key] = rq["status"]
                    changed = True
            if changed:
                with lock:
                    cur = load()
                    cur["notified"] = st["notified"]
                    save(cur)
        except Exception as e:
            log(f"notifier: {e}")
        time.sleep(30)


# ---------- http ----------
def page():
    return open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")).read()


class H(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def user(self, token):
        return load()["users"].get(token or "")

    def do_GET(self):
        path, _, q = self.path.partition("?")
        params = dict(p.split("=", 1) for p in q.split("&") if "=" in p)
        rel = path[len(BASE):] if path.startswith(BASE) else path
        if rel in ("", "/"):
            tok = params.get("u", "")
            return self.reply(200, page().replace("__U__", f"?u={tok}" if tok.isalnum() else ""), "text/html; charset=utf-8")
        if rel == "/sw.js":
            return self.reply(200, SW_JS, "application/javascript")
        if rel == "/manifest.json":
            tok = params.get("u", "")
            m = json.loads(MANIFEST)
            if tok.isalnum():
                m["start_url"] = f"/team/?u={tok}"
            return self.reply(200, json.dumps(m), "application/manifest+json")
        if rel.startswith("/icon-") and rel.endswith(".png"):
            f = os.path.join(DIR, "static", rel[1:])
            if os.path.exists(f):
                return self.reply(200, open(f, "rb").read(), "image/png")
        u = self.user(params.get("u"))
        if rel == "/api/me":
            return self.reply(200, {"user": u, "vapid": VAPID_PUB}) if u else self.reply(403, {"error": "unknown link"})
        if not u:
            return self.reply(403, {"error": "unknown link"})
        if rel == "/api/requests":
            rows = requests()
            mine = [r for r in rows if r["who"] == u["login"]]
            team = [r for r in rows if r["who"] != u["login"]]
            return self.reply(200, {"mine": mine, "team": team})
        if rel == "/api/inbox":
            all_items = items()
            mine = [i for i in all_items if u["login"] in i["to"]]
            others = [i for i in all_items if u["login"] not in i["to"]]
            return self.reply(200, {"mine": mine, "others": others, "brain": brain_status()})
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        path, _, q = self.path.partition("?")
        params = dict(p.split("=", 1) for p in q.split("&") if "=" in p)
        rel = path[len(BASE):] if path.startswith(BASE) else path
        u = self.user(params.get("u"))
        if not u:
            return self.reply(403, {"error": "unknown link"})
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        except ValueError:
            return self.reply(400, {"error": "bad json"})
        try:
            if rel == "/api/key":
                name = (data.get("name") or "").strip().upper()
                value = (data.get("value") or "").strip()
                if not KEY_NAME.match(name) or not value or "\n" in value:
                    return self.reply(400, {"error": "name like TAVILY_API_KEY and a one-line value"})
                with lock:
                    lines = [l for l in open(APP_ENV).read().splitlines() if not l.startswith(name + "=")] if os.path.exists(APP_ENV) else []
                    lines.append(f"{name}={value}")
                    old = os.umask(0o077)
                    with open(APP_ENV + ".tmp", "w") as f:
                        f.write("\n".join(lines) + "\n")
                    os.umask(old)
                    os.replace(APP_ENV + ".tmp", APP_ENV)
                try:
                    os.remove(os.path.join(os.path.dirname(DIR), "deployed_sha"))   # brain redeploys with the new env
                except FileNotFoundError:
                    pass
                gh("issue", "create", "-R", REPO, "-t", f"Key added: {name}", "-l", "agent-ready", "-l", "lane:head", "-F", "-",
                   inp=f"{u['name']} added `{name}` to /etc/bbh/app.env on the VM (value not shown). "
                       f"Make sure the app reads it, verify the integration works live, and close this issue.")
                log(f"{u['login']} set key {name}")
                return self.reply(200, {"ok": True})
            if rel == "/api/reply":
                text = (data.get("text") or "").strip()
                n = int(data["n"])
                if not text:
                    return self.reply(400, {"error": "empty"})
                if SECRETISH.search(text):
                    return self.reply(422, {"error": "This looks like a key or password. Use the 🔑 key box instead."})
                gh("issue", "reopen", str(n), "-R", REPO) if data.get("reopen") else None
                gh("api", f"repos/{REPO}/issues/{n}/comments", "-F", "body=@-",
                   inp=f"**{u['name']}** (team app): {text}\n\n@brain please act on this follow-up for this request.")
                _req_cache["t"] = 0
                log(f"{u['login']} replied on request #{n}")
                return self.reply(200, {"ok": True})
            if rel == "/api/answer":
                text = (data.get("text") or "").strip()
                if SECRETISH.search(text) and not data.get("force"):
                    return self.reply(422, {"error": "This looks like a key or password. Answers are PUBLIC on GitHub. "
                                                     "Use the 🔑 Give the brain a key box instead."})
                n = int(data["n"])
                if not text:
                    return self.reply(400, {"error": "empty"})
                gh("api", f"repos/{REPO}/issues/{n}/comments", "-F", "body=@-",
                   inp=f"**{u['name']}** (team app): {text}")
                _cache["t"] = 0
                log(f"{u['login']} answered #{n}")
                return self.reply(200, {"ok": True})
            if rel == "/api/ask":
                text = (data.get("text") or "").strip()
                if SECRETISH.search(text):
                    return self.reply(422, {"error": "This looks like a key or password. Use the 🔑 key box instead."})
                if not text:
                    return self.reply(400, {"error": "empty"})
                lane = data.get("lane") or user_lane(u["login"])
                title = "Request: " + text.splitlines()[0][:70]
                url = gh("issue", "create", "-R", REPO, "-t", title, "-F", "-", "-l", "agent-plan", "-l", f"lane:{lane}",
                         inp=f"{text}\n\nRequested by **{u['name']}** via the team app.\n<!-- requester:{u['login']} -->").strip()
                _req_cache["t"] = 0
                log(f"{u['login']} asked: {title}")
                return self.reply(200, {"ok": True, "url": url})
            if rel == "/api/subscribe":
                with lock:
                    st = load()
                    subs = st["subs"].setdefault(u["login"], [])
                    if data not in subs:
                        subs.append(data)
                    save(st)
                sent = push(u["login"], "Notifications are on", "You'll get a ping when the brain needs you.", f"{BASE}/?u={params.get('u')}")
                return self.reply(200, {"ok": True, "test_sent": sent})
        except Exception as e:
            traceback.print_exc()
            return self.reply(500, {"error": str(e)[:300]})
        self.reply(404, {"error": "not found"})

    def log_message(self, *a):
        pass


SW_JS = """
self.addEventListener('push', e => {
  let d = {}; try { d = e.data.json(); } catch (_) { d = {title: 'Brain', body: e.data && e.data.text()}; }
  e.waitUntil(self.registration.showNotification(d.title || 'Brain', {body: d.body || '', data: {url: d.url || '/team/'},
    icon: '/team/icon-192.png', badge: '/team/icon-192.png'}));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(clients.matchAll({type: 'window'}).then(ws => {
    for (const w of ws) { if (w.url.includes('/team/')) { w.navigate(e.notification.data.url); return w.focus(); } }
    return clients.openWindow(e.notification.data.url);
  }));
});
"""

MANIFEST = json.dumps({
    "name": "Amtshelfer Team", "short_name": "Team", "start_url": "/team/", "scope": "/team/",
    "display": "standalone", "background_color": "#0f1514", "theme_color": "#0f1514",
    "icons": [{"src": "/team/icon-192.png", "sizes": "192x192", "type": "image/png"},
              {"src": "/team/icon-512.png", "sizes": "512x512", "type": "image/png"}]})


if __name__ == "__main__":
    threading.Thread(target=notifier, daemon=True).start()
    log(f"team inbox on :{PORT} for {REPO}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
