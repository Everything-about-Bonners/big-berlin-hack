"""depends_on / documents on checklist items: parsed from Gemini, cleaned to earlier ids, demo items set them."""

from app.agent import link_steps
from app.integrations import gemini
from app.models import ChecklistItem, Source

SRC = Source(title="Anmeldung", url="https://service.berlin.de/dienstleistung/120686/", as_of="2026-11-28")


def item(id_, depends_on=(), documents=()):
    return ChecklistItem(id=id_, title=id_, detail="", due_label="now", sources=[SRC],
                         depends_on=list(depends_on), documents=list(documents))


def test_to_item_parses_and_bounds_new_fields():
    by_url = {SRC.url: SRC}
    it = gemini._to_item({"id": "bring", "title": "Bring papers", "source_urls": [SRC.url],
                          "depends_on": ["landlord", "", 3, None], "documents": ["Passport", "x" * 200] + ["d"] * 20},
                         by_url)
    assert it.depends_on == ["landlord", "3"]
    assert it.documents[0] == "Passport" and len(it.documents[1]) == 80 and len(it.documents) == 8


def test_to_item_tolerates_missing_or_wrong_types():
    it = gemini._to_item({"id": "a", "title": "A", "source_urls": [SRC.url], "depends_on": "landlord",
                          "documents": {"x": 1}}, {SRC.url: SRC})
    assert it.depends_on == [] and it.documents == []


def test_link_steps_keeps_only_earlier_ids():
    items = link_steps([item("a", ["b"]), item("b", ["a", "a", "zzz"]), item("c", ["c", "a", "b"])])
    assert [i.depends_on for i in items] == [[], ["a"], ["a", "b"]]   # forward ref, unknown id, self ref dropped


def test_demo_items_have_parallel_steps_and_the_bring_papers():
    checked = {i.id: i for i in gemini.demo_checklist([])}
    assert checked["landlord"].depends_on == [] and checked["appointment"].depends_on == []   # parallel
    assert checked["bring"].depends_on == ["landlord", "appointment"]
    assert "Passport or ID card" in checked["bring"].documents


def test_document_notes_kept_only_when_they_line_up_with_documents():
    def notes(n):
        raw = {"id": "b", "title": "B", "source_urls": [SRC.url], "documents": ["Passport", "Geburtsurkunde"],
               "document_notes": n}
        return gemini._to_item(raw, {SRC.url: SRC}).document_notes
    assert notes(["From the Bürgeramt.", "From the Standesamt."]) == ["From the Bürgeramt.", "From the Standesamt."]
    assert notes(["", "From the Standesamt."]) == []   # a blank would shift the Standesamt note onto the passport
    assert notes(["a", "b", "extra"]) == []
    assert len(gemini.demo_checklist([])[-1].document_notes) == 3
