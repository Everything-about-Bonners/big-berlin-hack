"""Case store + reminder queue. Live: ClickHouse (HTTP interface, tables `cases`, `reminders`).
Stub: in-memory dict (lost on restart). Owner: lane:core.
Sensitive fields are stored only here, never in logs and never sent to Gemini."""

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from app.config import TIMEOUT_S, key_mode, require

IMPLEMENTED = True
_lock = threading.Lock()
_cases: dict[str, dict[str, Any]] = {}

_ch_client = None


def mode() -> str:
    return key_mode(IMPLEMENTED, "CLICKHOUSE_HOST", "CLICKHOUSE_USER", "CLICKHOUSE_PASSWORD")


def _live() -> bool:
    host = require("CLICKHOUSE_HOST", "ClickHouse", IMPLEMENTED)
    return IMPLEMENTED and bool(host)


def _get_ch_client():
    global _ch_client
    if _ch_client is not None:
        return _ch_client
    
    import httpx
    
    host = require("CLICKHOUSE_HOST", "ClickHouse", IMPLEMENTED)
    user = os.environ.get("CLICKHOUSE_USER", "default")
    password = os.environ.get("CLICKHOUSE_PASSWORD", "")
    
    _ch_client = httpx.Client(
        base_url=host,
        headers={"X-ClickHouse-User": user, "X-ClickHouse-Key": password},
        timeout=TIMEOUT_S
    )
    
    _ch_client.post("/", content="""
        CREATE TABLE IF NOT EXISTS cases (
            case_id String,
            verify_request String,
            data String,
            updated_at DateTime('UTC')
        ) ENGINE = ReplacingMergeTree(updated_at)
        ORDER BY case_id
    """).raise_for_status()

    _ch_client.post("/", content="""
        CREATE TABLE IF NOT EXISTS reminders (
            case_id String,
            send_at DateTime('UTC'),
            text String,
            status String,
            updated_at DateTime('UTC')
        ) ENGINE = ReplacingMergeTree(updated_at)
        ORDER BY (case_id, send_at)
    """).raise_for_status()
    
    return _ch_client


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ch_dt(iso_str: str) -> str:
    return iso_str.replace("T", " ")[:19]


def create_case(data: dict[str, Any]) -> str:
    case_id = uuid.uuid4().hex[:12]
    doc = {**data, "case_id": case_id, "form": {}, "secure": {}, "reminders": [],
           "phone": None, "updated_at": _now()}
    
    if _live():
        client = _get_ch_client()
        row = {
            "case_id": case_id,
            "verify_request": doc.get("verify_request", ""),
            "data": json.dumps(doc),
            "updated_at": _ch_dt(doc["updated_at"])
        }
        client.post(
            "/",
            params={"query": "INSERT INTO cases FORMAT JSONEachRow"},
            content=json.dumps(row)
        ).raise_for_status()
        return case_id

    with _lock:
        _cases[case_id] = doc
    return case_id


def get_case(case_id: str) -> dict[str, Any] | None:
    if _live():
        client = _get_ch_client()
        query = "SELECT data FROM cases FINAL WHERE case_id = {cid:String}"
        r = client.post("/", params={"query": query, "param_cid": case_id, "default_format": "JSONEachRow"})
        r.raise_for_status()
        text = r.text.strip()
        if not text:
            return None
        row = json.loads(text.splitlines()[0])
        return json.loads(row["data"])

    with _lock:
        case = _cases.get(case_id)
        return None if case is None else {**case}


def update_case(case_id: str, **changes: Any) -> dict[str, Any]:
    if _live():
        case = get_case(case_id)
        if case is None:
            raise KeyError(case_id)
        
        case.update(changes, updated_at=_now())
        client = _get_ch_client()
        
        row = {
            "case_id": case_id,
            "verify_request": case.get("verify_request", ""),
            "data": json.dumps(case),
            "updated_at": _ch_dt(case["updated_at"])
        }
        client.post(
            "/",
            params={"query": "INSERT INTO cases FORMAT JSONEachRow"},
            content=json.dumps(row)
        ).raise_for_status()
        
        if "reminders" in changes:
            reminders_data = []
            for r in changes["reminders"]:
                reminders_data.append(json.dumps({
                    "case_id": case_id,
                    "send_at": _ch_dt(r["send_at"]),
                    "text": r["text"],
                    "status": r["status"],
                    "updated_at": _ch_dt(case["updated_at"])
                }))
            if reminders_data:
                client.post(
                    "/",
                    params={"query": "INSERT INTO reminders FORMAT JSONEachRow"},
                    content="\n".join(reminders_data)
                ).raise_for_status()
                
        return case

    with _lock:
        if case_id not in _cases:
            raise KeyError(case_id)
        _cases[case_id].update(changes, updated_at=_now())
        return {**_cases[case_id]}


def find_by_verify_request(request_id: str) -> str | None:
    if _live():
        client = _get_ch_client()
        query = "SELECT case_id FROM cases FINAL WHERE verify_request = {req_id:String} LIMIT 1"
        r = client.post("/", params={"query": query, "param_req_id": request_id, "default_format": "JSONEachRow"})
        r.raise_for_status()
        text = r.text.strip()
        if not text:
            return None
        return json.loads(text.splitlines()[0])["case_id"]

    with _lock:
        return next((cid for cid, c in _cases.items() if c.get("verify_request") == request_id), None)
