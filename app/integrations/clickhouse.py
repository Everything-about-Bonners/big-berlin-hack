"""Case store + reminder queue. Live: ClickHouse (HTTP interface, tables `cases`, `reminders`).
Stub: in-memory dict (lost on restart). Owner: lane:core.
Sensitive fields are stored only here, never in logs and never sent to Gemini.

Live layout: one row per case version in `cases` (ReplacingMergeTree by updated_at, read with
FINAL), the whole case as a JSON string in `data`. Reminders are also written to `reminders`
so the worker can query due ones. Any ClickHouse failure raises IntegrationError (HTTP 502):
we never silently mix live and in-memory storage, because a case would then vanish mid-demo."""

import json
import math
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import IntegrationError, env, key_mode, require
from app.providers import InstrumentedClient

IMPLEMENTED = True
_lock = threading.Lock()
_cases: dict[str, dict[str, Any]] = {}

_schema_ready = False
# One pooled client per process (thread-safe): keep-alive saves the TLS handshake on every query.
# Short timeouts: a slow ClickHouse must not hold request threads. Wrapped for latency/error metrics.
CH_TIMEOUT = httpx.Timeout(float(os.environ.get("CLICKHOUSE_TIMEOUT_S", "8")), connect=3.0)
_client = InstrumentedClient(
    "clickhouse",
    httpx.Client(
        timeout=CH_TIMEOUT, limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=60)
    ),
)
_schema_lock = threading.Lock()
# Read-your-writes on ClickHouse Cloud (several replicas behind one endpoint).
_READ_SETTINGS = {"select_sequential_consistency": "1"}

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS cases (
        case_id String,
        verify_request String,
        data String,
        updated_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree(updated_at) ORDER BY case_id""",
    """CREATE TABLE IF NOT EXISTS reminders (
        case_id String,
        send_at DateTime64(3, 'UTC'),
        text String,
        status String,
        updated_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree(updated_at) ORDER BY (case_id, send_at)""",
    """CREATE TABLE IF NOT EXISTS accounts (
        username String,
        password_hash String,
        phone String,
        updated_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree(updated_at) ORDER BY username""",
]


def mode() -> str:
    return key_mode(IMPLEMENTED, "CLICKHOUSE_HOST", "CLICKHOUSE_USER", "CLICKHOUSE_PASSWORD")


def _live() -> bool:
    host = require("CLICKHOUSE_HOST", "ClickHouse", IMPLEMENTED)
    return IMPLEMENTED and bool(host)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _ch_dt(iso_str: str) -> str:
    """ISO 8601 (any offset) -> 'YYYY-MM-DD HH:MM:SS.fff' in UTC, as DateTime64 expects."""
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _post(
    sql: str, body: str | None = None, params: dict[str, str] | None = None, client: httpx.Client | None = None
) -> str:
    """Run one statement over the HTTP interface. Errors never include row data (may be sensitive)."""
    host = env("CLICKHOUSE_HOST") or ""
    headers = {
        "X-ClickHouse-User": env("CLICKHOUSE_USER") or "default",
        "X-ClickHouse-Key": env("CLICKHOUSE_PASSWORD") or "",
    }
    query = {"query": sql, **(params or {})}
    try:
        r = (client or _client).post(host, params=query, headers=headers, content=body or "")
    except httpx.HTTPError as e:
        raise IntegrationError(f"ClickHouse unreachable: {type(e).__name__}") from e
    if r.status_code >= 400:
        code = r.headers.get("X-ClickHouse-Exception-Code", "?")
        raise IntegrationError(f"ClickHouse error HTTP {r.status_code} (code {code})")
    return r.text


def _ensure_schema(client: httpx.Client | None = None) -> None:
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if not _schema_ready:
            for ddl in SCHEMA:
                _post(ddl, client=client)
            _schema_ready = True  # only after both tables exist


def _select_rows(sql: str, params: dict[str, str], client: httpx.Client | None = None) -> list[dict]:
    _ensure_schema(client)
    text = _post(sql, params={**params, **_READ_SETTINGS, "default_format": "JSONEachRow"}, client=client)
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            # Handle non-standard unquoted lowercase nan / inf from ClickHouse
            normalized = re.sub(r':\s*nan\b', ': NaN', line, flags=re.IGNORECASE)
            normalized = re.sub(r':\s*inf\b', ': Infinity', normalized, flags=re.IGNORECASE)
            normalized = re.sub(r':\s*-inf\b', ': -Infinity', normalized, flags=re.IGNORECASE)
            rows.append(json.loads(normalized))
    return rows


# Async inserts: ClickHouse buffers small inserts server-side and writes them in batches (no "too many parts"
# under load). New cases don't wait for the flush (the case endpoints retry a missing case for a few seconds);
# updates do (wait_for_async_insert=1), because the next read-modify-write must see them.
ASYNC_NOWAIT = {"async_insert": "1", "wait_for_async_insert": "0"}
ASYNC_WAIT = {"async_insert": "1", "wait_for_async_insert": "1"}


def _write_case(case: dict[str, Any], client: httpx.Client | None = None, wait: bool = True) -> None:
    _ensure_schema(client)
    row = {
        "case_id": case["case_id"],
        "verify_request": case.get("verify_request") or "",
        "data": json.dumps(case, ensure_ascii=False),
        "updated_at": _ch_dt(case["updated_at"]),
    }
    _post(
        "INSERT INTO cases FORMAT JSONEachRow",
        body=json.dumps(row, ensure_ascii=False),
        params=ASYNC_WAIT if wait else ASYNC_NOWAIT,
        client=client,
    )


def _write_reminders(case_id: str, reminders: list[dict], updated_at: str, client: httpx.Client | None = None) -> None:
    rows = [
        json.dumps(
            {
                "case_id": case_id,
                "send_at": _ch_dt(r["send_at"]),
                "text": r["text"],
                "status": r.get("status", "scheduled"),
                "updated_at": _ch_dt(updated_at),
            },
            ensure_ascii=False,
        )
        for r in reminders
    ]
    if rows:
        _post("INSERT INTO reminders FORMAT JSONEachRow", body="\n".join(rows), params=ASYNC_WAIT, client=client)


_accounts: dict[str, dict[str, Any]] = {}

def get_account(username: str, client: httpx.Client | None = None) -> dict[str, Any] | None:
    if _live():
        sql = "SELECT username, password_hash, phone FROM accounts FINAL WHERE username = {un:String} LIMIT 1"
        rows = _select_rows(sql, {"param_un": username}, client)
        return rows[0] if rows else None
    with _lock:
        account = _accounts.get(username)
        return None if account is None else {**account}

def write_account(username: str, password_hash: str, phone: str, client: httpx.Client | None = None) -> None:
    now_iso = _now()
    if _live():
        _ensure_schema(client)
        row = {"username": username, "password_hash": password_hash, "phone": phone, "updated_at": _ch_dt(now_iso)}
        _post("INSERT INTO accounts FORMAT JSONEachRow", body=json.dumps(row, ensure_ascii=False),
              params=ASYNC_WAIT, client=client)
    else:
        with _lock:
            _accounts[username] = {
                "username": username,
                "password_hash": password_hash,
                "phone": phone,
                "updated_at": now_iso
            }

def create_case(data: dict[str, Any], client: httpx.Client | None = None, case_id: str | None = None) -> str:
    """case_id may be pre-generated by the caller (the agent writes the case after the answer is sent)."""
    case_id = case_id or uuid.uuid4().hex[:12]
    case = {
        "form": {},
        "secure": {},
        "reminders": [],
        "history": [],
        "phone": None,
        **data,
        "case_id": case_id,
        "updated_at": _now(),
    }
    case.setdefault("created_at", case["updated_at"])
    if _live():
        _write_case(case, client, wait=False)
        return case_id
    with _lock:
        _cases[case_id] = case
    return case_id


def get_case(case_id: str, client: httpx.Client | None = None) -> dict[str, Any] | None:
    if _live():
        rows = _select_rows(
            "SELECT data FROM cases FINAL WHERE case_id = {cid:String} LIMIT 1", {"param_cid": case_id}, client
        )
        return json.loads(rows[0]["data"]) if rows else None
    with _lock:
        case = _cases.get(case_id)
        return None if case is None else {**case}


def update_case(
    case_id: str, client: httpx.Client | None = None, expected_version: str | None = None, **changes: Any
) -> dict[str, Any]:
    append_history = changes.pop("append_history", None)
    if "reminders" in changes:
        for r in changes["reminders"]:
            if "id" not in r:
                r["id"] = uuid.uuid4().hex[:8]

    if _live():
        case = get_case(case_id, client)
        if case is None:
            raise KeyError(case_id)
        if expected_version is not None and case["updated_at"] != expected_version:
            raise ValueError("Conflict: case was updated concurrently")

        if append_history:
            case.setdefault("history", []).extend(append_history)
        case.update(changes, updated_at=_now())

        # Write case first, then reminders
        _write_case(case, client)
        if case.get("reminders"):
            _write_reminders(case_id, case["reminders"], case["updated_at"], client)
        return case
    with _lock:
        if case_id not in _cases:
            raise KeyError(case_id)
        if expected_version is not None and _cases[case_id]["updated_at"] != expected_version:
            raise ValueError("Conflict: case was updated concurrently")
        if append_history:
            _cases[case_id].setdefault("history", []).extend(append_history)
        _cases[case_id].update(changes, updated_at=_now())
        return {**_cases[case_id]}


def find_by_verify_request(request_id: str, client: httpx.Client | None = None) -> str | None:
    if _live():
        rows = _select_rows(
            "SELECT case_id FROM cases FINAL WHERE verify_request = {rid:String} LIMIT 1",
            {"param_rid": request_id},
            client,
        )
        return rows[0]["case_id"] if rows else None
    with _lock:
        return next((cid for cid, c in _cases.items() if c.get("verify_request") == request_id), None)


ACCOUNT_CASES_MAX = 100


def list_account_cases(username: str, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    """All (not deleted) cases attached to an account (case["account"] == username), newest first."""
    if _live():
        rows = _select_rows(
            "SELECT data FROM cases FINAL WHERE JSONExtractString(data, 'account') = {un:String} "
            "ORDER BY updated_at DESC LIMIT {lim:UInt32}",
            {"param_un": username, "param_lim": str(ACCOUNT_CASES_MAX)}, client)
        cases = [json.loads(r["data"]) for r in rows]
    else:
        with _lock:
            cases = [{**c} for c in _cases.values() if c.get("account") == username]
    cases = [c for c in cases if not c.get("deleted")]
    return sorted(cases, key=lambda c: c.get("created_at") or c.get("updated_at") or "", reverse=True)[
        :ACCOUNT_CASES_MAX]


def delete_case(case_id: str, client: httpx.Client | None = None) -> None:
    """Explicit delete by the owner: replace the case by a tombstone (no situation, form, secure fields, history,
    phone or reminders), so every read sees it as gone and the reminder worker skips it (no phone)."""
    tomb = {"case_id": case_id, "deleted": True, "phone": None, "reminders": [], "updated_at": _now()}
    if _live():
        _write_case(tomb, client)
        return
    with _lock:
        _cases[case_id] = tomb


def _parse_ts(value: str) -> datetime | None:
    """Parse an ISO timestamp; naive values are treated as UTC. None if unparseable."""
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def get_due_reminders(now_iso: str, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    """Scheduled reminders with send_at <= now, for cases that have a bound phone.
    Timestamps are compared as datetimes (send_at may carry any UTC offset, e.g. +01:00)."""
    now = _parse_ts(now_iso)
    if now is None:
        raise ValueError("now_iso must be an ISO 8601 timestamp")

    if _live():
        sql = (
            "SELECT DISTINCT case_id FROM reminders FINAL "
            "WHERE status = 'scheduled' AND send_at <= {now:DateTime64(3, 'UTC')}"
        )
        rows = _select_rows(sql, {"param_now": _ch_dt(now_iso)}, client=client)
        case_ids = [r["case_id"] for r in rows]
        cases_to_check = {}
        for cid in case_ids:
            c = get_case(cid, client=client)
            if c:
                cases_to_check[cid] = c
    else:
        with _lock:
            cases_to_check = {cid: {**c} for cid, c in _cases.items()}

    due = []
    for case in cases_to_check.values():
        phone = case.get("phone")
        if not phone:
            continue
        for r in case.get("reminders", []):
            send_at = _parse_ts(r.get("send_at", ""))
            if r.get("status") == "scheduled" and send_at is not None and send_at <= now:
                due.append({"case_id": case["case_id"], "phone": phone, "text": r["text"], "reminder_id": r.get("id")})
    return due


def update_reminder_status(case_id: str, reminder_id: str, status: str, client: httpx.Client | None = None) -> None:
    if _live():
        for _ in range(5):
            case = get_case(case_id, client=client)
            if not case:
                return
            rem = next((r for r in case.get("reminders", []) if r.get("id") == reminder_id), None)
            if not rem:
                return
            if rem.get("status") == status:
                return

            rem["status"] = status
            try:
                update_case(case_id, client=client, expected_version=case["updated_at"], reminders=case["reminders"])
                return
            except ValueError:
                pass  # Retry on conflict
        raise IntegrationError(f"Failed to update reminder {reminder_id} after retries")

    with _lock:
        case = _cases.get(case_id)
        if case:
            rem = next((r for r in case.get("reminders", []) if r.get("id") == reminder_id), None)
            if rem:
                rem["status"] = status
                case["updated_at"] = _now()


def get_funnel_metrics(client: httpx.Client | None = None) -> dict[str, int]:
    if _live():
        sql = """
        SELECT
            count() as total_cases,
            countIf(JSONExtractRaw(data, 'form') != '{}') as forms_started,
            countIf(JSONExtractRaw(data, 'phone_verified') = 'true') as verified_users
        FROM cases FINAL
        """
        rows = _select_rows(sql, {}, client)
        if not rows:
            return {"total_cases": 0, "forms_started": 0, "verified_users": 0}
        row = rows[0]
        return {
            "total_cases": int(row["total_cases"]),
            "forms_started": int(row["forms_started"]),
            "verified_users": int(row["verified_users"]),
        }
    with _lock:
        total = len(_cases)
        forms = sum(1 for c in _cases.values() if c.get("form"))
        verified = sum(1 for c in _cases.values() if c.get("phone_verified"))
        return {"total_cases": total, "forms_started": forms, "verified_users": verified}


def get_insights(client: httpx.Client | None = None) -> dict[str, Any]:
    if _live():
        sql_service = "SELECT JSONExtractString(data, 'situation', 'service') as service, count() as count FROM cases FINAL GROUP BY service"  # noqa: E501
        sql_city = "SELECT JSONExtractString(data, 'situation', 'to_city') as city, count() as count FROM cases FINAL WHERE city != '' GROUP BY city"  # noqa: E501
        sql_time = "SELECT median(JSONExtractInt(data, 'answer_time_ms')) as med FROM cases FINAL WHERE JSONHas(data, 'answer_time_ms')"  # noqa: E501
        sql_docs = "SELECT arrayJoin(JSONExtractArrayRaw(data, 'missing_documents')) as doc, count() as count FROM cases FINAL WHERE JSONHas(data, 'missing_documents') GROUP BY doc ORDER BY count DESC LIMIT 10"  # noqa: E501

        services_rows = _select_rows(sql_service, {}, client)
        cities_rows = _select_rows(sql_city, {}, client)
        time_rows = _select_rows(sql_time, {}, client)
        docs_rows = _select_rows(sql_docs, {}, client)

        services = {}
        for r in services_rows:
            svc = r.get("service")
            if svc:
                try:
                    services[str(svc)] = int(r.get("count", 0))
                except (ValueError, TypeError):
                    pass

        cities = {}
        for r in cities_rows:
            c = r.get("city")
            if c:
                try:
                    cities[str(c)] = int(r.get("count", 0))
                except (ValueError, TypeError):
                    pass

        median_time = 0
        if time_rows and time_rows[0].get("med") is not None:
            raw_med = time_rows[0]["med"]
            try:
                val = float(raw_med)
                if not math.isnan(val) and not math.isinf(val):
                    median_time = int(val)
            except (ValueError, TypeError, OverflowError):
                median_time = 0

        docs = {}
        for r in docs_rows:
            doc_str = r.get("doc")
            if not doc_str:
                continue
            try:
                parsed = json.loads(doc_str)
                doc_name = str(parsed) if not isinstance(parsed, (dict, list)) else str(doc_str)
            except (json.JSONDecodeError, TypeError):
                doc_name = str(doc_str)
            try:
                docs[doc_name] = int(r.get("count", 0))
            except (ValueError, TypeError):
                pass

        return {
            "questions_per_service": services,
            "questions_per_city": cities,
            "median_answer_time_ms": median_time,
            "top_missing_documents": docs,
        }

    with _lock:
        services = {}
        cities = {}
        times = []
        docs = {}
        for c in _cases.values():
            svc = c.get("situation", {}).get("service")
            if svc:
                services[svc] = services.get(svc, 0) + 1
            city = c.get("situation", {}).get("to_city")
            if city:
                cities[city] = cities.get(city, 0) + 1
            if "answer_time_ms" in c:
                t_val = c["answer_time_ms"]
                try:
                    t_float = float(t_val)
                    if not math.isnan(t_float) and not math.isinf(t_float):
                        times.append(int(t_float))
                except (ValueError, TypeError, OverflowError):
                    pass
            if "missing_documents" in c:
                for d in c["missing_documents"]:
                    docs[d] = docs.get(d, 0) + 1

        times.sort()
        med = times[len(times) // 2] if times else 0
        top_docs = dict(sorted(docs.items(), key=lambda x: x[1], reverse=True)[:10])

        return {
            "questions_per_service": services,
            "questions_per_city": cities,
            "median_answer_time_ms": med,
            "top_missing_documents": top_docs,
        }
