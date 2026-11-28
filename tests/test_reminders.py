import asyncio
from datetime import datetime, timedelta, timezone

import anyio

from app.integrations import clickhouse
from app.reminders import reminder_worker_loop


def _case_with_reminder(send_at: str, phone: str | None = "+49000000000") -> str:
    case_id = clickhouse.create_case({})
    if phone:
        # The phone is bound via the verify flow (api.py), not by create_case.
        clickhouse.update_case(case_id, phone=phone)
    with clickhouse._lock:
        clickhouse._cases[case_id]["reminders"].append(
            {"send_at": send_at, "text": "Please register soon", "status": "scheduled"}
        )
    return case_id


def _status(case_id: str) -> str:
    with clickhouse._lock:
        return clickhouse._cases[case_id]["reminders"][0]["status"]


def test_reminder_worker_loop_sends_due_reminder():
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    case_id = _case_with_reminder(past)

    async def run_test():
        task = asyncio.create_task(reminder_worker_loop())
        for _ in range(40):
            if _status(case_id) != "scheduled":
                break
            await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    anyio.run(run_test, backend="asyncio")
    assert _status(case_id) == "sent"


def test_due_reminders_compare_offsets_as_datetimes():
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    # 09:30+01:00 == 08:30Z -> due; string comparison would say "not due".
    due_id = _case_with_reminder("2026-12-01T09:30:00+01:00")
    # 10:30+01:00 == 09:30Z -> not yet due.
    later_id = _case_with_reminder("2026-12-01T10:30:00+01:00")
    ids = {d["case_id"] for d in clickhouse.get_due_reminders(now.isoformat())}
    assert due_id in ids
    assert later_id not in ids


def test_due_reminders_skip_cases_without_phone():
    no_phone = _case_with_reminder("2020-01-01T00:00:00+00:00", phone=None)
    ids = {d["case_id"] for d in clickhouse.get_due_reminders(datetime.now(timezone.utc).isoformat())}
    assert no_phone not in ids
