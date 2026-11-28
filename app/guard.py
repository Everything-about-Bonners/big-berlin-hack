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
tools on the VM) are not limited."""

import hmac
import ipaddress
import json
import os
import re
import time

from app import live_config, metrics, store

GUARDED_PATHS = ("/api/ask", "/api/ask/stream")
MAX_BODY = int(os.environ.get("ASK_MAX_BODY_BYTES", str(16 * 1024)))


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


def check_rate(ip: str, now: float | None = None) -> int | None:
    """Count one request for ip. Returns None if allowed, else the seconds to wait (Retry-After)."""
    now = now or time.time()
    per_min, per_day = _limits()
    minute, day = int(now // 60), int(now // 86400)
    kmin, kday = f"rl:{ip}:m:{minute}", f"rl:{ip}:d:{day}"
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

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] not in GUARDED_PATHS:
            return await self.app(scope, receive, send)

        length = next((v for k, v in scope.get("headers") or [] if k == b"content-length"), None)
        if length is not None and length.isdigit() and int(length) > MAX_BODY:
            return await _send_json(send, 413, {"detail": "Your message is too long. Please keep it shorter "
                                                          "(a few sentences are enough)."})

        ip = loadtest_client(scope) or client_ip(scope)
        if ip and os.environ.get("RATE_LIMIT_ENABLED", "1") != "0":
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
                if received > MAX_BODY:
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
