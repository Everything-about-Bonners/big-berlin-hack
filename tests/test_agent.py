from datetime import date

from app.agent import apply_deadlines
from app.models import ChecklistItem, Situation, Source


def test_apply_deadlines_sorts_dated_items_first():
    sources = [Source(title="Test", url="http://test.com", as_of="2026-11-28")]
    items = [
        ChecklistItem(id="landlord", title="Landlord", detail="x", due_label="within 14 days", sources=sources),
        ChecklistItem(id="appointment", title="Appointment", detail="x", due_label="now", sources=sources),
        ChecklistItem(id="register", title="Register", detail="x", due_label="placeholder", sources=sources),
        ChecklistItem(id="bring", title="Bring", detail="x", due_label="before appointment", sources=sources),
    ]
    situation = Situation(move_in_date="2026-11-20")
    
    sorted_items = apply_deadlines(items, situation, date(2026, 11, 28))
    
    assert sorted_items[0].id == "register"
    assert sorted_items[0].due == "2026-12-04"
    
    # Check that the rest are sorted alphabetically by id since they have no due date
    ids = [item.id for item in sorted_items]
    assert ids == ["register", "appointment", "bring", "landlord"]
