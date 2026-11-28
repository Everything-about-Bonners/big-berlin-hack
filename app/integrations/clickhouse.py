"""Case store + reminder queue. Live: ClickHouse (HTTP interface, tables `cases`, `reminders`).
Stub: in-memory dict (lost on restart). Owner: lane:core.
Sensitive fields are stored only here, never in logs and never sent to Gemini."""

import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from app.config import key_mode, require

IMPLEMENTED = False
_lock = threading.Lock()
_cases: dict[str, dict[str, Any]] = {}


def mode() -> str:
    return key_mode(IMPLEMENTED, "CLICKHOUSE_HOST", "CLICKHOUSE_USER", "CLICKHOUSE_PASSWORD")


def _live() -> bool:
    host = require("CLICKHOUSE_HOST", "ClickHouse", IMPLEMENTED)
    return IMPLEMENTED and bool(host)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_case(data: dict[str, Any]) -> str:
    if _live():
        raise NotImplementedError  # TODO(core): INSERT INTO cases (ReplacingMergeTree by updated_at)
    case_id = uuid.uuid4().hex[:12]
    with _lock:
        _cases[case_id] = {**data, "case_id": case_id, "form": {}, "secure": {}, "reminders": [],
                           "phone": None, "updated_at": _now()}
    return case_id


def get_case(case_id: str) -> dict[str, Any] | None:
    if _live():
        raise NotImplementedError
    with _lock:
        case = _cases.get(case_id)
        return None if case is None else {**case}


def update_case(case_id: str, **changes: Any) -> dict[str, Any]:
    if _live():
        raise NotImplementedError
    with _lock:
        if case_id not in _cases:
            raise KeyError(case_id)
        _cases[case_id].update(changes, updated_at=_now())
        return {**_cases[case_id]}


def find_by_verify_request(request_id: str) -> str | None:
    if _live():
        raise NotImplementedError
    with _lock:
        return next((cid for cid, c in _cases.items() if c.get("verify_request") == request_id), None)
