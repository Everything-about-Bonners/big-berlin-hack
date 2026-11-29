"""Metrics: counters and latency histograms, aggregated across all workers and containers through Redis.

Each process counts in memory and a daemon thread adds its deltas to the Redis hash `metrics:v1` every
FLUSH_S seconds (one pipelined HINCRBYFLOAT round trip). /api/metrics renders the hash as Prometheus text;
without Redis it shows this process's own numbers (labelled scope="process"). Counting never raises."""

import json
import logging
import math
import os
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 8.0, 13.0, 20.0, 30.0, 60.0)
FLUSH_S = 5.0
HASH = "metrics:v1"
HELP = {
    "bbh_http_requests_total": "HTTP requests by route, method and status class",
    "bbh_http_request_duration_seconds": "Time to response start per route (streams: time to first byte)",
    "bbh_ask_seconds": "Ask stream: time to first content (first item or result) and to the full answer",
    "bbh_integration_duration_seconds": "Partner API call latency per provider and operation",
    "bbh_integration_errors_total": "Partner API failures per provider (HTTP >= 400, timeouts, network)",
    "bbh_integration_calls_total": "Partner API calls per provider (live calls, not cached)",
    "bbh_cache_total": "Cache lookups per cache and result (hit/miss)",
    "bbh_coalesced_total": "Requests that waited for an identical in-flight request instead of calling a provider",
    "bbh_rate_limited_total": "Requests rejected with 429 per scope (ip, global)",
    "bbh_provider_queued_total": "Provider calls that had to wait for a free slot (backpressure)",
    "bbh_provider_degraded_total": "Provider calls skipped by reason (circuit open, daily quota): fallback used",
    "bbh_gemini_tokens_total": "Gemini tokens per model and kind (prompt, output)",
    "bbh_blocked_messages_total": "Questions refused before any provider call, by reason",
}

_mu = threading.Lock()
_pending: dict[str, float] = {}   # field -> delta since last flush
_total: dict[str, float] = {}     # field -> this process, all time
_flusher: threading.Thread | None = None


def _field(name: str, labels: dict[str, str], extra: str = "") -> str:
    lab = ",".join(f'{k}="{str(v)[:60]}"' for k, v in sorted(labels.items()))
    return f"{name}{extra}|{lab}"


def _add(field: str, v: float) -> None:
    with _mu:
        _pending[field] = _pending.get(field, 0.0) + v
        _total[field] = _total.get(field, 0.0) + v
    _ensure_flusher()


def inc(name: str, by: float = 1.0, **labels: str) -> None:
    try:
        _add(_field(name, labels), by)
    except Exception:
        pass


def observe(name: str, seconds: float, **labels: str) -> None:
    try:
        for b in BUCKETS:
            if seconds <= b:
                _add(_field(name, labels, f"_bucket|le={b}"), 1)
                break
        else:
            _add(_field(name, labels, "_bucket|le=+Inf"), 1)
        _add(_field(name, labels, "_sum"), seconds)
        _add(_field(name, labels, "_count"), 1)
    except Exception:
        pass


def flush() -> bool:
    from app import store
    r = store._redis()
    if r is None:
        return False
    with _mu:
        batch = dict(_pending)
        _pending.clear()
    if not batch:
        return True
    try:
        pipe = r.pipeline(transaction=False)
        for k, v in batch.items():
            pipe.hincrbyfloat(HASH, k, v)
        pipe.execute()
        return True
    except Exception as e:
        with _mu:
            for k, v in batch.items():
                _pending[k] = _pending.get(k, 0.0) + v
        store._redis_failed(e)
        return False


def _ensure_flusher() -> None:
    global _flusher
    if _flusher is not None and _flusher.is_alive():
        return
    with _mu:
        if _flusher is not None and _flusher.is_alive():
            return

        def loop():
            while True:
                time.sleep(FLUSH_S)
                flush()

        _flusher = threading.Thread(target=loop, daemon=True, name="metrics-flush")
        _flusher.start()


def snapshot() -> tuple[dict[str, float], str]:
    """All counters: the shared Redis totals (+ our unflushed deltas), else this process only."""
    from app import store
    r = store._redis()
    if r is not None:
        try:
            data = {k: float(v) for k, v in (r.hgetall(HASH) or {}).items()}
            with _mu:
                for k, v in _pending.items():
                    data[k] = data.get(k, 0.0) + v
            return data, "cluster"
        except Exception as e:
            store._redis_failed(e)
    with _mu:
        return dict(_total), "process"


def reset() -> None:
    """Tests."""
    global _open_streams
    with _mu:
        _pending.clear()
        _total.clear()
        _open_streams = 0
    try:
        if Path(STREAMS_DIR).exists():
            for f in Path(STREAMS_DIR).iterdir():
                try:
                    f.unlink()
                except OSError:
                    pass
    except OSError:
        pass


# ---------------------------------------------------------------- open streams (per container, for deploy drain)

STREAMS_DIR = os.environ.get("STREAMS_DIR", "/tmp/bureaucat-streams")
_open_streams = 0


def stream_opened() -> None:
    _stream_delta(1)


def stream_closed() -> None:
    _stream_delta(-1)


def _stream_delta(d: int) -> None:
    global _open_streams
    with _mu:
        _open_streams = max(0, _open_streams + d)
        n = _open_streams
    try:
        Path(STREAMS_DIR).mkdir(parents=True, exist_ok=True)
        (Path(STREAMS_DIR) / str(os.getpid())).write_text(str(n))
    except OSError:
        pass


def open_streams() -> int:
    """Open /api/ask/stream responses in this container (all workers): files written by each worker."""
    total = 0
    try:
        for f in Path(STREAMS_DIR).iterdir():
            try:
                pid = int(f.name)
                os.kill(pid, 0)          # skip files of dead workers
                total += int(f.read_text() or 0)
            except (ValueError, OSError):
                continue
    except OSError:
        return _open_streams
    return total


# ---------------------------------------------------------------- rendering

def _parse(field: str) -> tuple[str, str, str]:
    """'name_bucket|le=0.5|a="b"' -> (name_bucket, 'a="b",le="0.5"', base name)."""
    head, _, rest = field.partition("|")
    extra = ""
    if rest.startswith("le="):
        le, _, rest = rest.partition("|")
        extra = f'le="{le[3:]}"'
    labels = ",".join(x for x in (rest, extra) if x)
    base = head.removesuffix("_bucket").removesuffix("_sum").removesuffix("_count")
    return head, labels, base


def prometheus_text() -> str:
    data, scope = snapshot()
    by_base: dict[str, list[tuple[str, str, float]]] = {}
    for field, v in data.items():
        name, labels, base = _parse(field)
        by_base.setdefault(base, []).append((name, labels, v))
    lines = [f"# scope: {scope} (cluster = all workers and containers via Redis)"]
    for base in sorted(by_base):
        rows = by_base[base]
        is_hist = any(n.endswith("_bucket") for n, _, _ in rows)
        lines.append(f"# HELP {base} {HELP.get(base, base)}")
        lines.append(f"# TYPE {base} {'histogram' if is_hist else 'counter'}")
        if is_hist:
            rows = _cumulative(rows)
        for name, labels, v in sorted(rows, key=_sort_key):
            lines.append(f"{name}{{{labels}}} {_fmt(v)}" if labels else f"{name} {_fmt(v)}")
    lines.append("# HELP bbh_open_streams Open /api/ask/stream responses in the container that answered")
    lines.append("# TYPE bbh_open_streams gauge")
    lines.append(f"bbh_open_streams {open_streams()}")
    return "\n".join(lines) + "\n"


def _sort_key(row):
    name, labels, _ = row
    le = 0.0
    if 'le="' in labels:
        s = labels.split('le="')[1].split('"')[0]
        le = math.inf if s == "+Inf" else float(s)
    return (name, labels.split(',le="')[0], le)


def _cumulative(rows):
    """Buckets are stored per bucket; Prometheus wants cumulative counts with every le present."""
    groups: dict[str, dict[str, float]] = {}
    out = []
    for name, labels, v in rows:
        if name.endswith("_bucket"):
            base_labels = ",".join(p for p in labels.split(",") if not p.startswith("le="))
            le = labels.split('le="')[1].split('"')[0]
            groups.setdefault((name, base_labels), {})[le] = v
        else:
            out.append((name, labels, v))
    for (name, base_labels), per in groups.items():
        acc = 0.0
        for b in [*map(str, BUCKETS), "+Inf"]:
            acc += per.get(b, 0.0)
            lab = f'{base_labels},le="{b}"' if base_labels else f'le="{b}"'
            out.append((name, lab, acc))
    return out


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.6g}"


def _labels(labels: str) -> dict[str, str]:
    out = {}
    for part in labels.split(","):
        if "=" in part:
            k, _, v = part.partition("=")
            out[k] = v.strip('"')
    return out


def quantile(data: dict[str, float], name: str, q: float, **match: str) -> float | None:
    """Estimate a quantile from the stored buckets of histogram `name` for series matching `match`."""
    per: dict[str, float] = {}
    for field, v in data.items():
        n, labels, _ = _parse(field)
        if n != f"{name}_bucket":
            continue
        lab = _labels(labels)
        if any(lab.get(k) != str(val) for k, val in match.items()):
            continue
        per[lab["le"]] = per.get(lab["le"], 0.0) + v
    total = sum(per.values())
    if not total:
        return None
    acc, prev = 0.0, 0.0
    for b in [*BUCKETS, math.inf]:
        c = per.get("+Inf" if b == math.inf else str(b), 0.0)
        if acc + c >= q * total:
            if b == math.inf:
                return BUCKETS[-1]
            frac = (q * total - acc) / c if c else 0
            return round(prev + (b - prev) * frac, 3)
        acc += c
        prev = b
    return None


def total(data: dict[str, float], name: str, **match: str) -> float:
    s = 0.0
    for field, v in data.items():
        n, labels, _ = _parse(field)
        if n == name and all(_labels(labels).get(k) == str(val) for k, val in match.items()):
            s += v
    return s


def summary() -> dict:
    """Key numbers for the brain dashboard (GET /api/metrics/summary)."""
    from app import providers, store
    data, scope = snapshot()

    def hit_rate(cache: str) -> float | None:
        h, m = total(data, "bbh_cache_total", cache=cache, result="hit"), total(data, "bbh_cache_total",
                                                                                 cache=cache, result="miss")
        return round(h / (h + m), 3) if h + m else None

    reqs = total(data, "bbh_http_requests_total")
    errs = total(data, "bbh_http_requests_total", status="5xx")
    return {
        "scope": scope,
        "store": store.backend(),
        "requests": int(reqs),
        "error_rate_5xx": round(errs / reqs, 4) if reqs else 0.0,
        "ask": {
            "streams": int(total(data, "bbh_ask_seconds_count", phase="answer")),
            "first_content_p50_s": quantile(data, "bbh_ask_seconds", 0.5, phase="first_content"),
            "first_content_p95_s": quantile(data, "bbh_ask_seconds", 0.95, phase="first_content"),
            "answer_p50_s": quantile(data, "bbh_ask_seconds", 0.5, phase="answer"),
            "answer_p95_s": quantile(data, "bbh_ask_seconds", 0.95, phase="answer"),
            "open_streams_here": open_streams(),
        },
        "cache_hit_rate": {c: hit_rate(c) for c in ("answer", "situation", "tavily", "map_fields", "pdf")},
        "coalesced": int(total(data, "bbh_coalesced_total")),
        "rate_limited": {s: int(total(data, "bbh_rate_limited_total", scope=s)) for s in ("ip", "global")},
        "providers": {p: {"calls": int(total(data, "bbh_integration_calls_total", provider=p)),
                          "errors": int(total(data, "bbh_integration_errors_total", provider=p)),
                          "p95_s": quantile(data, "bbh_integration_duration_seconds", 0.95, provider=p),
                          "queued": int(total(data, "bbh_provider_queued_total", provider=p)),
                          "degraded": int(total(data, "bbh_provider_degraded_total", provider=p))}
                      for p in ("gemini", "tavily", "clickhouse")},
        "gemini_tokens": int(total(data, "bbh_gemini_tokens_total")),
        "quota_today": providers.quota_status(),
        "circuits": providers.circuit_status(),
        "blocked_messages": int(total(data, "bbh_blocked_messages_total")),
    }


def dumps_summary() -> str:
    return json.dumps(summary())
