from datetime import date

from app.agent import apply_deadlines, dedupe_sources
from app.models import ChecklistItem, Situation, Source


def test_dedupe_sources_normalises_and_deduplicates():
    items = [
        ChecklistItem(
            id="register",
            title="Register",
            detail="x",
            due_label="within 14 days",
            sources=[
                Source(
                    title="Berlin Anmeldung",
                    url="https://service.berlin.de/dienstleistung/120686",
                    as_of="2026-11-28"
                ),
                Source(
                    title="Berlin Anmeldung 2",
                    url="https://service.berlin.de/dienstleistung/120686/de_plain",
                    as_of="2026-11-28"
                ),
                Source(
                    title="Berlin Anmeldung 3",
                    url="https://service.berlin.de/dienstleistung/120686/standort/122274",
                    as_of="2026-11-28"
                ),
                Source(
                    title="Other source",
                    url="https://gesetze-im-internet.de/bmg/__17.html",
                    as_of="2026-11-28"
                )
            ]
        )
    ]

    deduped = dedupe_sources(items)
    
    assert len(deduped) == 1
    assert len(deduped[0].sources) == 2
    assert deduped[0].sources[0].url == "https://service.berlin.de/dienstleistung/120686"
    assert deduped[0].sources[0].title == "Berlin Anmeldung"
    assert deduped[0].sources[1].url == "https://gesetze-im-internet.de/bmg/__17.html"


def test_apply_deadlines_keeps_logical_order():
    sources = [Source(title="Test", url="http://test.com", as_of="2026-11-28")]
    items = [
        ChecklistItem(id="landlord", title="Landlord", detail="x", due_label="within 14 days", sources=sources),
        ChecklistItem(id="appointment", title="Appointment", detail="x", due_label="now", sources=sources),
        ChecklistItem(id="register", title="Register", detail="x", due_label="placeholder", sources=sources),
        ChecklistItem(id="bring", title="Bring", detail="x", due_label="before appointment", sources=sources),
    ]
    situation = Situation(move_in_date="2026-11-20")
    
    sorted_items = apply_deadlines(items, situation, date(2026, 11, 28))
    
    # Steps stay in the order the user must do them (prerequisites first); only the deadline is filled in.
    ids = [item.id for item in sorted_items]
    assert ids == ["landlord", "appointment", "register", "bring"]
    assert next(i for i in sorted_items if i.id == "register").due == "2026-12-04"
