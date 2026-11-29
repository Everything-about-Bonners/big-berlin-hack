"""BureauCat admin dashboard: a small standalone service on the VM (stdlib only), served at /admin by Caddy.

Owner: lane:head. Runs on the host (systemd unit admin/bbh-admin.service, from the deploy checkout) because it
needs host access: scripts/deploy.sh, /etc/bbh/app.env, docker, the live settings file.

Login: ADMIN_TOKEN (env or /etc/bbh/app.env), compared in constant time. The browser gets an httpOnly, Secure,
SameSite=Strict session cookie; scripts can send `Authorization: Bearer <ADMIN_TOKEN>`. Every change is a POST with
a JSON body (no cross-site form posts), validated, written atomically and recorded in the audit log (never secret
values). Sections: overview, app config (live settings file, read by app/live_config.py), keys (names + status
only), ops (deploy / rollback / restart / cache clear / e2e check, one at a time; deploys share the flock
DEPLOY_LOCK with any other deployer on the VM), logs (redacted), content, audit. See docs/ARCHITECTURE.md.
"""

import fcntl
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
from app import case_types as ct  # noqa: E402 (stdlib-only module, shared with the app)


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


WORKDIR = _env("BBH_WORKDIR", "/srv/bbh")
CFG = {
    "settings": _env("APP_SETTINGS_FILE", f"{WORKDIR}/appconfig/settings.json"),
    "app_env": _env("APP_ENV_FILE", "/etc/bbh/app.env"),
    "audit": _env("ADMIN_AUDIT_FILE", f"{WORKDIR}/admin_audit.jsonl"),
    "deploy_dir": _env("DEPLOY_DIR", f"{WORKDIR}/deploy"),
    "state_file": _env("DEPLOYED_SHA_FILE", f"{WORKDIR}/deployed_sha"),
    "deploy_lock": _env("DEPLOY_LOCK", f"{WORKDIR}/deploy.lock"),
    "admin_state": _env("ADMIN_STATE_FILE", f"{WORKDIR}/admin_state.json"),
    "job_log": _env("ADMIN_JOB_LOG", f"{WORKDIR}/logs/admin-job.log"),
    "app": _env("APP_INTERNAL_URL", "http://127.0.0.1:8000"),
    "public": _env("PUBLIC_BASE_URL_ADMIN", "https://35-234-86-120.sslip.io"),
    "secure_cookie": _env("ADMIN_COOKIE_SECURE", "1") != "0",
}
BASE = "/admin"
IMAGE, PREV_IMAGE, BEFORE_RB = "bureaucat:latest", "bureaucat:previous", "bureaucat:before-rollback"
DEMO_QUESTION = "I moved from Bonn to Berlin. How do I register?"
SESSION_TTL_S = 12 * 3600
LOGIN_FAILS_PER_10_MIN = 10

LANGUAGES = ["en", "de", "uk", "ar", "ru", "tr", "es", "fr"]
KNOWN_MODELS = ["gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                "gemini-2.5-flash"]          # keep in sync with app/live_config.py KNOWN_MODELS
FLAGS = {"clarify": "Follow-up questions before answering", "voice": "Voice input + read aloud (Gradium)",
         "language_picker": "Language picker", "form_filling": "Official PDF form filling",
         "sms_verify": "SMS verification (Vonage)",
         "direct_actions": "Do it directly: booking links, phone, address per city (Tavily + Gemini)",
         "snap_letter": "Snap a letter: photo of an official letter -> deadline + steps (Gemini vision)",
         "tell_it_once": "Tell it once: prefill from your other cases + Download everything (packet)",
         "call_amt": "Call the Amt for me: AI phone call in German (Vonage Voice + Gradium). Off until a real "
                     "test call worked; calls only CALL_ALLOWED_NUMBERS"}
FLAGS_OFF = {"call_amt"}      # default off (same as app/live_config.py DEFAULT_OFF)
LIMITS = {"rate_per_min": (30, 1, 10000, "Questions per minute per IP", "RATE_LIMIT_PER_MIN"),
          "rate_per_day": (300, 1, 1000000, "Questions per day per IP", "RATE_LIMIT_PER_DAY"),
          "max_message_chars": (1000, 50, 2000, "Max message length (characters)", "ASK_MAX_CHARS"),
          "ask_budget_s": (60, 10, 180, "Answer time budget (seconds)", "ASK_BUDGET_S")}
DEFAULT_MODELS = {"answer": "gemini-3.5-flash", "understand": "gemini-3.5-flash-lite"}
DEFAULT_TTL = 86400
DOMAIN_RE = re.compile(r"^(?=.{3,253}$)([a-z0-9äöüß-]+\.)+[a-z]{2,}$")
KEY_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
LOGIN_NAME = re.compile(r"^[\w .@-]{1,40}$")
# Expected keys -> the integration (from /api/health) they power.
EXPECTED_KEYS = {
    "GEMINI_API_KEY": "gemini", "TAVILY_API_KEY": "tavily",
    "CLICKHOUSE_HOST": "clickhouse", "CLICKHOUSE_USER": "clickhouse", "CLICKHOUSE_PASSWORD": "clickhouse",
    "VONAGE_API_KEY": "vonage", "VONAGE_API_SECRET": "vonage", "GRADIUM_API_KEY": "gradium",
    "APP_SECRET": "config:app_secret", "PUBLIC_BASE_URL": "config:public_base_url",
    "ADMIN_TOKEN": "admin", "LOADTEST_TOKEN": "",
    # "Call the Amt for me" (app/calls.py): Vonage Voice Application + owned number, and the call allowlist
    # (comma-separated E.164 numbers; empty = calling disabled; never a real office or hotline).
    "VONAGE_APPLICATION_ID": "config:calls", "VONAGE_PRIVATE_KEY_B64": "config:calls",
    "VONAGE_VOICE_FROM": "config:calls", "CALL_ALLOWED_NUMBERS": "config:calls",
}

_mu = threading.Lock()


def log(m: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {m}", flush=True)


# ---------- helpers ----------
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic_write(path: str, text: str, mode: int = 0o644) -> None:
    path = os.path.realpath(path)
    if not path.startswith(os.path.realpath(WORKDIR) + os.sep):
        if not path.startswith(os.path.realpath("/tmp") + os.sep):
            if path not in [os.path.realpath(str(v)) for v in CFG.values()]:
                raise ValueError("Path traversal detected")
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    old = os.umask(0o077)
    try:
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        os.umask(old)
        if os.path.exists(tmp):
            os.remove(tmp)


def read_json(path: str, default):
    path = os.path.realpath(path)
    if not path.startswith(os.path.realpath(WORKDIR) + os.sep):
        if not path.startswith(os.path.realpath("/tmp") + os.sep):
            if path not in [os.path.realpath(str(v)) for v in CFG.values()]:
                raise ValueError("Path traversal detected")
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def sh(*args: str, cwd: str | None = None, timeout: int = 20) -> tuple[int, str]:
    try:
        r = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def http(url: str, data=None, timeout: float = 10, raw: bool = False, headers: dict | None = None):
    """(status, parsed JSON | bytes | text). Never raises; status 0 = no response."""
    if url == CFG["public"] or url.startswith(CFG["public"].rstrip("/") + "/"):
        safe_url = url
    elif url == CFG["app"] or url.startswith(CFG["app"].rstrip("/") + "/"):
        safe_url = url
    else:
        return 0, "SSRF attempt detected"
    body = json.dumps(data).encode() if data is not None else None
    if not safe_url.startswith(("http://", "https://")):
        return 0, "SSRF attempt detected"
    import http.client
    parsed = urllib.parse.urlparse(safe_url)
    try:
        if parsed.scheme == "https":
            conn = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=timeout)
        else:
            conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout)
        
        method = "POST" if body else "GET"
        req_headers = {"Content-Type": "application/json"} if body else {}
        if headers:
            req_headers.update(headers)
        path_query = parsed.path + ("?" + parsed.query if parsed.query else "")
        if not path_query:
            path_query = "/"
            
        conn.request(method, path_query, body=body, headers=req_headers)
        r = conn.getresponse()
        content, status = r.read(), r.status
        conn.close()
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"[:200]
    if raw:
        return status, content
    try:
        return status, json.loads(content)
    except ValueError:
        return status, content.decode("utf-8", "replace")[:300]


# ---------- redaction (logs, audit, job output) ----------
_REDACT = [
    (re.compile(r"(?i)\b(api[_-]?key|apikey|token|secret|password|passwd|authorization|x-goog-api-key|key)"
                r"(\"?\s*[:=]\s*\"?)(Bearer\s+)?[^\s\"',&}]+"), r"\1\2[redacted]"),
    (re.compile(r"(tvly-|AIza|sk-|ghp_|github_pat_|xox[bp]-|f13_)[A-Za-z0-9_\-]{6,}"), "[redacted]"),
    (re.compile(r"\b(?=[A-Za-z0-9_\-]*[A-Za-z])(?=[A-Za-z0-9_\-]*\d)(?![a-f0-9]{32,64}\b)[A-Za-z0-9_\-]{32,}\b"),
     "[redacted]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(r"\+\d[\d ]{6,16}\d"), "[phone]"),
    (re.compile(r"(?<![\d.:-])0\d{9,12}\b"), "[phone]"),
    (re.compile(r"\b[A-Z]{2}\d{2}(?: ?\d{4}){4,7}\b"), "[iban]"),
    (re.compile(r"\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b"), r"\1.x.x"),
]


def redact(text: str) -> str:
    for rx, rep in _REDACT:
        text = rx.sub(rep, text)
    return text


# ---------- audit ----------
def audit(login: str, action: str, summary) -> None:
    line = json.dumps({"time": now_iso(), "login": login, "action": action, "summary": redact(str(summary))[:600]},
                      ensure_ascii=False)
    with _mu, open(CFG["audit"], "a") as f:
        f.write(line + "\n")
    log(f"{login} {action}: {redact(str(summary))}"[:300])


def audit_tail(n: int = 100) -> list[dict]:
    try:
        lines = Path(CFG["audit"]).read_text(encoding="utf-8").splitlines()[-n:]
    except FileNotFoundError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


# ---------- auth ----------
def env_values() -> dict[str, str]:
    """{name: value} of the app key file. Values never leave this process."""
    try:
        lines = Path(CFG["app_env"]).read_text().splitlines()
    except (FileNotFoundError, PermissionError):
        return {}
    out = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def admin_token() -> str:
    """ADMIN_TOKEN from the environment, else from the key file (so it can be rotated without a restart)."""
    return os.environ.get("ADMIN_TOKEN", "").strip() or env_values().get("ADMIN_TOKEN", "")


def token_ok(given: str) -> bool:
    expected = admin_token()
    if len(expected) < 16 or not given:          # no (or a too short) token configured: login disabled
        return False
    return hmac.compare_digest(given.encode(), expected.encode())


SESSIONS: dict[str, dict] = {}
_fails: dict[str, list[float]] = {}


def new_session(name: str) -> str:
    sid = secrets.token_urlsafe(32)
    now = time.time()
    with _mu:
        for k in [k for k, s in SESSIONS.items() if s["exp"] < now]:
            del SESSIONS[k]
        SESSIONS[sid] = {"name": name, "exp": now + SESSION_TTL_S}
    return sid


def session_user(sid: str) -> str | None:
    s = SESSIONS.get(sid or "")
    if not s or s["exp"] < time.time():
        return None
    return s["name"]


def login_blocked(ip: str) -> bool:
    now = time.time()
    with _mu:
        _fails[ip] = [t for t in _fails.get(ip, []) if now - t < 600]
        return len(_fails[ip]) >= LOGIN_FAILS_PER_10_MIN


def login_failed(ip: str) -> None:
    with _mu:
        _fails.setdefault(ip, []).append(time.time())


# ---------- settings ----------
def default_domains() -> list[str]:
    try:
        txt = Path(CFG["deploy_dir"], "docs", "amtshelfer.md").read_text(encoding="utf-8")
        m = re.search(r"## Domain allowlist for the agent\s*```(?:text)?\n(.*?)```", txt, re.S)
        return sorted({d.strip() for d in m.group(1).replace("\n", ",").split(",") if d.strip()}) if m else []
    except Exception:
        return []


def env_default(key: str) -> int:
    default, *_, name = LIMITS[key]
    try:
        return int(float(env_values().get(name) or default))
    except ValueError:
        return default


def _num_ok(v, lo, hi) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


def effective_settings() -> dict:
    """The file merged with defaults: what the app currently uses (same rules as app/live_config.py)."""
    cur = read_json(CFG["settings"], {})
    cur = cur if isinstance(cur, dict) else {}
    fl, lim, mod, cache, content = (cur.get(k) if isinstance(cur.get(k), dict) else {}
                                    for k in ("flags", "limits", "models", "cache", "content"))
    langs = cur.get("languages") if isinstance(cur.get("languages"), list) else LANGUAGES
    ttl = cache.get("answer_ttl_s")
    return {
        "official_domains": cur.get("official_domains") or default_domains(),
        "custom_domains": bool(cur.get("official_domains")),
        "web_fallback": cur.get("web_fallback", True) is not False,
        "min_official": cur.get("min_official") if isinstance(cur.get("min_official"), int) else 3,
        "flags": {k: (fl.get(k) is True) if k in FLAGS_OFF else (fl.get(k, True) is not False) for k in FLAGS},
        "languages": [x for x in LANGUAGES if x in langs] or ["en"],
        "limits": {k: int(lim[k]) if _num_ok(lim.get(k), d[1], d[2]) else env_default(k) for k, d in LIMITS.items()},
        "models": {k: mod.get(k) if mod.get(k) in KNOWN_MODELS else v for k, v in DEFAULT_MODELS.items()},
        "cache": {"answer_ttl_s": int(ttl) if _num_ok(ttl, 0, 7 * 86400) else DEFAULT_TTL},
        "content": {"maintenance": content.get("maintenance") is True,
                    "maintenance_message": content.get("maintenance_message") or "",
                    "announcement": content.get("announcement") or ""},
    }


def _int(v, lo: int, hi: int, what: str) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{what}: must be a number")
    try:
        f = float(v)
    except ValueError:
        raise ValueError(f"{what}: must be a number") from None
    if f != int(f) or not lo <= f <= hi:
        raise ValueError(f"{what}: whole number between {lo} and {hi}")
    return int(f)


def _text(v, what: str, n: int = 500) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValueError(f"{what}: must be text")
    v = v.strip()
    if len(v) > n:
        raise ValueError(f"{what}: max {n} characters")
    if any(ord(c) < 32 for c in v):
        raise ValueError(f"{what}: one line, no control characters")
    return v


def validate_settings(d) -> dict:
    """Full settings from the dashboard -> the file content. Raises ValueError with a readable message."""
    if not isinstance(d, dict):
        raise ValueError("bad request")
    raw = d.get("official_domains")
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError("official domains: a list of domains")
    doms = sorted({x.strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").strip("/")
                   for x in raw if x.strip()})
    bad = [x for x in doms if not DOMAIN_RE.match(x)]
    if bad or not doms:
        raise ValueError(f"not a domain: {', '.join(bad[:5]) or '(empty list)'}")
    if len(doms) > 500:
        raise ValueError("max 500 domains")
    flags = d.get("flags") or {}
    if not isinstance(flags, dict) or any(not isinstance(flags.get(k, True), bool) for k in FLAGS):
        raise ValueError("flags must be on/off")
    langs = d.get("languages")
    if not isinstance(langs, list) or any(x not in LANGUAGES for x in langs):
        raise ValueError(f"languages: choose from {', '.join(LANGUAGES)}")
    if "en" not in langs:
        raise ValueError("English must stay enabled (it is the fallback language)")
    lim = d.get("limits") if isinstance(d.get("limits"), dict) else {}
    models = d.get("models") if isinstance(d.get("models"), dict) else {}
    for k in DEFAULT_MODELS:
        if models.get(k) not in KNOWN_MODELS:
            raise ValueError(f"model for {k}: choose a known model")
    content = d.get("content") if isinstance(d.get("content"), dict) else {}
    if not isinstance(d.get("web_fallback"), bool) or not isinstance(content.get("maintenance", False), bool):
        raise ValueError("switches must be on/off")
    cache = d.get("cache") if isinstance(d.get("cache"), dict) else {}
    out = {
        "official_domains": doms,
        "web_fallback": d["web_fallback"],
        "min_official": _int(d.get("min_official"), 0, 10, "min official sources"),
        "flags": {k: bool(flags.get(k, k not in FLAGS_OFF)) for k in FLAGS},
        "languages": [x for x in LANGUAGES if x in langs],
        "limits": {k: _int(lim.get(k), lo, hi, label) for k, (_, lo, hi, label, _env) in LIMITS.items()},
        "models": {k: models[k] for k in DEFAULT_MODELS},
        "cache": {"answer_ttl_s": _int(cache.get("answer_ttl_s"), 0, 7 * 86400, "answer cache TTL")},
        "content": {"maintenance": content.get("maintenance", False),
                    "maintenance_message": _text(content.get("maintenance_message"), "maintenance message"),
                    "announcement": _text(content.get("announcement"), "announcement")},
    }
    if out["limits"]["rate_per_day"] < out["limits"]["rate_per_min"]:
        raise ValueError("questions per day must be at least questions per minute")
    return out


def diff_summary(old: dict, new: dict, prefix: str = "") -> list[str]:
    out = []
    for k in sorted(set(old) | set(new)):
        a, b = old.get(k), new.get(k)
        if a == b or k == "custom_domains":
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            out += diff_summary(a, b, f"{prefix}{k}.")
        elif isinstance(a, list) and isinstance(b, list):
            add, rem = sorted(set(b) - set(a)), sorted(set(a) - set(b))
            out.append(f"{prefix}{k}: " + " ".join([f"+{x}" for x in add[:8]] + [f"-{x}" for x in rem[:8]]))
        else:
            ja, jb = json.dumps(a, ensure_ascii=False)[:60], json.dumps(b, ensure_ascii=False)[:60]
            out.append(f"{prefix}{k}: {ja} → {jb}")
    return out


def save_settings(login: str, data) -> dict:
    new = validate_settings(data)
    with _mu:
        cur = read_json(CFG["settings"], {})
        if isinstance(cur, dict) and "case_types" in cur:
            new["case_types"] = cur["case_types"]       # edited in its own section (save_case_types)
        old = effective_settings()
        atomic_write(CFG["settings"], json.dumps(new, indent=1, ensure_ascii=False) + "\n", 0o644)
    changes = diff_summary(old, {**new, "custom_domains": True})
    audit(login, "config", "; ".join(changes) or "no change")
    return {"ok": True, "changes": changes, "settings": effective_settings()}


# ---------- case types (app/case_types.py) ----------
def library_forms() -> list[dict]:
    """The form library of the deploy checkout (what the app validates form_ids against)."""
    out = []
    base = Path(CFG["deploy_dir"], "app", "forms", "library")
    for meta in sorted(base.glob("*/*/meta.json")) if base.is_dir() else []:
        try:                       # paths come from the deploy checkout, never from a request
            m = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and m.get("form_id"):
            out.append({"form_id": m["form_id"], "service": m.get("service"), "title": m.get("title_en")
                        or m.get("title_de") or m["form_id"], "scope": m.get("scope") or "city",
                        "where": m.get("city") or m.get("land_key") or m.get("city_key") or ""})
    return out


def case_types_payload() -> dict:
    cur = read_json(CFG["settings"], {})
    raw = cur.get("case_types") if isinstance(cur, dict) else None
    forms = library_forms()
    fids = {f["form_id"] for f in forms} if forms else None
    domains = effective_settings()["official_domains"]
    problem = None
    if raw is not None:
        try:
            ct.validate_all(raw, fids, set(domains))
        except ValueError as e:
            problem = f"The saved case types have a problem, the app ignores the broken parts: {e}"
    return {"case_types": ct.lenient(raw), "custom": raw is not None, "problem": problem, "defaults": ct.defaults(),
            "legacy": list(ct.LEGACY), "languages": list(ct.LANGUAGES), "forms": forms, "domains": domains,
            "updated": int(Path(CFG["settings"]).stat().st_mtime) if Path(CFG["settings"]).exists() else None}


def _type_changes(old: list[dict], new: list[dict]) -> list[str]:
    o, n = {t["id"]: t for t in old}, {t["id"]: t for t in new}
    out = [f"+{i}" for i in n if i not in o] + [f"-{i}" for i in o if i not in n]
    for i in n:
        if i in o and o[i] != n[i]:
            fields = [k for k in n[i] if o[i].get(k) != n[i].get(k)]
            out.append(f"{i}: " + ", ".join(f"enabled → {'on' if n[i]['enabled'] else 'off'}" if k == "enabled"
                                            else k for k in fields))
    if [t["id"] for t in old] != [t["id"] for t in new] and not out:
        out.append("order changed")
    return out


def check_case_types(items) -> list[dict]:
    """Strict validation (the dashboard's "Apply" and "Save"): raises ValueError with a readable message."""
    forms = library_forms()
    return ct.validate_all(items, {f["form_id"] for f in forms} if forms else None,
                           set(effective_settings()["official_domains"]))


def save_case_types(login: str, items) -> dict:
    new = check_case_types(items)
    with _mu:
        cur = read_json(CFG["settings"], {})
        cur = cur if isinstance(cur, dict) else {}
        old = ct.lenient(cur.get("case_types"))
        cur["case_types"] = new
        atomic_write(CFG["settings"], json.dumps(cur, indent=1, ensure_ascii=False) + "\n", 0o644)
    changes = _type_changes(old, new)
    audit(login, "case_types", "; ".join(changes) or "no change")
    return {"ok": True, "changes": changes, **case_types_payload()}


def test_case_type(items, message) -> dict:
    """The "Test" button: the app runs understand + clarify (POST /api/admin/case-types/test, admin token)."""
    if not isinstance(message, str) or not message.strip() or len(message) > 1000:
        raise ValueError("example question: 1–1000 characters")
    body = {"message": message.strip()}
    if items is not None:
        body["case_types"] = check_case_types(items)
    status, res = http(f"{CFG['app']}/api/admin/case-types/test", data=body, timeout=30,
                       headers={"Authorization": f"Bearer {admin_token()}"})
    if status == 200 and isinstance(res, dict):
        return res
    if status > 0:
        detail = res.get("detail") if isinstance(res, dict) else str(res)
        raise ValueError(f"app answered HTTP {status}: {detail or 'error'}")
    raise ValueError(f"app not reachable: {redact(str(res))[:120]}")


# ---------- deploy lock + jobs ----------
def try_lock():
    f = open(CFG["deploy_lock"], "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def lock_busy() -> bool:
    f = try_lock()
    if f is None:
        return True
    fcntl.flock(f, fcntl.LOCK_UN)
    f.close()
    return False


JOB: dict = {"id": 0, "kind": None, "running": False}
_job_mu = threading.Lock()


def job_state(since: int = 0) -> dict:
    with _job_mu:
        j = dict(JOB)
        j["log"] = list(JOB.get("log", []))[since:]
        j["log_len"] = len(JOB.get("log", []))
        j["steps"] = list(JOB.get("steps", []))
    return j


def _jlog(line: str) -> None:
    line = redact(line.rstrip("\n"))
    with _job_mu:
        JOB.setdefault("log", []).append(line)
        if len(JOB["log"]) > 3000:
            del JOB["log"][:500]
    try:
        with open(CFG["job_log"], "a") as f:
            f.write(f"{datetime.now():%H:%M:%S} {line}\n")
    except OSError:
        pass


def _step(name: str, ok: bool, detail="", ms: int | None = None) -> None:
    with _job_mu:
        JOB.setdefault("steps", []).append({"name": name, "ok": ok, "detail": redact(str(detail))[:300], "ms": ms})
    _jlog(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")


def job_running() -> bool:
    with _job_mu:
        return bool(JOB.get("running"))


def start_job(login: str, kind: str, fn, needs_lock: bool) -> tuple[int, dict]:
    if job_running():
        return 409, {"error": f"another action is running: {JOB['kind']} (started by {JOB.get('login')})"}
    lockf = try_lock() if needs_lock else None
    if needs_lock and lockf is None:
        return 409, {"error": "a deploy is already running (the brain or a teammate). Try again in a minute."}
    with _job_mu:
        if JOB.get("running"):
            if lockf:
                lockf.close()
            return 409, {"error": f"another action is running: {JOB['kind']}"}
        JOB.clear()
        JOB.update(id=int(time.time() * 1000), kind=kind, login=login, running=True, ok=None,
                   started=now_iso(), finished=None, log=[], steps=[])
        jid = JOB["id"]

    def run():
        ok = False
        try:
            ok = bool(fn())
        except Exception as e:
            traceback.print_exc()
            _jlog(f"crashed: {type(e).__name__}: {e}")
        finally:
            if lockf:
                fcntl.flock(lockf, fcntl.LOCK_UN)
                lockf.close()
            with _job_mu:
                JOB.update(running=False, ok=ok, finished=now_iso())
            audit(login, f"{kind} finished", "ok" if ok else "FAILED")
            _overview_cache["t"] = 0

    threading.Thread(target=run, daemon=True).start()
    audit(login, kind, "started")
    return 200, {"ok": True, "job": jid}


def _stream(cmd: list[str], cwd: str, env_extra: dict | None = None, timeout: int = 900) -> int:
    env = {**os.environ, **(env_extra or {})}
    env.pop("ADMIN_TOKEN", None)
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    t0 = time.time()
    for line in p.stdout:
        _jlog(line)
        if time.time() - t0 > timeout:
            p.terminate()
            _jlog("timeout: stopped")
            break
    return p.wait()


def skip_build_supported() -> bool:
    try:
        return "SKIP_BUILD" in Path(CFG["deploy_dir"], "scripts", "deploy.sh").read_text()
    except OSError:
        return False


def post_check() -> bool:
    s, h = http(f"{CFG['public']}/api/health", timeout=10)
    ok = s == 200 and isinstance(h, dict) and h.get("status") == "ok"
    _jlog(f"live check {CFG['public']}/api/health: {'ok' if ok else f'FAILED ({s})'}")
    return ok


def job_deploy() -> bool:
    d = CFG["deploy_dir"]
    rc, out = sh("git", "fetch", "-q", "origin", cwd=d, timeout=300)
    if rc:
        _jlog(f"git fetch failed: {out[-300:]}")
        return False
    _, sha = sh("git", "rev-parse", "origin/main", cwd=d)
    sha = sha.strip()
    sh("git", "checkout", "-q", "--force", sha, cwd=d, timeout=60)
    _jlog(f"deploying origin/main {sha[:7]}")
    rc = _stream(["bash", "scripts/deploy.sh"], d)
    atomic_write(CFG["state_file"], sha)        # same protocol as the brain: it won't redeploy this sha
    st = read_json(CFG["admin_state"], {})
    st.pop("rolled_back", None)
    atomic_write(CFG["admin_state"], json.dumps(st))
    _jlog(f"deploy {sha[:7]} {'ok' if rc == 0 else 'FAILED'}")
    return rc == 0 and post_check()


def job_restart() -> bool:
    if skip_build_supported():
        rc = _stream(["bash", "scripts/deploy.sh"], CFG["deploy_dir"], {"SKIP_BUILD": "1"})
    else:
        _jlog("deploy.sh has no SKIP_BUILD: rebuilding the deployed commit (still zero downtime)")
        rc = _stream(["bash", "scripts/deploy.sh"], CFG["deploy_dir"])
    return rc == 0 and post_check()


def job_rollback() -> bool:
    if not skip_build_supported():
        _jlog("rollback needs scripts/deploy.sh with SKIP_BUILD; deploy main first")
        return False
    rc, out = sh("docker", "image", "inspect", "-f", "{{.Id}} {{.Created}}", PREV_IMAGE)
    if rc:
        _jlog(f"no previous image ({PREV_IMAGE}) to roll back to")
        return False
    _, cur = sh("docker", "image", "inspect", "-f", "{{.Id}}", IMAGE)
    _jlog(f"current {cur.strip()[7:19]}, rolling back to {out.split()[0][7:19]} (built {out.split()[1][:19]})")
    sh("docker", "tag", IMAGE, BEFORE_RB)
    sh("docker", "tag", PREV_IMAGE, IMAGE)
    rc = _stream(["bash", "scripts/deploy.sh"], CFG["deploy_dir"], {"SKIP_BUILD": "1"})
    if rc != 0:
        sh("docker", "tag", BEFORE_RB, IMAGE)
        _jlog("rollback failed: image tag restored, the running container was kept")
        return False
    st = read_json(CFG["admin_state"], {})
    st["rolled_back"] = {"at": now_iso(), "image": out.split()[0][7:19]}
    atomic_write(CFG["admin_state"], json.dumps(st))
    return post_check()


def demo_cases() -> list[dict]:
    out = []
    fx = Path(CFG["deploy_dir"], "fixtures")
    try:
        for f in sorted(fx.iterdir()):
            if f.name.startswith("demo_case") and f.suffix == ".json":
                d = read_json(str(f), {})
                if isinstance(d, dict) and d.get("message"):
                    out.append(d)
    except OSError:
        pass
    out.sort(key=lambda d: d.get("message") != DEMO_QUESTION)
    return out


def _ms(t: float) -> int:
    return int((time.time() - t) * 1000)


def job_smoke() -> bool:
    app, pub = CFG["app"], CFG["public"]
    t = time.time()
    s, h = http(f"{pub}/api/health", timeout=10)
    modes = ", ".join(f"{k}: {v}" for k, v in h.get("integrations", {}).items()) if isinstance(h, dict) else str(h)
    _step("Live health (public URL)", s == 200 and isinstance(h, dict) and h.get("status") == "ok",
          f"HTTP {s} · {modes}", _ms(t))
    t = time.time()
    s, page = http(f"{pub}/", timeout=10, raw=True)
    page = page if isinstance(page, bytes) else b""
    _step("App page loads", s == 200 and b"BureauCat" in page, f"HTTP {s}", _ms(t))
    demo = (demo_cases() or [{"message": DEMO_QUESTION, "fields": {}}])[0]
    t = time.time()
    s, r = http(f"{app}/api/ask", {"message": demo["message"], "move_in_date": demo.get("move_in_date")}, timeout=90)
    r = r if isinstance(r, dict) else {}
    sourced = len([i for i in r.get("checklist", []) if i.get("sources")])
    ok = s == 200 and sourced >= 3
    _step("Ask the demo question", ok, f"HTTP {s} · {sourced} sourced steps · form {r.get('form_id', '-')}", _ms(t))
    if not ok:
        return False
    case, form_id = r.get("case_id"), r.get("form_id")
    if not form_id or form_id == "not-supported":
        _step("Form", False, "the demo answer has no form")
        return False
    t = time.time()
    s, schema = http(f"{app}/api/forms/{form_id}", timeout=15)
    nfields = len(schema.get("fields", [])) if isinstance(schema, dict) else 0
    _step("Load the form schema", s == 200, f"HTTP {s} · {nfields} fields", _ms(t))
    fields = dict(demo.get("fields") or {})
    t = time.time()
    s, prev = http(f"{app}/api/cases/{case}/form", {"fields": fields}, timeout=30)
    if s == 422 and isinstance(prev, dict):          # sensitive fields belong on the secure page: drop and retry
        bad = set(re.findall(r"'([a-z_]+)'", str(prev.get("detail"))))
        fields = {k: v for k, v in fields.items() if k not in bad}
        s, prev = http(f"{app}/api/cases/{case}/form", {"fields": fields}, timeout=30)
    missing = len(prev.get("missing", [])) if isinstance(prev, dict) else "?"
    _step("Fill the form", s == 200, f"HTTP {s} · missing: {missing}", _ms(t))
    t = time.time()
    s, pdf = http(f"{app}/api/cases/{case}/pdf", timeout=30, raw=True)
    okp = s == 200 and isinstance(pdf, bytes) and pdf[:4] == b"%PDF"
    _step("Official PDF renders", okp, f"HTTP {s} · {len(pdf) // 1024 if isinstance(pdf, bytes) else 0} KB", _ms(t))
    t = time.time()
    s, c = http(f"{pub}/api/config", timeout=10)
    _step("Public /api/config", s == 200 and isinstance(c, dict) and "flags" in c, f"HTTP {s}", _ms(t))
    with _job_mu:
        return all(x["ok"] for x in JOB["steps"])


def job_warm() -> bool:
    ok = True
    for d in demo_cases():
        t = time.time()
        s, r = http(f"{CFG['app']}/api/ask", {"message": d["message"], "move_in_date": d.get("move_in_date")},
                    timeout=90)
        r = r if isinstance(r, dict) else {}
        n = len(r.get("checklist", []))
        good = s == 200 and n > 0
        ok &= good
        _step(d["message"][:70], good, f"HTTP {s} · {n} steps · {r.get('mode', {}).get('gemini', '')}", _ms(t))
    return ok


# ---------- redis ----------
def redis_cid() -> str:
    _, out = sh("docker", "ps", "-q", "--filter", "label=com.docker.compose.project=deploy",
                "--filter", "label=com.docker.compose.service=redis")
    return out.strip().splitlines()[0] if out.strip() else ""


def redis(*args: str, timeout: int = 10) -> tuple[int, str]:
    cid = redis_cid()
    if not cid:
        return 1, "redis container not running"
    return sh("docker", "exec", cid, "redis-cli", *args, timeout=timeout)


def answer_keys() -> list[str]:
    rc, out = redis("--scan", "--pattern", "kv:answer:*", "--count", "1000", timeout=20)
    return [k for k in out.split() if k.startswith("kv:answer:")] if rc == 0 else []


def clear_cache(login: str) -> dict:
    keys = answer_keys()
    deleted = 0
    for i in range(0, len(keys), 200):
        rc, out = redis("DEL", *keys[i:i + 200])
        deleted += int(out.strip()) if rc == 0 and out.strip().isdigit() else 0
    redis("INCR", "n:answer_gen")         # workers drop their in-memory copies (app/agent.py _sync_generation)
    audit(login, "clear answer cache", f"{deleted} cached answers deleted")
    return {"ok": True, "deleted": deleted}


# ---------- overview ----------
_overview_cache: dict = {"t": 0.0, "data": None}
_fetch_state = {"t": 0.0}


def refresh_origin() -> None:
    """git fetch in the deploy checkout at most every 60 s, and only while no deploy holds the lock."""
    if time.time() - _fetch_state["t"] < 60:
        return
    _fetch_state["t"] = time.time()
    f = try_lock()
    if f is None:
        return
    try:
        sh("git", "fetch", "-q", "origin", cwd=CFG["deploy_dir"], timeout=60)
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


def git_state() -> dict:
    d = CFG["deploy_dir"]
    refresh_origin()
    try:
        deployed = Path(CFG["state_file"]).read_text().strip()
    except OSError:
        deployed = ""
    _, head = sh("git", "rev-parse", "HEAD", cwd=d)
    _, main = sh("git", "rev-parse", "origin/main", cwd=d)
    main, head = main.strip(), head.strip()
    behind, pending = None, []
    sha = re.compile(r"[0-9a-f]{40}")
    if sha.fullmatch(deployed) and sha.fullmatch(main):
        rc, n = sh("git", "rev-list", "--count", f"{deployed}..{main}", cwd=d)
        behind = int(n.strip()) if rc == 0 and n.strip().isdigit() else None
        if behind:
            _, p = sh("git", "log", "--format=%h %s", f"{deployed}..{main}", "-n", "8", cwd=d)
            pending = p.strip().splitlines()[:8]
    _, subj = sh("git", "log", "-1", "--format=%s", head, cwd=d)
    st = Path(CFG["state_file"])
    return {"deployed": deployed[:40], "checkout": head[:40], "checkout_subject": subj.strip()[:120],
            "main": main[:40], "behind": behind, "pending": pending,
            "deployed_at": int(st.stat().st_mtime) if st.exists() else None}


def containers() -> list[dict]:
    _, out = sh("docker", "ps", "-a", "--filter", "label=com.docker.compose.project=deploy", "--format", "{{json .}}")
    rows = []
    for line in out.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        rows.append({"name": d.get("Names"), "image": d.get("Image"), "status": d.get("Status"),
                     "state": d.get("State")})
    return rows


def _img(res: tuple[int, str]) -> tuple[str | None, str | None]:
    rc, out = res
    parts = out.split()
    return (parts[0][7:19], parts[1][:19]) if rc == 0 and len(parts) >= 2 else (None, None)


def overview() -> dict:
    if _overview_cache["data"] and time.time() - _overview_cache["t"] < 5:
        return _overview_cache["data"]
    app = CFG["app"]
    with ThreadPoolExecutor(8) as ex:
        f_health = ex.submit(http, f"{app}/api/health", None, 6)
        f_pub = ex.submit(http, f"{CFG['public']}/api/ready", None, 6)
        f_sum = ex.submit(http, f"{app}/api/metrics/summary", None, 6)
        f_fun = ex.submit(http, f"{app}/api/metrics/funnel", None, 8)
        f_git = ex.submit(git_state)
        f_ct = ex.submit(containers)
        f_redis = ex.submit(redis, "PING")
        f_img = ex.submit(sh, "docker", "image", "inspect", "-f", "{{.Id}} {{.Created}}", IMAGE)
        f_prev = ex.submit(sh, "docker", "image", "inspect", "-f", "{{.Id}} {{.Created}}", PREV_IMAGE)
    hs, h = f_health.result()
    ss, s = f_sum.result()
    fs, fn = f_fun.result()
    rr = f_redis.result()
    img, img_created = _img(f_img.result())
    prev, prev_created = _img(f_prev.result())
    data = {
        "time": now_iso(),
        "health": h if hs == 200 else {"error": f"HTTP {hs}: {str(h)[:120]}"},
        "public_ready": f_pub.result()[0],
        "metrics": s if ss == 200 else {"error": f"HTTP {ss}"},
        "funnel": fn if fs == 200 else {"error": f"HTTP {fs}"},
        "git": f_git.result(),
        "containers": f_ct.result(),
        "redis": rr[0] == 0 and "PONG" in rr[1],
        "image": img, "image_created": img_created, "previous_image": prev, "previous_created": prev_created,
        "rolled_back": read_json(CFG["admin_state"], {}).get("rolled_back"),
        "deploy_running": lock_busy(),
        "job": {k: v for k, v in job_state().items() if k != "log"},
    }
    _overview_cache.update(t=time.time(), data=data)
    return data


# ---------- keys ----------
def keys_status() -> dict:
    vals = env_values()
    _, h = http(f"{CFG['app']}/api/health", timeout=6)
    integ = h.get("integrations", {}) if isinstance(h, dict) else {}
    cfg = h.get("config", {}) if isinstance(h, dict) else {}
    names = list(EXPECTED_KEYS) + sorted(k for k in vals if k not in EXPECTED_KEYS)
    rows = []
    for n in names:
        target = EXPECTED_KEYS.get(n, "")
        if target.startswith("config:"):
            mode = str(cfg.get(target[7:], ""))
        elif target == "admin":
            mode = "login on" if len(vals.get(n, "")) >= 16 else "login off"
        else:
            mode = integ.get(target, "") if target else ""
        rows.append({"name": n, "set": bool(vals.get(n)), "in_file": n in vals, "expected": n in EXPECTED_KEYS,
                     "integration": target.replace("config:", ""), "mode": mode})
    p = Path(CFG["app_env"])
    return {"keys": rows, "file": str(p), "updated": int(p.stat().st_mtime) if p.exists() else None}


def write_key(login: str, name, value, remove: bool) -> dict:
    name = (name or "").strip().upper() if isinstance(name, str) else ""
    if not KEY_NAME.match(name):
        raise ValueError("key name: CAPITALS, digits and _ only, e.g. TAVILY_API_KEY")
    if name == "ADMIN_TOKEN" and remove:
        raise ValueError("ADMIN_TOKEN cannot be removed here (you would lock yourself out); replace it instead")
    if not remove:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("value is empty")
        value = value.strip()
        if len(value) > 4096 or any(ord(c) < 32 for c in value):
            raise ValueError("value must be one line (max 4096 characters)")
        if name == "ADMIN_TOKEN" and len(value) < 16:
            raise ValueError("ADMIN_TOKEN: at least 16 characters")
    path = CFG["app_env"]
    with _mu:
        lines = Path(path).read_text().splitlines() if os.path.exists(path) else []
        existed = any(line.split("=", 1)[0].strip() == name for line in lines if "=" in line)
        if remove and not existed:
            raise ValueError(f"{name} is not in the key file")
        if os.path.exists(path):
            bak = f"{path}.bak-{datetime.now():%Y%m%d-%H%M%S}"
            shutil.copy2(path, bak)
            os.chmod(bak, 0o600)
            folder, base = os.path.dirname(path) or ".", os.path.basename(path)
            for old in sorted(f for f in os.listdir(folder) if f.startswith(base + ".bak-"))[:-5]:
                os.remove(os.path.join(folder, old))          # keep the 5 newest backups
        lines = [line for line in lines if not ("=" in line and line.split("=", 1)[0].strip() == name)]
        if not remove:
            lines.append(f"{name}={value}")
        atomic_write(path, "\n".join(lines) + "\n", 0o600)
    audit(login, "key removed" if remove else ("key replaced" if existed else "key added"), f"{name} (value not shown)")
    if name == "ADMIN_TOKEN":       # the dashboard's own login: no app restart; other sessions end
        with _mu:
            SESSIONS.clear()
        return {"ok": True, "note": "Admin token changed: log in again with the new token."}
    code, res = start_job(login, f"restart app (key {name})", job_restart, True)
    return {"ok": True, "restart": res if code == 200 else None,
            "note": "" if code == 200 else f"Saved. Restart not started: {res.get('error')} The new key applies "
                                              "on the next restart or deploy."}


# ---------- logs ----------
LOG_ERR = re.compile(r'"level"\s*:\s*"error"|Traceback|" 5\d\d |\bERROR\b|Exception')


def app_logs(n: int = 200, which: str = "blue") -> dict:
    port = "8001" if which == "green" else "8000"
    _, cid = sh("docker", "ps", "-q", "--filter", f"publish={port}")
    ids = cid.strip().splitlines()
    if not ids:
        return {"lines": [], "container": None, "port": port}
    _, out = sh("docker", "logs", "--tail", str(n), "--timestamps", ids[0], timeout=20)
    lines = []
    for raw in out.splitlines()[-n:]:
        line = redact(raw)[:1200]
        stamped = bool(re.match(r"\d{4}-\d\d-\d\dT", line))
        lines.append({"t": line[:19] if stamped else "", "text": line[31:] if stamped else line,
                      "err": bool(LOG_ERR.search(line)) and '"level": "info"' not in line})
    return {"lines": lines, "container": ids[0][:12], "port": port}


# ---------- content ----------
def content() -> dict:
    forms = []
    base = Path(CFG["deploy_dir"], "app", "forms", "library")
    for meta in sorted(base.glob("*/*/meta.json")) if base.is_dir() else []:
        m = read_json(str(meta), None)
        if isinstance(m, dict):
            forms.append({k: m.get(k) for k in ("form_id", "city", "service", "title_en", "title_de", "stand",
                                                  "retrieved", "source_verified", "source_url", "kind")})
    demo = [d["message"] for d in demo_cases()]
    return {"forms": forms, "cached_answers": len(answer_keys()), "demo_questions": demo}


# ---------- http ----------
def config_payload() -> dict:
    p = Path(CFG["settings"])
    return {"settings": effective_settings(), "models": KNOWN_MODELS, "languages": LANGUAGES, "flags": FLAGS,
            "limits": {k: {"default": d[0], "min": d[1], "max": d[2], "label": d[3]} for k, d in LIMITS.items()},
            "file": str(p), "updated": int(p.stat().st_mtime) if p.exists() else None}


def handle_get(rel: str, params: dict) -> tuple[int, dict]:
    if rel == "/api/overview":
        return 200, overview()
    if rel == "/api/config":
        return 200, config_payload()
    if rel == "/api/keys":
        return 200, keys_status()
    if rel == "/api/job":
        since = params.get("since", "0")
        return 200, job_state(int(since) if since.isdigit() else 0)
    if rel == "/api/logs":
        n = params.get("n", "200")
        return 200, app_logs(max(10, min(1000, int(n))) if n.isdigit() else 200,
                             "green" if params.get("c") == "green" else "blue")
    if rel == "/api/content":
        return 200, content()
    if rel == "/api/case-types":
        return 200, case_types_payload()
    if rel == "/api/audit":
        return 200, {"entries": audit_tail(100)}
    return 404, {"error": "not found"}


ACTIONS = {"deploy": ("deploy origin/main", job_deploy, True), "rollback": ("roll back", job_rollback, True),
           "restart": ("restart app", job_restart, True), "smoke": ("e2e smoke check", job_smoke, False),
           "warm": ("warm demo cache", job_warm, False)}


def handle_post(login: str, rel: str, data: dict) -> tuple[int, dict]:
    try:
        if rel == "/api/config":
            return 200, save_settings(login, data.get("settings"))
        if rel == "/api/case-types":
            if data.get("dry_run") is True:
                return 200, {"ok": True, "case_types": check_case_types(data.get("case_types"))}
            return 200, save_case_types(login, data.get("case_types"))
        if rel == "/api/case-types/test":
            return 200, test_case_type(data.get("case_types"), data.get("message"))
        if rel == "/api/key":
            return 200, write_key(login, data.get("name"), data.get("value"), data.get("remove") is True)
        if rel == "/api/action":
            act = data.get("action")
            if act in ("deploy", "rollback", "restart", "clear_cache") and data.get("confirm") is not True:
                return 400, {"error": "confirm first"}
            if act == "clear_cache":
                return 200, clear_cache(login)
            if act in ACTIONS:
                kind, fn, lock = ACTIONS[act]
                return start_job(login, kind, fn, lock)
            return 400, {"error": "unknown action"}
    except ValueError as e:
        return 400, {"error": str(e)}
    return 404, {"error": "not found"}


STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/admin.js": ("admin.js", "application/javascript"),
          "/casetypes.js": ("casetypes.js", "application/javascript")}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'self'",
    "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
COOKIE = "bbh_admin"


class Handler(BaseHTTPRequestHandler):
    server_version = "bbh-admin"
    sys_version = ""

    def reply(self, code: int, body, ctype: str = "application/json", headers: dict | None = None) -> None:
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in {**SECURITY_HEADERS, **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def client_ip(self) -> str:
        fwd = self.headers.get("X-Forwarded-For", "")
        return fwd.split(",")[-1].strip() if fwd else self.client_address[0]

    def cookie(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return ""

    def who(self) -> str | None:
        """Login name if authenticated (session cookie or Bearer ADMIN_TOKEN), else None."""
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return "api" if token_ok(auth[7:].strip()) else None
        return session_user(self.cookie())

    def route(self) -> tuple[str, dict] | None:
        path, _, q = self.path.partition("?")
        if path != BASE and not path.startswith(BASE + "/"):
            return None
        params = {}
        for p in q.split("&"):
            k, _, v = p.partition("=")
            if k:
                params[k] = urllib.parse.unquote(v)
        return (path[len(BASE):] or "/"), params

    def do_GET(self):  # noqa: N802 - http.server API
        r = self.route()
        if r is None:
            return self.reply(404, {"error": "not found"})
        rel, params = r
        if rel in STATIC:
            name, ctype = STATIC[rel]
            return self.reply(200, (HERE / name).read_bytes(), ctype)
        if rel == "/api/me":
            user = self.who()
            return self.reply(200, {"user": user}) if user else self.reply(401, {"error": "login required"})
        if not rel.startswith("/api/"):
            return self.reply(404, {"error": "not found"})
        if not self.who():
            return self.reply(401, {"error": "login required"})
        try:
            self.reply(*handle_get(rel, params))
        except Exception as e:
            traceback.print_exc()
            self.reply(500, {"error": redact(str(e))[:300]})

    def do_POST(self):  # noqa: N802 - http.server API
        r = self.route()
        if r is None:
            return self.reply(404, {"error": "not found"})
        rel, _ = r
        # JSON only: browsers cannot send it cross-site without a CORS preflight (which we never allow) -> no CSRF.
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self.reply(415, {"error": "JSON body required"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.reply(400, {"error": "bad request"})
        if n > 512 * 1024:
            return self.reply(413, {"error": "request too large"})
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.reply(400, {"error": "bad json"})
        if not isinstance(data, dict):
            return self.reply(400, {"error": "bad json"})
        if rel == "/api/login":
            return self.login(data)
        if rel == "/api/logout":
            with _mu:
                SESSIONS.pop(self.cookie(), None)
            return self.reply(200, {"ok": True}, headers={"Set-Cookie": self.cookie_header("", 0)})
        user = self.who()
        if not user:
            return self.reply(401, {"error": "login required"})
        try:
            self.reply(*handle_post(user, rel, data))
        except Exception as e:
            traceback.print_exc()
            self.reply(500, {"error": redact(str(e))[:300]})

    def cookie_header(self, value: str, max_age: int) -> str:
        secure = "; Secure" if CFG["secure_cookie"] else ""
        return f"{COOKIE}={value}; Path={BASE}; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}"

    def login(self, data: dict):
        ip = self.client_ip()
        if login_blocked(ip):
            return self.reply(429, {"error": "too many failed logins, wait 10 minutes"})
        token = data.get("token")
        name = data.get("name") or "admin"
        if not isinstance(token, str) or not isinstance(name, str) or not token_ok(token.strip()):
            login_failed(ip)
            time.sleep(0.5)
            log(f"failed admin login from {redact(ip)}")
            return self.reply(401, {"error": "wrong admin token"})
        name = name.strip()[:40]
        if not LOGIN_NAME.match(name):
            return self.reply(400, {"error": "name: letters, digits, space, . _ @ - only"})
        sid = new_session(name)
        audit(name, "login", "admin session started")
        cookie = self.cookie_header(sid, SESSION_TTL_S)
        return self.reply(200, {"ok": True, "user": name}, headers={"Set-Cookie": cookie})

    def log_message(self, *a):
        pass


def watch_self(interval: float = 30) -> None:
    """Restart (exec) when the deploy checkout brings a new server.py/admin.js/index.html and no action runs,
    so a deploy of main also updates the dashboard. Sessions end (log in again)."""
    files = [Path(__file__).resolve(), HERE.parent / "app" / "case_types.py"]
    start = {f: f.stat().st_mtime for f in files}
    while True:
        time.sleep(interval)
        try:
            if any(f.stat().st_mtime != start[f] for f in files) and not job_running():
                log("server.py changed: restarting")
                os.execv(sys.executable, [sys.executable, *sys.argv])
        except OSError:
            pass


def main() -> None:
    port = int(os.environ.get("ADMIN_PORT", "8092"))
    if len(admin_token()) < 16:
        log("WARNING: ADMIN_TOKEN missing or shorter than 16 characters: login is disabled")
    threading.Thread(target=watch_self, daemon=True).start()
    log(f"admin dashboard on 127.0.0.1:{port}{BASE}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
