"""Backpressure, circuit breakers, daily quotas and metrics for partner APIs (Gemini, Tavily, ClickHouse).

Every pooled httpx client of an integration is wrapped in `InstrumentedClient`, so each call:
1. checks the provider's circuit breaker: after BREAKER_FAILURES failures (5xx/429/timeout/network) within
   BREAKER_WINDOW_S, calls are skipped for BREAKER_OPEN_S (60 s) and the integration's existing fallback path
   runs (Gemini: regex parser / deterministic checklist; Tavily: hand-checked official pages). Shared through
   the store, so all workers stop hammering a failing provider together;
2. checks the daily quota (Tavily free tier ~1000 credits/month, Gemini cost): over the cap the call is
   skipped the same way (graceful degradation to cache / fallback pages);
3. waits for a free slot (semaphore per provider and worker, sized below the provider's rate limit). If it has
   to queue, the waiting request is told via `on_queue` (the stream shows "high demand, about N s");
4. records latency, errors and (Gemini) token usage in app.metrics.

A skipped call raises `ProviderSkipped`, an httpx.TransportError, so every integration's existing
`except httpx.HTTPError` handling treats it like a network failure and falls back."""

import contextlib
import contextvars
import json
import logging
import os
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, timezone

import httpx

from app import metrics, store

log = logging.getLogger(__name__)

BREAKER_FAILURES = int(os.environ.get("BREAKER_FAILURES", "5"))
BREAKER_WINDOW_S = float(os.environ.get("BREAKER_WINDOW_S", "30"))
BREAKER_OPEN_S = float(os.environ.get("BREAKER_OPEN_S", "60"))

# Called with the estimated wait in seconds when a provider call has to queue (set per request by the agent).
on_queue: contextvars.ContextVar[Callable[[int], None] | None] = contextvars.ContextVar("on_queue", default=None)


class ProviderSkipped(httpx.TransportError):
    """The call was not made: circuit open or daily quota used up. Integrations fall back as on a network error."""


class Provider:
    def __init__(self, name: str, max_concurrent: int, daily_cap: int, breaker: bool = True,
                 avg_call_s: float = 2.0):
        self.name = name
        self.max_concurrent = max_concurrent
        self.daily_cap = daily_cap          # 0 = no cap
        self.breaker = breaker
        self.avg_call_s = avg_call_s
        self._sem = threading.BoundedSemaphore(max_concurrent)
        self._mu = threading.Lock()
        self._waiting = 0
        self._failures: deque[float] = deque()
        self._open_until = 0.0              # local copy of the shared circuit state
        self._checked_at = 0.0

    # ---- circuit breaker
    def circuit_open(self) -> bool:
        if not self.breaker:
            return False
        now = time.monotonic()
        if now < self._open_until:
            return True
        if now - self._checked_at > 1.0:     # look at the shared state at most once a second
            self._checked_at = now
            ttl = store.get(f"circuit:{self.name}")
            if ttl:
                self._open_until = now + max(0.0, float(ttl) - time.time())
                return now < self._open_until
        return False

    def _failure(self) -> None:
        if not self.breaker:
            return
        now = time.monotonic()
        with self._mu:
            self._failures.append(now)
            while self._failures and now - self._failures[0] > BREAKER_WINDOW_S:
                self._failures.popleft()
            trip = len(self._failures) >= BREAKER_FAILURES and now >= self._open_until
            if trip:
                self._failures.clear()
                self._open_until = now + BREAKER_OPEN_S
        if trip:
            store.put(f"circuit:{self.name}", time.time() + BREAKER_OPEN_S, BREAKER_OPEN_S)
            metrics.inc("bbh_circuit_opened_total", provider=self.name)
            _event("warning", f"{self.name}: circuit open for {int(BREAKER_OPEN_S)}s after "
                              f"{BREAKER_FAILURES} failures, using the fallback path", self.name)

    def _success(self) -> None:
        with self._mu:
            self._failures.clear()

    # ---- quota
    def _quota_ok(self) -> bool:
        if not self.daily_cap:
            return True
        used = store.incr(f"quota:{self.name}:{date.today().isoformat()}", 2 * 86400)
        return used <= self.daily_cap

    # ---- the call
    @contextlib.contextmanager
    def call(self, op: str):
        if self.circuit_open():
            metrics.inc("bbh_provider_degraded_total", provider=self.name, reason="circuit_open")
            raise ProviderSkipped(f"{self.name} circuit open (too many recent failures)")
        if not self._quota_ok():
            metrics.inc("bbh_provider_degraded_total", provider=self.name, reason="daily_quota")
            _event_once(f"quota:{self.name}", "warning", f"{self.name}: daily quota of {self.daily_cap} calls "
                                                         "reached, using cache / fallback pages", self.name)
            raise ProviderSkipped(f"{self.name} daily quota reached")
        if not self._sem.acquire(blocking=False):
            with self._mu:
                self._waiting += 1
                ahead = self._waiting
            metrics.inc("bbh_provider_queued_total", provider=self.name)
            cb = on_queue.get()
            if cb:
                with contextlib.suppress(Exception):
                    cb(max(1, round(ahead * self.avg_call_s / self.max_concurrent)))
            try:
                got = self._sem.acquire(timeout=float(os.environ.get("PROVIDER_QUEUE_MAX_S", "20")))
            finally:
                with self._mu:
                    self._waiting -= 1
            if not got:
                metrics.inc("bbh_provider_degraded_total", provider=self.name, reason="queue_timeout")
                raise ProviderSkipped(f"{self.name} busy (queue wait too long)")
        start = time.perf_counter()
        status = {"failed": False}
        try:
            yield status
        except httpx.HTTPError:
            status["failed"] = True
            raise
        finally:
            self._sem.release()
            metrics.observe("bbh_integration_duration_seconds", time.perf_counter() - start,
                            provider=self.name, op=op)
            metrics.inc("bbh_integration_calls_total", provider=self.name)
            if status["failed"]:
                metrics.inc("bbh_integration_errors_total", provider=self.name)
                if status.get("breaker", True):
                    self._failure()
            else:
                self._success()

    def stats(self) -> dict:
        return {"max_concurrent": self.max_concurrent, "waiting_here": self._waiting,
                "circuit_open": self.circuit_open(), "daily_cap": self.daily_cap}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


# Sizes are per uvicorn worker (WEB_CONCURRENCY=5): Gemini 5x8 = 40 concurrent calls of ~1-5 s; Tavily 5x3 = 15
# concurrent ~1 s searches stays below its ~100 RPM dev-tier limit only together with the page cache.
PROVIDERS: dict[str, Provider] = {
    "gemini": Provider("gemini", _env_int("GEMINI_MAX_CONCURRENT", 8), _env_int("GEMINI_DAILY_CAP", 5000),
                       avg_call_s=3.0),
    "tavily": Provider("tavily", _env_int("TAVILY_MAX_CONCURRENT", 3), _env_int("TAVILY_DAILY_CAP", 300),
                       avg_call_s=1.5),
    "clickhouse": Provider("clickhouse", _env_int("CLICKHOUSE_MAX_CONCURRENT", 16), 0, breaker=False,
                           avg_call_s=0.3),
}


def _op(url: str) -> str:
    u = str(url)
    for op in ("streamGenerateContent", "generateContent", "search"):
        if op in u:
            return op
    return "query"


def _model(url: str) -> str:
    u = str(url)
    return u.split("/models/")[1].split(":")[0] if "/models/" in u else ""


def record_tokens(model: str, usage: dict | None) -> None:
    """Gemini usageMetadata -> token counters + one info log line per call (no message content)."""
    if not usage:
        return
    prompt, output = int(usage.get("promptTokenCount") or 0), int(usage.get("candidatesTokenCount") or 0)
    metrics.inc("bbh_gemini_tokens_total", prompt, model=model, kind="prompt")
    metrics.inc("bbh_gemini_tokens_total", output, model=model, kind="output")
    print(json.dumps({"level": "info", "ts": datetime.now(timezone.utc).isoformat(), "event": "gemini_usage",
                      "model": model, "prompt_tokens": prompt, "output_tokens": output}), flush=True)


class InstrumentedClient:
    """Drop-in for the subset of httpx.Client the integrations use (post, stream)."""

    def __init__(self, provider: str, client: httpx.Client):
        self.provider = PROVIDERS[provider]
        self.client = client

    def post(self, url, **kw) -> httpx.Response:
        with self.provider.call(_op(url)) as st:
            resp = self.client.post(url, **kw)
            _judge(st, resp.status_code)
        if self.provider.name == "gemini" and resp.status_code == 200:
            with contextlib.suppress(Exception):
                record_tokens(_model(url), resp.json().get("usageMetadata"))
        return resp

    @contextlib.contextmanager
    def stream(self, method, url, **kw):
        with self.provider.call(_op(url)) as st:
            with self.client.stream(method, url, **kw) as resp:
                _judge(st, resp.status_code)
                yield resp

    def __getattr__(self, name):
        return getattr(self.client, name)


def _judge(st: dict, code: int) -> None:
    if code >= 500 or code == 429:
        st["failed"] = True
    elif code >= 400:
        st["failed"], st["breaker"] = True, False   # our request was wrong: an error, not a provider outage


def circuit_status() -> dict[str, bool]:
    return {n: p.circuit_open() for n, p in PROVIDERS.items() if p.breaker}


def quota_status() -> dict[str, dict]:
    today = date.today().isoformat()
    return {n: {"used": store.count(f"quota:{n}:{today}"), "cap": p.daily_cap}
            for n, p in PROVIDERS.items() if p.daily_cap}


def reset() -> None:
    """Tests: close circuits, forget failures."""
    for p in PROVIDERS.values():
        p._failures.clear()
        p._open_until = 0.0
        p._checked_at = 0.0
        store.delete(f"circuit:{p.name}")


_said: set[str] = set()


def _event(level: str, detail: str, integration: str) -> None:
    print(json.dumps({"level": level, "ts": datetime.now(timezone.utc).isoformat(), "detail": detail,
                      "integration": integration}), file=sys.stdout, flush=True)


def _event_once(key: str, level: str, detail: str, integration: str) -> None:
    k = f"{key}:{date.today().isoformat()}"
    if k not in _said:
        _said.add(k)
        _event(level, detail, integration)
