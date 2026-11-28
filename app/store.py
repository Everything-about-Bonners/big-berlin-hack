"""Tiny shared key-value store with TTL, counters and locks: answer cache, Tavily page cache, rate limits,
request coalescing and the reminder lock.

Backends:
- Redis (REDIS_URL, the `redis` compose service): shared by all workers AND containers (blue/green), survives
  deploys. Persistence off, 256 MB cap with LRU eviction (every key here has a TTL).
- SQLite on the container's /tmp (fallback): shared by the workers of one container only.

Fail-open: if Redis is unreachable we log a warning, use SQLite for REDIS_RETRY_S seconds and then try Redis
again. Any SQLite error behaves like an empty store / zero counter, so the store can never take the app down."""

import json
import logging
import os
import random
import secrets
import sqlite3
import threading
import time
from typing import Any

log = logging.getLogger(__name__)
_local = threading.local()

REDIS_RETRY_S = 15.0
_redis_lock = threading.Lock()
_redis_client = None          # redis.Redis (lazy), or a test double set via use_redis()
_redis_url_used: str | None = None
_redis_down_until = 0.0


# ---------------------------------------------------------------- Redis backend

def use_redis(client) -> None:
    """Tests: plug in a Redis double (or None to fall back to SQLite)."""
    global _redis_client, _redis_url_used, _redis_down_until
    _redis_client, _redis_url_used, _redis_down_until = client, "test" if client else None, 0.0


def _redis():
    """The Redis client, or None (no REDIS_URL, or Redis failed less than REDIS_RETRY_S ago)."""
    global _redis_client, _redis_url_used
    if _redis_url_used == "test":
        return _redis_client if time.monotonic() >= _redis_down_until else None
    url = os.environ.get("REDIS_URL", "").strip()
    if not url or time.monotonic() < _redis_down_until:
        return None
    if _redis_client is None or _redis_url_used != url:
        with _redis_lock:
            if _redis_client is None or _redis_url_used != url:
                try:
                    import redis
                    _redis_client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5,
                                                         health_check_interval=30, decode_responses=True)
                    _redis_url_used = url
                except Exception as e:  # noqa: BLE001 - missing package or bad URL: fall back
                    _redis_failed(e)
                    return None
    return _redis_client


def _redis_failed(e: Exception) -> None:
    global _redis_down_until
    if time.monotonic() >= _redis_down_until:
        log.warning("redis unavailable (%s), using the per-container SQLite store for %ds",
                    type(e).__name__, REDIS_RETRY_S)
    _redis_down_until = time.monotonic() + REDIS_RETRY_S


def backend() -> str:
    return "redis" if _redis() is not None else "sqlite"


def redis_ok() -> bool:
    r = _redis()
    if r is None:
        return False
    try:
        return bool(r.ping())
    except Exception as e:  # noqa: BLE001
        _redis_failed(e)
        return False


def _try_redis(fn):
    """Run fn(redis) or return the _MISS sentinel when Redis is not usable."""
    r = _redis()
    if r is None:
        return _MISS
    try:
        return fn(r)
    except Exception as e:  # noqa: BLE001 - any Redis error: fall back to SQLite
        _redis_failed(e)
        return _MISS


_MISS = object()


# ---------------------------------------------------------------- SQLite backend

def _path() -> str:
    return os.environ.get("BUREAUCAT_STORE", "/tmp/bureaucat-store.sqlite3")


def _conn() -> sqlite3.Connection:
    path = _path()
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "path", None) != path:
        conn = sqlite3.connect(path, timeout=2.0, isolation_level=None, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL, exp REAL NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS counters (k TEXT PRIMARY KEY, n INTEGER NOT NULL, exp REAL NOT NULL)")
        _local.conn, _local.path = conn, path
    return conn


def _purge_sometimes(conn: sqlite3.Connection, now: float) -> None:
    if random.random() < 0.02:
        conn.execute("DELETE FROM kv WHERE exp < ?", (now,))
        conn.execute("DELETE FROM counters WHERE exp < ?", (now,))


# ---------------------------------------------------------------- public API

def get(key: str) -> Any | None:
    raw = _try_redis(lambda r: r.get(f"kv:{key}"))
    if raw is not _MISS:
        return json.loads(raw) if raw is not None else None
    try:
        row = _conn().execute("SELECT v, exp FROM kv WHERE k = ?", (key,)).fetchone()
    except sqlite3.Error as e:
        log.warning("store get failed: %s", e)
        return None
    if not row or row[1] < time.time():
        return None
    return json.loads(row[0])


def put(key: str, value: Any, ttl_s: float) -> None:
    try:
        data = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError) as e:
        log.warning("store put skipped, value not JSON: %s", type(e).__name__)
        return
    if ttl_s <= 0:
        delete(key)
        return
    if _try_redis(lambda r: r.set(f"kv:{key}", data, px=int(ttl_s * 1000))) is not _MISS:
        return
    now = time.time()
    try:
        conn = _conn()
        conn.execute("INSERT OR REPLACE INTO kv (k, v, exp) VALUES (?, ?, ?)", (key, data, now + ttl_s))
        _purge_sometimes(conn, now)
    except sqlite3.Error as e:
        log.warning("store put failed: %s", e)


def delete(key: str) -> None:
    if _try_redis(lambda r: r.delete(f"kv:{key}")) is not _MISS:
        return
    try:
        _conn().execute("DELETE FROM kv WHERE k = ?", (key,))
    except sqlite3.Error as e:
        log.warning("store delete failed: %s", e)


def count(key: str) -> int:
    n = _try_redis(lambda r: r.get(f"n:{key}"))
    if n is not _MISS:
        return int(n or 0)
    try:
        row = _conn().execute("SELECT n, exp FROM counters WHERE k = ?", (key,)).fetchone()
    except sqlite3.Error as e:
        log.warning("store count failed: %s", e)
        return 0
    return int(row[0]) if row and row[1] >= time.time() else 0


def incr(key: str, ttl_s: float, by: int = 1) -> int:
    """Increment a counter that expires ttl_s after its first increment. Returns the new value."""
    def _r(r):
        pipe = r.pipeline()
        pipe.incrby(f"n:{key}", by)
        pipe.expire(f"n:{key}", int(ttl_s), nx=True)
        return int(pipe.execute()[0])

    n = _try_redis(_r)
    if n is not _MISS:
        return n
    now = time.time()
    try:
        conn = _conn()
        row = conn.execute(
            "INSERT INTO counters (k, n, exp) VALUES (?, ?, ?) ON CONFLICT(k) DO UPDATE SET "
            "n = CASE WHEN exp < ? THEN excluded.n ELSE n + excluded.n END, "
            "exp = CASE WHEN exp < ? THEN excluded.exp ELSE exp END "
            "RETURNING n", (key, by, now + ttl_s, now, now)).fetchone()
        _purge_sometimes(conn, now)
        return int(row[0])
    except sqlite3.Error as e:
        log.warning("store incr failed: %s", e)
        return 0


def acquire(key: str, ttl_s: float) -> str | None:
    """Try to take a lock that expires after ttl_s. Returns a token (pass it to release) or None if taken."""
    token = secrets.token_hex(8)
    ok = _try_redis(lambda r: r.set(f"lock:{key}", token, nx=True, px=int(ttl_s * 1000)))
    if ok is not _MISS:
        return token if ok else None
    now = time.time()
    try:
        conn = _conn()
        conn.execute("DELETE FROM kv WHERE k = ? AND exp < ?", (f"lock:{key}", now))
        cur = conn.execute("INSERT OR IGNORE INTO kv (k, v, exp) VALUES (?, ?, ?)",
                           (f"lock:{key}", token, now + ttl_s))
        return token if cur.rowcount == 1 else None
    except sqlite3.Error as e:
        log.warning("store acquire failed: %s", e)
        return token        # fail-open: better a duplicate call than no answer


def renew(key: str, token: str, ttl_s: float) -> bool:
    """Extend a lock we hold. False if it expired or someone else holds it now."""
    def _r(r):
        if r.get(f"lock:{key}") != token:
            return False
        return bool(r.pexpire(f"lock:{key}", int(ttl_s * 1000)))

    ok = _try_redis(_r)
    if ok is not _MISS:
        return ok
    try:
        cur = _conn().execute("UPDATE kv SET exp = ? WHERE k = ? AND v = ?",
                              (time.time() + ttl_s, f"lock:{key}", token))
        return cur.rowcount == 1
    except sqlite3.Error:
        return False


def release(key: str, token: str) -> None:
    def _r(r):
        if r.get(f"lock:{key}") == token:
            r.delete(f"lock:{key}")
        return True

    if _try_redis(_r) is not _MISS:
        return
    try:
        _conn().execute("DELETE FROM kv WHERE k = ? AND v = ?", (f"lock:{key}", token))
    except sqlite3.Error as e:
        log.warning("store release failed: %s", e)


def locked(key: str) -> bool:
    v = _try_redis(lambda r: r.exists(f"lock:{key}"))
    if v is not _MISS:
        return bool(v)
    try:
        row = _conn().execute("SELECT exp FROM kv WHERE k = ?", (f"lock:{key}",)).fetchone()
    except sqlite3.Error:
        return False
    return bool(row and row[0] >= time.time())


def clear(prefix: str = "") -> None:
    def _r(r):
        for pattern in (f"kv:{prefix}*", f"n:{prefix}*", f"lock:{prefix}*"):
            keys = list(r.scan_iter(match=pattern, count=500))
            if keys:
                r.delete(*keys)
        return True

    _try_redis(_r)
    try:
        conn = _conn()
        conn.execute("DELETE FROM kv WHERE k LIKE ?", (prefix + "%",))
        conn.execute("DELETE FROM counters WHERE k LIKE ?", (prefix + "%",))
    except sqlite3.Error as e:
        log.warning("store clear failed: %s", e)
