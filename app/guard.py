"""Abuse guard for the expensive endpoints (POST /api/ask, /api/ask/stream): per-client-IP rate limit and a
request body cap. Pure ASGI middleware, so streaming responses are untouched.

Counters live in the shared store (app/store.py): Redis, so the limits hold across all workers and containers
(per container SQLite if Redis is down). Limits: RATE_LIMIT_PER_MIN (default 30) and RATE_LIMIT_PER_DAY
(default 300) per client IP (an audience behind one venue Wi-Fi shares an IP), plus GLOBAL_RATE_LIMIT_PER_MIN
(default 600) for all clients together: an automated flood gets a 429 before it can burn the Gemini/Tavily
quota. RATE_LIMIT_ENABLED=0 turns it off.
Load tests through Caddy: with LOADTEST_TOKEN set on the server, a request carrying the same X-Loadtest-Token
is limited per X-Loadtest-Client value instead of per IP (each simulated user counts as one visitor).
Client IP: Caddy is the only way in (the port is bound to 127.0.0.1) and it sets X-Forwarded-For to the real
remote address, so the last X-Forwarded-For entry is trusted when the direct peer is a private address.
Requests from inside (private address, with or without X-Forwarded-For: deploy smoke test, health checks,
tools on the VM) are not limited.

Other endpoints that cost money or protect an account get their own per-IP buckets (EXTRA_LIMITS: SMS codes,
code checks, follow-up answers, clarify, voice; env RATE_LIMIT_<BUCKET>_PER_MIN / _PER_DAY override), and every
POST under /api has a body cap (16 KB for questions, 10 MB for voice recordings, API_MAX_BODY_BYTES for the rest),
so no endpoint buffers an unbounded upload."""

import hmac
import ipaddress
import json
import os
import re
import time

from app import live_config, metrics, store

GUARDED_PATHS = ("/api/ask", "/api/ask/stream")
MAX_BODY = int(os.environ.get("ASK_MAX_BODY_BYTES", str(16 * 1024)))
API_MAX_BODY = int(os.environ.get("API_MAX_BODY_BYTES", str(128 * 1024)))
STT_MAX_BODY = 10 * 1024 * 1024 + 64 * 1024   # app/api.py voice_stt allows 10 MB of audio
LETTER_MAX_BODY = 8 * 1024 * 1024 + 64 * 1024  # app/letters.py: 6 MB file, base64 in JSON (x 4/3)

# (path pattern, bucket, default per minute, default per day) for POST requests, per client IP.
EXTRA_LIMITS = (
    (re.compile(r"^/api/verify/start$"), "sms", 5, 30),             # every call sends an SMS (cost, SMS pumping)
    (re.compile(r"^/api/verify/check$"), "code", 15, 150),          # code guessing
    (re.compile(r"^/api/account/login$"), "sms", 5, 30),            # password check + an SMS per call
    (re.compile(r"^/api/account/verify$"), "code", 15, 150),        # code guessing
    (re.compile(r"^/api/cases/lookup$"), "lookup", 30, 600),        # token checks (no listing without tokens)
    (re.compile(r"^/api/cases/[^/]+/followup$"), "followup", 20, 300),   # Gemini + Tavily per call
    (re.compile(r"^/api/clarify$"), "clarify", 30, 300),            # Gemini per call
    (re.compile(r"^/api/voice/(stt|tts)$"), "voice", 20, 300),      # Gradium per call
    (re.compile(r"^/api/letters$"), "letter", 6, 40),               # Gemini vision + Tavily (+ SMS) per call
    (re.compile(r"^/api/cases/[^/]+/form$"), "form", 30, 300),      # ClickHouse write, PDF CPU
    (re.compile(r"^/api/cases/[^/]+/secure-fields$"), "secure_fields", 30, 300),
    (re.compile(r"^/api/profile$"), "lookup", 30, 600),              # token checks, like /cases/lookup
    (re.compile(r"^/api/packet$"), "packet", 6, 60),                 # fills every form of every case (CPU)
)
# Same for GET requests: a new city in /api/actions costs Tavily credits (city site discovery + lookup).
EXTRA_GET_LIMITS = (
    (re.compile(r"^/api/actions$"), "actions", 20, 120),
    (re.compile(r"^/api/cases/[^/]+/pdf$"), "pdf", 30, 300),        # PDF generation CPU
)


def _extra_bucket(path: str, method: str = "POST") -> tuple[str, int, int] | None:
    for pattern, bucket, per_min, per_day in EXTRA_LIMITS if method == "POST" else EXTRA_GET_LIMITS:
        if pattern.match(path):
            env = f"RATE_LIMIT_{bucket.upper()}"
            return (bucket, int(os.environ.get(f"{env}_PER_MIN", per_min)),
                    int(os.environ.get(f"{env}_PER_DAY", per_day)))
    return None


def _max_body(path: str) -> int:
    if path in GUARDED_PATHS:
        return MAX_BODY
    if path == "/api/voice/stt":
        return STT_MAX_BODY
    if path == "/api/letters":
        return LETTER_MAX_BODY
    return API_MAX_BODY


def _limits() -> tuple[int, int]:
    """Per-IP limits: the admin's live settings first, then RATE_LIMIT_PER_MIN / RATE_LIMIT_PER_DAY."""
    return live_config.rate_per_min(), live_config.rate_per_day()


def _is_private(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def client_ip(scope) -> str | None:
    """The client's IP, or None when the request comes from inside (no limit)."""
    peer = (scope.get("client") or ("", 0))[0] or ""
    if not _is_private(peer):
        return peer or None
    for name, value in scope.get("headers") or []:
        if name == b"x-forwarded-for":
            last = value.decode("latin-1").split(",")[-1].strip()
            return None if not last or _is_private(last) else last   # private = from inside the VM
    return None


def loadtest_client(scope) -> str | None:
    """'lt:<client>' when the request carries the server's LOADTEST_TOKEN, else None."""
    token = os.environ.get("LOADTEST_TOKEN", "")
    if not token:
        return None
    headers = dict(scope.get("headers") or [])
    sent = headers.get(b"x-loadtest-token", b"").decode("latin-1")
    if not sent or not hmac.compare_digest(sent, token):
        return None
    client = re.sub(r"[^\w.:-]", "", headers.get(b"x-loadtest-client", b"").decode("latin-1"))[:40]
    return f"lt:{client or 'default'}"


def check_global(now: float | None = None) -> int | None:
    """Count one request against the global per-minute limit. None if allowed, else Retry-After seconds."""
    now = now or time.time()
    limit = int(os.environ.get("GLOBAL_RATE_LIMIT_PER_MIN", "600"))
    if limit <= 0:
        return None
    if store.incr(f"rl:global:m:{int(now // 60)}", 120) > limit:
        return int(60 - now % 60) + 1
    return None


def check_rate(ip: str, now: float | None = None, bucket: str | None = None,
               limits: tuple[int, int] | None = None) -> int | None:
    """Count one request for ip (in `bucket`, default: questions). None if allowed, else Retry-After seconds."""
    now = now or time.time()
    per_min, per_day = limits or _limits()
    minute, day = int(now // 60), int(now // 86400)
    prefix = f"rl:{ip}" if bucket is None else f"rl:{bucket}:{ip}"
    kmin, kday = f"{prefix}:m:{minute}", f"{prefix}:d:{day}"
    if store.count(kday) >= per_day:
        return int(86400 - now % 86400) + 1
    # incr first, then compare: with Redis this is atomic, so parallel requests cannot all slip through
    if store.incr(kmin, 120) > per_min:
        return int(60 - now % 60) + 1
    store.incr(kday, 2 * 86400)
    return None


async def _send_json(send, status: int, body: dict, headers: list | None = None) -> None:
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
                            *(headers or [])]})
    await send({"type": "http.response.body", "body": data})


class BodyTooLarge(Exception):
    pass


class AskGuard:
    def __init__(self, app):
        self.app = app

    @staticmethod
    async def _limited(ip: str, extra: tuple[str, int, int], send) -> bool:
        """Count one request in the extra bucket; True (and a 429 sent) when over the limit."""
        bucket, per_min, per_day = extra
        wait = check_rate(ip, bucket=bucket, limits=(per_min, per_day))
        if wait is None:
            return False
        metrics.inc("bbh_rate_limited_total", scope=bucket)
        await _send_json(send, 429, {"detail": f"Too many requests in a short time. Please wait "
                                               f"{'a minute' if wait <= 61 else 'until tomorrow'} and try again."},
                         headers=[(b"retry-after", str(wait).encode())])
        return True

    async def _get(self, scope, receive, send):
        extra = _extra_bucket(scope["path"], "GET")
        ip = (loadtest_client(scope) or client_ip(scope)) if extra else None
        if ip and os.environ.get("RATE_LIMIT_ENABLED", "1") != "0" and await self._limited(ip, extra, send):
            return
        return await self.app(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        if scope["method"] == "GET":
            return await self._get(scope, receive, send)
        if scope["method"] != "POST":
            return await self.app(scope, receive, send)
        path = scope["path"]
        max_body = _max_body(path)

        length = next((v for k, v in scope.get("headers") or [] if k == b"content-length"), None)
        if length is not None and length.isdigit() and int(length) > max_body:
            return await _send_json(send, 413, {"detail": "Your message is too long. Please keep it shorter "
                                                          "(a few sentences are enough)."})

        ip = loadtest_client(scope) or client_ip(scope)
        limited = ip and os.environ.get("RATE_LIMIT_ENABLED", "1") != "0"
        extra = _extra_bucket(path) if limited else None
        if extra and await self._limited(ip, extra, send):
            return
        if limited and path in GUARDED_PATHS:
            wait = check_global()
            if wait is not None:
                metrics.inc("bbh_rate_limited_total", scope="global")
                return await _send_json(
                    send, 429, {"detail": "BureauCat is very busy right now. Please try again in a minute."},
                    headers=[(b"retry-after", str(wait).encode())])
            wait = check_rate(ip)
            if wait is not None:
                metrics.inc("bbh_rate_limited_total", scope="ip")
                per_min, per_day = _limits()
                return await _send_json(
                    send, 429,
                    {"detail": f"You have asked a lot of questions in a short time. Please wait "
                               f"{'a minute' if wait <= 61 else 'until tomorrow'} and try again "
                               f"(limit: {per_min} per minute, {per_day} per day)."},
                    headers=[(b"retry-after", str(wait).encode())])

        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_body:
                    raise BodyTooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except BodyTooLarge:
            if not started:
                await _send_json(send, 413, {"detail": "Your message is too long. Please keep it shorter."})
