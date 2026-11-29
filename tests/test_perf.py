"""Tests for the performance / production-readiness work: streaming checklist items, NDJSON parsing, page
trimming, thinking config, speculative search, situation cache, deferred case write, rate limit, body cap,
readiness/drain, versioned static assets."""

import json
from datetime import date
from unittest.mock import patch

import httpx
import pytest

from app import agent, guard, store
from app.integrations import gemini
from app.integrations.tavily import Page
from app.models import AskRequest, ChecklistItem, Situation, Source

REG_URL = "https://service.berlin.de/dienstleistung/120686/"


def _page(url=REG_URL, content="Anmeldung innerhalb von 14 Tagen."):
    return Page(title="Anmeldung", url=url, content=content, as_of="2026-11-20")


# --- NDJSON parser -----------------------------------------------------------------------------------------

def test_ndjson_parser_emits_objects_as_they_complete():
    got = []
    p = gemini.NDJSONParser(got.append)
    p.feed('{"id": "a", "ti')
    assert got == []                          # incomplete: nothing yet
    p.feed('tle": "A"}\n{"id": "b"')
    assert got == [{"id": "a", "title": "A"}]
    p.feed(', "title": "B {not a brace}"}\n')
    assert [o["id"] for o in got] == ["a", "b"]
    p.close()


def test_ndjson_parser_tolerates_fences_pretty_printing_and_junk():
    got = []
    p = gemini.NDJSONParser(got.append)
    p.feed('```json\n{\n  "id": "a",\n  "source_urls": ["u"]\n}\nnoise {broken\n')
    p.feed('{"summary": "S"}\n```')
    p.close()
    assert got == [{"id": "a", "source_urls": ["u"]}, {"summary": "S"}]


# --- page trimming -----------------------------------------------------------------------------------------

def test_relevant_excerpt_keeps_matching_sentences_within_limit():
    filler = "Öffnungszeiten und Parkplätze sind am Standort angegeben. " * 60
    content = filler + "Für Kindergeld brauchen Sie die Steuer-ID des Kindes. " + filler
    out = gemini.relevant_excerpt(content, gemini._terms("Kindergeld Steuer-ID twins"), limit=300)
    assert len(out) <= 300
    assert "Steuer-ID des Kindes" in out


def test_prompt_pages_caps_count_and_length():
    pages = [_page(url=f"https://service.berlin.de/{i}", content="x " * 2000) for i in range(7)]
    out = gemini.prompt_pages(pages, Situation(service="anmeldung"), "How do I register?")
    assert len(out) == gemini.MAX_PAGES
    assert all(len(p.content) <= gemini.PAGE_CHARS for p in out)
    assert len(pages[0].content) > gemini.PAGE_CHARS          # originals untouched


# --- thinking config ---------------------------------------------------------------------------------------

def test_thinking_is_off_for_both_calls_and_understand_uses_the_fast_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    calls = []

    def fake_post(self, url, json=None, headers=None, timeout=None):
        calls.append((url, json))
        req = httpx.Request("POST", url)
        text = '{"service": "anmeldung", "people": 1, "language": "en"}'
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]}, request=req)

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    gemini.understand("I moved to Berlin")
    url, payload = calls[0]
    assert gemini.UNDERSTAND_MODEL in url and "key=" not in url
    assert payload["generationConfig"]["thinkingConfig"] == gemini.THINKING[gemini.UNDERSTAND_MODEL]
    assert gemini.THINKING[gemini.MODEL] == {"thinkingBudget": 0}


def test_thinking_config_rejected_retries_without_it(monkeypatch):
    sent = []

    def fake_post(self, url, json=None, headers=None, timeout=None):
        sent.append(json)
        req = httpx.Request("POST", url)
        if "thinkingConfig" in json["generationConfig"]:
            return httpx.Response(400, text="Thinking level MINIMAL is not supported", request=req)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}, request=req)

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    assert gemini._call_model("k", {"generationConfig": {}}, gemini.MODEL, 5) == {}
    assert len(sent) == 2


# --- streaming write_checklist -----------------------------------------------------------------------------

def _fake_stream(lines):
    def fake(key, payload, model, timeout, on_obj):
        parser = gemini.NDJSONParser(on_obj)
        for chunk in lines:
            parser.feed(chunk)
        parser.close()
        return parser.count
    return fake


def test_write_checklist_streams_sourced_items_and_drops_unsourced(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(gemini, "_stream_model", _fake_stream([
        f'{{"id": "landlord", "title": "Get the landlord confirmation", "detail": "d", "due_label": "now", '
        f'"source_urls": ["{REG_URL}"]}}\n',
        '{"id": "made_up", "title": "Unsourced", "detail": "d", "due_label": "now", "source_urls": ["https://x.y"]}\n',
        '{"summary": "Register within 14 days."}\n',
    ]))
    seen = []
    summary, items = gemini.write_checklist(Situation(service="anmeldung"), [_page()], "q", on_item=seen.append)
    assert summary == "Register within 14 days."
    assert [i.id for i in items] == ["landlord"] and [i.id for i in seen] == ["landlord"]


def test_write_checklist_stream_failure_falls_back(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setenv("GEMINI_API_KEY", "k")

    def boom(*a, **k):
        raise HTTPException(503, "down")

    monkeypatch.setattr(gemini, "_stream_model", boom)
    monkeypatch.setattr(gemini, "_call_model", boom)
    summary, items = gemini.write_checklist(Situation(service="anmeldung", to_city="Berlin"), [_page()], "q",
                                            on_item=lambda i: None)
    assert items and all(i.sources for i in items)           # deterministic sourced checklist


# --- agent: item events, speculative search, caches, deferred write ----------------------------------------

def _mocks(mock_ch, mock_gemini, mock_tavily, mode="stub"):
    agent.clear_cache()
    mock_gemini.MAX_PAGES = 4
    mock_gemini.mode.return_value = mode
    mock_gemini.map_fields.return_value = {}
    mock_tavily.mode.return_value = mode
    mock_ch.mode.return_value = "stub"
    mock_ch.create_case.return_value = "case-1"
    mock_tavily.search_official.return_value = [_page()]


def _item(id_="register"):
    return ChecklistItem(id=id_, title="Register", detail="d", due_label="within 14 days",
                         sources=[Source(title="A", url=REG_URL, as_of="2026-11-20")])


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
def test_ask_emits_items_with_deadlines_and_defers_case_write(mock_ch, mock_gemini, mock_tavily):
    _mocks(mock_ch, mock_gemini, mock_tavily)
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Berlin")
    mock_tavily.search_official.return_value = [_page()]

    def write(situation, pages, question=None, timeout=25.0, on_item=None, **kw):
        on_item(_item())
        return "S", [_item()]

    mock_gemini.write_checklist.side_effect = write
    streamed, deferred = [], []
    resp = agent.ask(AskRequest(message="I moved to Berlin. How do I register?", move_in_date="2026-11-20"),
                     today=date(2026, 11, 28), on_item=streamed.append, defer=deferred.append)
    assert streamed[0].due == "2026-12-04"                    # deadline computed in code, also when streamed
    assert resp.case_id and not mock_ch.create_case.called    # answer does not wait for ClickHouse
    deferred[0]()
    mock_ch.create_case.assert_called_once()
    assert mock_ch.create_case.call_args.kwargs["case_id"] == resp.case_id


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
def test_speculative_search_is_reused_when_the_guess_matches(mock_ch, mock_gemini, mock_tavily):
    _mocks(mock_ch, mock_gemini, mock_tavily)
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Hamburg")
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("S", [])
    mock_tavily.search_official.return_value = [_page()]
    agent.ask(AskRequest(message="I moved from Bonn to Hamburg. How do I register?"))
    assert mock_tavily.search_official.call_count == 1        # started before understand, reused after
    assert "Hamburg" in mock_tavily.search_official.call_args.args[0]


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
def test_speculative_search_is_replaced_when_the_guess_is_wrong(mock_ch, mock_gemini, mock_tavily):
    _mocks(mock_ch, mock_gemini, mock_tavily)
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Köln")
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("S", [])
    mock_tavily.search_official.return_value = [_page()]
    agent.ask(AskRequest(message="Ich bin umgezogen, was muss ich tun?"))   # guess: Berlin
    queries = [c.args[0] for c in mock_tavily.search_official.call_args_list]
    assert any("Köln" in q for q in queries)


def test_guess_city():
    assert agent.guess_city("I moved from Bonn to Hamburg") == "Hamburg"
    assert agent.guess_city("We live in Munich and had a baby") == "Munich"
    assert agent.guess_city("What do I need for Wohngeld?") == "Berlin"


def test_situation_key_groups_same_situation_and_separates_origins():
    base = dict(service="anmeldung", to_city="Berlin", people=2, language="en")
    k1 = agent.situation_key(Situation(from_city="Bonn", **base))
    k2 = agent.situation_key(Situation(from_city="Hamburg", from_country="Germany", **base))
    k3 = agent.situation_key(Situation(from_city="Kyiv", from_country="Ukraine", **base))
    k4 = agent.situation_key(Situation(from_city="Paris", from_country="France", **base))
    assert k1 == k2 and len({k1, k3, k4}) == 3
    assert agent.situation_key(Situation(service="out_of_scope")) is None
    other = dict(service="other", to_city="Berlin")
    tax, bafoeg = Situation(topic="tax", **other), Situation(topic="BAföG", **other)
    assert agent.situation_key(tax) != agent.situation_key(bafoeg)


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
def test_situation_cache_answers_a_differently_worded_question(mock_ch, mock_gemini, mock_tavily, monkeypatch):
    _mocks(mock_ch, mock_gemini, mock_tavily, mode="live")
    mock_tavily.search_official.return_value = [_page()]
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("Cached summary", [_item()])
    mock_gemini.understand.return_value = Situation(service="anmeldung", from_city="Bonn", to_city="Berlin")
    agent.ask(AskRequest(message="I moved from Bonn to Berlin. How do I register?"))
    mock_gemini.understand.return_value = Situation(service="anmeldung", from_city="Leipzig", to_city="Berlin")
    resp = agent.ask(AskRequest(message="Just arrived in Berlin from Leipzig, what now?"))
    assert mock_gemini.write_checklist.call_count == 1
    assert resp.mode["gemini"] == "cached" and resp.situation.from_city == "Leipzig"
    agent.clear_cache()


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
def test_shared_cache_works_across_workers(mock_ch, mock_gemini, mock_tavily, monkeypatch):
    monkeypatch.setenv("AGENT_SHARED_CACHE", "1")
    _mocks(mock_ch, mock_gemini, mock_tavily, mode="live")
    mock_tavily.search_official.return_value = [_page()]
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("S", [_item()])
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Berlin")
    agent.ask(AskRequest(message="I moved to Berlin. How do I register?"))
    agent._cache.clear()                                      # another worker: empty memory, same store
    resp = agent.ask(AskRequest(message="I moved to Berlin. How do I register?"))
    assert resp.mode["gemini"] == "cached" and mock_gemini.understand.call_count == 1
    agent.clear_cache()


# --- API: stream item events, deferred write, readiness, assets --------------------------------------------

def test_stream_sends_item_events_before_result(client, monkeypatch):
    def fake_write(situation, pages, question=None, timeout=25.0, on_item=None, **kw):
        for i in gemini.demo_checklist(pages):
            if on_item:
                on_item(i)
        return "S", gemini.demo_checklist(pages)

    monkeypatch.setattr(gemini, "write_checklist", fake_write)
    r = client.post("/api/ask/stream", json={"message": "I moved from Bonn to Berlin. How do I register?"})
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    types = [e["type"] for e in events]
    assert "item" in types and types.index("item") < types.index("result")
    item = next(e for e in events if e["type"] == "item")["data"]
    assert item["sources"] and item["due"]
    case_id = events[-1]["data"]["case_id"]
    assert client.get("/api/forms/berlin-anmeldung").status_code == 200
    assert client.post(f"/api/cases/{case_id}/form", json={"fields": {}}).status_code == 200   # case was written


def test_ask_case_is_usable_right_after_the_answer(client):
    r = client.post("/api/ask", json={"message": "I moved from Bonn to Berlin. How do I register?"})
    case_id = r.json()["case_id"]
    assert client.post(f"/api/cases/{case_id}/form", json={"fields": {}}).status_code == 200


def test_ready_reports_draining(client, monkeypatch, tmp_path):
    from app import api

    drain = tmp_path / "drain"
    monkeypatch.setattr(api, "DRAIN_FILE", str(drain))
    assert client.get("/api/ready").status_code == 200
    drain.touch()
    r = client.get("/api/ready")
    assert r.status_code == 409 and r.json()["ready"] is False
    assert client.get("/api/health").status_code == 200       # health itself stays up


def test_html_references_versioned_assets(client):
    html = client.get("/").text
    assert 'src="app.js?v=' in html and 'src="path.js?v=' in html and 'href="path.css?v=' in html
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert 'src="app.js?v=' in client.get("/case.html").text


# --- rate limit + body cap ---------------------------------------------------------------------------------

def test_rate_limit_per_client_ip(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "2")
    monkeypatch.setattr(guard, "check_rate", guard.check_rate)
    headers = {"X-Forwarded-For": "203.0.113.7"}
    body = {"message": "Tell me a cake recipe"}             # out of scope: cheap
    # TestClient's peer is "testclient" (not private): route through a private peer + XFF like Caddy does
    monkeypatch.setattr(guard, "client_ip", lambda scope: "203.0.113.7")
    codes = [client.post("/api/ask", json=body, headers=headers).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    r = client.post("/api/ask/stream", json=body, headers=headers)
    assert r.status_code == 429 and "wait" in r.json()["detail"] and r.headers["retry-after"]
    monkeypatch.setattr(guard, "client_ip", lambda scope: "198.51.100.1")
    assert client.post("/api/ask", json=body).status_code == 200            # other IPs unaffected


def test_rate_limit_daily_cap(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "1000")
    monkeypatch.setenv("RATE_LIMIT_PER_DAY", "3")
    # Use a fixed timestamp (noon) to avoid "fails at midnight" issues
    now = 1700000000.0 + 43200 
    assert [guard.check_rate("192.0.2.1", now + i) for i in range(3)] == [None, None, None]
    assert guard.check_rate("192.0.2.1", now + 3) > 60


def test_client_ip_trusts_forwarded_for_only_from_private_peers():
    xff = [(b"x-forwarded-for", b"81.2.69.160")]
    assert guard.client_ip({"client": ("172.17.0.1", 1), "headers": xff}) == "81.2.69.160"
    assert guard.client_ip({"client": ("8.8.8.8", 1), "headers": xff}) == "8.8.8.8"
    assert guard.client_ip({"client": ("127.0.0.1", 1), "headers": []}) is None   # internal: not limited
    assert guard.client_ip({"client": ("172.17.0.1", 1), "headers": [(b"x-forwarded-for", b"10.0.0.5")]}) is None


def test_body_over_16kb_is_rejected(client):
    r = client.post("/api/ask", content=json.dumps({"message": "x" * 20000}),
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    assert "too long" in r.json()["detail"]


def test_store_counter_expires(tmp_path, monkeypatch):
    monkeypatch.setenv("BUREAUCAT_STORE", str(tmp_path / "s.sqlite3"))
    assert store.incr("c", 60) == 1 and store.incr("c", 60) == 2
    store.put("k", {"a": 1}, 60)
    assert store.get("k") == {"a": 1}
    store.put("old", 1, -1)
    assert store.get("old") is None


@pytest.mark.parametrize("model", ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"])
def test_every_used_model_has_a_thinking_config(model):
    assert model in gemini.THINKING


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
def test_form_prefill_runs_after_the_answer(mock_ch, mock_gemini, mock_tavily):
    _mocks(mock_ch, mock_gemini, mock_tavily)
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Berlin")
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("S", [_item()])
    mock_gemini.map_fields.return_value = {"family_name": "Koval"}
    deferred = []
    agent.ask(AskRequest(message="I am Olena Koval and moved to Berlin"), defer=deferred.append)
    assert not mock_gemini.map_fields.called                  # not on the answer path
    deferred[0]()
    mock_gemini.map_fields.assert_called_once()
    assert mock_ch.create_case.call_args.args[0]["form"] == {"family_name": "Koval"}
