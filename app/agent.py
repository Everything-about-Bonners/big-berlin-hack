"""The Amtshelfer agent: message -> situation -> official sources -> sourced checklist.
Deadlines are computed here in code (never by the LLM) from the move-in date."""

from datetime import date, timedelta

from app.integrations import clickhouse, gemini, tavily
from app.models import AskRequest, AskResponse, ChecklistItem, Situation

REGISTRATION_DAYS = 14  # BMG § 17 (1)
FORM_ID = "berlin-anmeldung"


def apply_deadlines(items: list[ChecklistItem], situation: Situation, today: date) -> list[ChecklistItem]:
    try:
        moved = date.fromisoformat(situation.move_in_date) if situation.move_in_date else today
    except ValueError:
        moved = today
    deadline = moved + timedelta(days=REGISTRATION_DAYS)
    for item in items:
        if item.id == "register":
            item.due = deadline.isoformat()
            item.due_label = f"by {deadline.day} {deadline:%b}"
    return items


def integration_modes() -> dict[str, str]:
    return {"gemini": gemini.mode(), "tavily": tavily.mode(), "clickhouse": clickhouse.mode()}


def ask(req: AskRequest, today: date | None = None) -> AskResponse:
    today = today or date.today()
    situation = gemini.understand(req.message)
    if req.move_in_date:
        situation.move_in_date = req.move_in_date
    city = situation.to_city or "Berlin"
    pages = tavily.search_official(f"Anmeldung einer Wohnung {city} Unterlagen Frist")
    summary, items = gemini.write_checklist(situation, pages)
    items = [i for i in items if i.sources]  # no source, no claim
    items = apply_deadlines(items, situation, today)
    case_id = clickhouse.create_case({"situation": situation.model_dump(),
                                      "checklist": [i.model_dump() for i in items], "form_id": FORM_ID})
    return AskResponse(case_id=case_id, situation=situation, answer=summary, checklist=items,
                       form_id=FORM_ID, mode=integration_modes())
