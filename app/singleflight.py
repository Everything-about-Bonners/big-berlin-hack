"""Request coalescing ("single-flight"): when many people ask the same thing at the same moment, ONE request
does the Gemini/Tavily work and the others wait for its result in the shared cache.

    hit, lease = lead_or_wait("answer:<key>", lambda: cache_get(...), wait_s=30)
    if hit: return hit            # someone else computed it (or it was cached)
    try: ... compute, cache_put(...) ...
    finally: lease.release()

Two levels: a threading.Event per key inside the process (no store round trips for the common case of
duplicates on the same worker) and a store lock (Redis: across workers and containers). If the leader fails
or its result is not cacheable, waiters stop waiting when the lock goes away and compute themselves, so
coalescing can delay an answer by at most wait_s but never lose it."""

import threading
import time
from collections.abc import Callable
from typing import Any

from app import metrics, store

POLL_S = 0.15
LOCK_TTL_S = 60.0
_inflight: dict[str, threading.Event] = {}
_mu = threading.Lock()


class Lease:
    def __init__(self, key: str, event: threading.Event | None, token: str | None):
        self.key, self.event, self.token = key, event, token
        self._done = False

    def release(self) -> None:
        if self._done:
            return
        self._done = True
        if self.token:
            store.release(f"sf:{self.key}", self.token)
        if self.event is not None:
            with _mu:
                if _inflight.get(self.key) is self.event:
                    del _inflight[self.key]
            self.event.set()


def lead_or_wait(key: str, ready: Callable[[], Any], wait_s: float = 30.0, kind: str = "answer",
                 on_wait: Callable[[], None] | None = None) -> tuple[Any, Lease | None]:
    """Returns (result, None) when ready() produced a result (directly or after waiting for another request),
    else (None, lease): the caller computes and must call lease.release() afterwards.
    A request waits for at most ONE leader: if that leader ends without a cacheable result, all its waiters
    compute in parallel (no chain of leaders one after another)."""
    hit = ready()
    if hit is not None:
        return hit, None
    with _mu:
        ev = _inflight.get(key)
        mine = ev is None
        if mine:
            ev = _inflight[key] = threading.Event()
    if not mine:                                   # same process: wait for the local leader
        _waiting(kind, on_wait)
        ev.wait(wait_s)
        hit = ready()
        return (hit, None) if hit is not None else (None, Lease(key, None, None))
    token = store.acquire(f"sf:{key}", LOCK_TTL_S)
    if token:                                      # leader for every worker and container
        return None, Lease(key, ev, token)
    # Another worker/container leads: poll the shared cache until its lock goes away. Our local followers
    # wait on ev meanwhile and re-check the cache when we are done.
    _waiting(kind, on_wait)
    deadline = time.monotonic() + wait_s
    try:
        while time.monotonic() < deadline and store.locked(f"sf:{key}"):
            time.sleep(POLL_S)
            hit = ready()
            if hit is not None:
                return hit, None
        hit = ready()
        return (hit, None) if hit is not None else (None, Lease(key, None, None))
    finally:
        with _mu:
            if _inflight.get(key) is ev:
                del _inflight[key]
        ev.set()


def _waiting(kind: str, on_wait: Callable[[], None] | None) -> None:
    metrics.inc("bbh_coalesced_total", kind=kind)
    if on_wait:
        on_wait()
