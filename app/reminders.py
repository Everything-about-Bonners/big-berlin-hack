"""Background reminder worker loop for sending SMS.
Owner: lane:core."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from app.integrations import clickhouse, vonage

logger = logging.getLogger(__name__)


async def reminder_worker_loop(still_leader: Callable[[], Awaitable[bool]] | None = None) -> None:
    """Background loop that reads due reminders and sends SMS.
    still_leader() is awaited before every pass; when it returns False (we lost the single-instance lock)
    the loop returns, so a reminder is never sent by two workers.

    The Vonage and ClickHouse calls are blocking, so they run in a worker
    thread; otherwise a slow HTTP call would freeze the FastAPI event loop.
    """
    warned_not_implemented = False
    while True:
        if still_leader is not None and not await still_leader():
            return
        try:
            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
            due_reminders = await asyncio.to_thread(clickhouse.get_due_reminders, now_iso)
            for due in due_reminders:
                case_id = due["case_id"]
                phone = due["phone"]
                text = due["text"]
                reminder_id = due["reminder_id"]

                try:
                    success = await asyncio.to_thread(vonage.send_sms, phone, text)
                    new_status = "sent" if success else "failed"
                except Exception as e:
                    logger.error(f"Error sending SMS for case {case_id}: {e}")
                    new_status = "failed"

                await asyncio.to_thread(
                    clickhouse.update_reminder_status, case_id, reminder_id, new_status
                )
        except NotImplementedError as e:
            # Live ClickHouse reminder queries are not built yet (#22): warn once, not every 60 s.
            if not warned_not_implemented:
                logger.warning(f"Reminder worker idle, live ClickHouse not implemented: {e}")
                warned_not_implemented = True
        except Exception as e:
            logger.error(f"Error in reminder_worker_loop: {e}")

        await asyncio.sleep(60)
