"""Tiny shared key-value store with TTL and counters, backed by SQLite on the container's /tmp (tmpfs),
so all uvicorn workers of one container share it: answer cache and per-IP rate limits.

Fail-open: any SQLite error is logged and behaves like an empty store / zero counter, so the store can
never take the app down. Data is lost on container restart (the same as the in-memory caches before)."""

import json
import logging
import os
import random
import sqlite3
import threading
import time
from typing import Any

log = logging.getLogger(__name__)
_local = threading.local()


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


def get(key: str) -> Any | None:
    try:
        row = _conn().execute("SELECT v, exp FROM kv WHERE k = ?", (key,)).fetchone()
    except sqlite3.Error as e:
        log.warning("store get failed: %s", e)
        return None
    if not row or row[1] < time.time():
        return None
    return json.loads(row[0])


def put(key: str, value: Any, ttl_s: float) -> None:
    now = time.time()
    try:
        conn = _conn()
        conn.execute("INSERT OR REPLACE INTO kv (k, v, exp) VALUES (?, ?, ?)",
                     (key, json.dumps(value, ensure_ascii=False), now + ttl_s))
        _purge_sometimes(conn, now)
    except sqlite3.Error as e:
        log.warning("store put failed: %s", e)


def count(key: str) -> int:
    try:
        row = _conn().execute("SELECT n, exp FROM counters WHERE k = ?", (key,)).fetchone()
    except sqlite3.Error as e:
        log.warning("store count failed: %s", e)
        return 0
    return int(row[0]) if row and row[1] >= time.time() else 0


def incr(key: str, ttl_s: float) -> int:
    """Increment a counter that expires ttl_s after its first increment. Returns the new value."""
    now = time.time()
    try:
        conn = _conn()
        row = conn.execute(
            "INSERT INTO counters (k, n, exp) VALUES (?, 1, ?) ON CONFLICT(k) DO UPDATE SET "
            "n = CASE WHEN exp < ? THEN 1 ELSE n + 1 END, exp = CASE WHEN exp < ? THEN excluded.exp ELSE exp END "
            "RETURNING n", (key, now + ttl_s, now, now)).fetchone()
        _purge_sometimes(conn, now)
        return int(row[0])
    except sqlite3.Error as e:
        log.warning("store incr failed: %s", e)
        return 0


def clear(prefix: str = "") -> None:
    try:
        conn = _conn()
        conn.execute("DELETE FROM kv WHERE k LIKE ?", (prefix + "%",))
        conn.execute("DELETE FROM counters WHERE k LIKE ?", (prefix + "%",))
    except sqlite3.Error as e:
        log.warning("store clear failed: %s", e)
