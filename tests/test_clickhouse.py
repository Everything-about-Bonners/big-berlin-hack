"""ClickHouse live path against a tiny fake of the HTTP interface (no real database needed)."""

import json
import re

import httpx
import pytest

from app.config import IntegrationError
from app.integrations import clickhouse


class FakeClickHouse:
    """Keeps the newest row per case_id, like ReplacingMergeTree ... FINAL."""

    def __init__(self):
        self.cases: dict[str, dict] = {}
        self.reminders: list[dict] = []
        self.accounts: dict[str, dict] = {}
        self.ddl: list[str] = []
        self.headers: dict = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.headers = dict(request.headers)
        q = request.url.params["query"]
        body = request.content.decode()
        if q.startswith("CREATE TABLE"):
            self.ddl.append(q)
            return httpx.Response(200)
        if q.startswith("INSERT INTO cases"):
            row = json.loads(body)
            old = self.cases.get(row["case_id"])
            if old is None or row["updated_at"] >= old["updated_at"]:
                self.cases[row["case_id"]] = row
            return httpx.Response(200)
        if q.startswith("INSERT INTO reminders"):
            self.reminders += [json.loads(line) for line in body.splitlines()]
            return httpx.Response(200)
        if q.startswith("INSERT INTO accounts"):
            row = json.loads(body)
            self.accounts[row["username"]] = row
            return httpx.Response(200)
        assert request.url.params["select_sequential_consistency"] == "1"
        if "FROM accounts FINAL WHERE username" in q:
            un = request.url.params["param_un"]
            row = self.accounts.get(un)
            if not row:
                return httpx.Response(200, text="")
            payload = {"username": row["username"], "password_hash": row["password_hash"], "phone": row["phone"]}
            return httpx.Response(200, text=json.dumps(payload) + "\n")
        if "FROM reminders FINAL WHERE status = 'scheduled'" in q:
            param_now = request.url.params["param_now"]
            cids = []
            for r in self.reminders:
                if r.get("status", "scheduled") == "scheduled" and r["send_at"] <= param_now:
                    cids.append(r["case_id"])
            lines = [json.dumps({"case_id": cid}) for cid in set(cids)]
            return httpx.Response(200, text="\n".join(lines) + "\n" if lines else "")
        if "WHERE case_id" in q:
            row = self.cases.get(request.url.params["param_cid"])
            return httpx.Response(200, text=json.dumps({"data": row["data"]}) + "\n" if row else "")
        if "WHERE verify_request" in q:
            rid = request.url.params["param_rid"]
            hit = next((r for r in self.cases.values() if r["verify_request"] == rid), None)
            return httpx.Response(200, text=json.dumps({"case_id": hit["case_id"]}) + "\n" if hit else "")
        if "total_cases" in q:
            total = len(self.cases)
            forms = sum(1 for c in self.cases.values() if json.loads(c["data"]).get("form"))
            verified = sum(1 for c in self.cases.values() if json.loads(c["data"]).get("phone_verified"))
            return httpx.Response(200, text=json.dumps({
                "total_cases": str(total),
                "forms_started": str(forms),
                "verified_users": str(verified)
            }) + "\n")
        if "FROM cases FINAL GROUP BY service" in q:
            svc_counts = {}
            for c in self.cases.values():
                s = json.loads(c["data"]).get("situation", {}).get("service")
                if s:
                    svc_counts[s] = svc_counts.get(s, 0) + 1
            lines = [json.dumps({"service": k, "count": v}) for k, v in svc_counts.items()]
            return httpx.Response(200, text="\n".join(lines) + "\n" if lines else "")
        if "FROM cases FINAL WHERE city != '' GROUP BY city" in q:
            city_counts = {}
            for c in self.cases.values():
                city = json.loads(c["data"]).get("situation", {}).get("to_city")
                if city:
                    city_counts[city] = city_counts.get(city, 0) + 1
            lines = [json.dumps({"city": k, "count": v}) for k, v in city_counts.items()]
            return httpx.Response(200, text="\n".join(lines) + "\n" if lines else "")
        if "median(JSONExtractInt(data, 'answer_time_ms'))" in q:
            times = []
            for c in self.cases.values():
                t = json.loads(c["data"]).get("answer_time_ms")
                if t is not None:
                    times.append(t)
            if not times:
                # ClickHouse returns nan when no rows match
                return httpx.Response(200, text='{"med": nan}\n')
            times.sort()
            return httpx.Response(200, text=json.dumps({"med": times[len(times) // 2]}) + "\n")
        if "arrayJoin(JSONExtractArrayRaw(data, 'missing_documents'))" in q:
            doc_counts = {}
            for c in self.cases.values():
                docs = json.loads(c["data"]).get("missing_documents", [])
                for d in docs:
                    doc_counts[d] = doc_counts.get(d, 0) + 1
            lines = [json.dumps({"doc": json.dumps(k), "count": v}) for k, v in doc_counts.items()]
            return httpx.Response(200, text="\n".join(lines) + "\n" if lines else "")
        raise AssertionError(f"unexpected query {q}")


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("CLICKHOUSE_HOST", "https://ch.example:8443")
    monkeypatch.setenv("CLICKHOUSE_USER", "default")
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "pw")
    monkeypatch.setattr(clickhouse, "_schema_ready", False)
    return FakeClickHouse()


def test_case_round_trip_and_updates(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    cid = clickhouse.create_case({"situation": {"to_city": "Berlin"}}, client=client)
    assert len(fake.ddl) == 3 and fake.headers["x-clickhouse-key"] == "pw"
    case = clickhouse.get_case(cid, client=client)
    assert case["situation"] == {"to_city": "Berlin"} and case["form"] == {}
    assert case["history"] == []

    clickhouse.update_case(cid, client=client, form={"surname": "Muster"})
    clickhouse.update_case(cid, client=client, verify_request="req-1", phone="+49000")
    clickhouse.update_case(
        cid, client=client, append_history=[{"role": "user", "text": "Hi", "timestamp": "2026"}]
    )
    clickhouse.update_case(
        cid, client=client, append_history=[{"role": "assistant", "text": "Hello", "timestamp": "2026"}]
    )
    case = clickhouse.get_case(cid, client=client)
    assert case["form"] == {"surname": "Muster"} and case["phone"] == "+49000"
    assert case["history"] == [
        {"role": "user", "text": "Hi", "timestamp": "2026"},
        {"role": "assistant", "text": "Hello", "timestamp": "2026"},
    ]
    assert clickhouse.find_by_verify_request("req-1", client=client) == cid
    assert clickhouse.find_by_verify_request("nope", client=client) is None
    assert clickhouse.get_case("missing", client=client) is None
    assert len(fake.ddl) == 3, "schema is created once"


def test_reminders_are_written_to_queue_table(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    cid = clickhouse.create_case({}, client=client)
    clickhouse.update_case(cid, client=client, reminders=[
        {"send_at": "2026-12-01T09:00:00+01:00", "text": "Anmeldung", "status": "scheduled"}])
    assert fake.reminders[0]["send_at"] == "2026-12-01 08:00:00.000"  # stored in UTC
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}", fake.reminders[0]["updated_at"])


def test_update_unknown_case_raises_key_error(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    with pytest.raises(KeyError):
        clickhouse.update_case("missing", client=client, form={})


@pytest.mark.parametrize("handler", [
    lambda r: httpx.Response(500, headers={"X-ClickHouse-Exception-Code": "60"}, text="secret row"),
    lambda r: (_ for _ in ()).throw(httpx.ConnectTimeout("slow", request=r)),
])
def test_failures_become_integration_errors_without_row_data(fake, handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(IntegrationError, match="ClickHouse") as e:
        clickhouse.create_case({"secure": {"id": "C01X00T47"}}, client=client)
    assert "secret" not in str(e.value) and "C01X00T47" not in str(e.value)
    assert clickhouse._schema_ready is False, "a failed DDL is retried on the next call"

def test_live_get_due_reminders_and_update(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    cid = clickhouse.create_case({}, client=client)
    clickhouse.update_case(cid, client=client, phone="+49000")
    clickhouse.update_case(cid, client=client, reminders=[
        {"send_at": "2026-12-01T09:00:00+01:00", "text": "A", "status": "scheduled"},
        {"send_at": "2026-12-05T09:00:00+01:00", "text": "B", "status": "scheduled"}
    ])
    
    # 2026-12-02 is after the first reminder, before the second
    now_iso = "2026-12-02T12:00:00Z"
    
    due = clickhouse.get_due_reminders(now_iso, client=client)
    assert len(due) == 1
    assert due[0]["case_id"] == cid
    assert due[0]["phone"] == "+49000"
    assert due[0]["text"] == "A"
    assert "reminder_id" in due[0]
    
    clickhouse.update_reminder_status(cid, due[0]["reminder_id"], "sent", client=client)
    
    # verify it was updated
    case = clickhouse.get_case(cid, client=client)
    assert case["reminders"][0]["status"] == "sent"
    assert case["reminders"][1]["status"] == "scheduled"
    
    # query again, shouldn't be due
    due_again = clickhouse.get_due_reminders(now_iso, client=client)
    assert len(due_again) == 0



def test_funnel_metrics(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    assert clickhouse.get_funnel_metrics(client=client) == {"total_cases": 0, "forms_started": 0, "verified_users": 0}

    _ = clickhouse.create_case({}, client=client)
    cid2 = clickhouse.create_case({}, client=client)
    clickhouse.update_case(cid2, client=client, form={"name": "Test"})
    cid3 = clickhouse.create_case({}, client=client)
    clickhouse.update_case(cid3, client=client, form={"name": "Test"}, phone="+49000", phone_verified=True)

    metrics = clickhouse.get_funnel_metrics(client=client)
    assert metrics == {"total_cases": 3, "forms_started": 2, "verified_users": 1}


def test_insights_live_handles_nan_and_empty(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    # When fake has no cases, median returns nan
    res = clickhouse.get_insights(client=client)
    assert res == {
        "questions_per_service": {},
        "questions_per_city": {},
        "median_answer_time_ms": 0,
        "top_missing_documents": {},
    }

    # Add a case without answer_time_ms (historical case migration scenario)
    cid = clickhouse.create_case({"situation": {"service": "anmeldung", "to_city": "Berlin"}}, client=client)
    assert cid
    res = clickhouse.get_insights(client=client)
    assert res["questions_per_service"] == {"anmeldung": 1}
    assert res["questions_per_city"] == {"Berlin": 1}
    assert res["median_answer_time_ms"] == 0
    assert res["top_missing_documents"] == {}


def test_insights_live_populated(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    clickhouse.create_case(
        {
            "situation": {"service": "anmeldung", "to_city": "Berlin"},
            "answer_time_ms": 1200,
            "missing_documents": ["passport", "landlord_confirmation"],
        },
        client=client,
    )
    clickhouse.create_case(
        {
            "situation": {"service": "anmeldung", "to_city": "Hamburg"},
            "answer_time_ms": 1800,
            "missing_documents": ["passport"],
        },
        client=client,
    )
    res = clickhouse.get_insights(client=client)
    assert res["questions_per_service"] == {"anmeldung": 2}
    assert res["questions_per_city"] == {"Berlin": 1, "Hamburg": 1}
    assert res["median_answer_time_ms"] == 1800
    assert res["top_missing_documents"] == {"passport": 2, "landlord_confirmation": 1}


def test_insights_stub(monkeypatch):
    monkeypatch.delenv("CLICKHOUSE_HOST", raising=False)
    monkeypatch.delenv("CLICKHOUSE_PASSWORD", raising=False)
    with clickhouse._lock:
        clickhouse._cases.clear()

    res = clickhouse.get_insights()
    assert res == {
        "questions_per_service": {},
        "questions_per_city": {},
        "median_answer_time_ms": 0,
        "top_missing_documents": {},
    }

    clickhouse.create_case(
        {
            "situation": {"service": "wohngeld", "to_city": "Berlin"},
            "answer_time_ms": 950,
            "missing_documents": ["income_proof"],
        }
    )
    res = clickhouse.get_insights()
    assert res["questions_per_service"] == {"wohngeld": 1}
    assert res["questions_per_city"] == {"Berlin": 1}
    assert res["median_answer_time_ms"] == 950
    assert res["top_missing_documents"] == {"income_proof": 1}


def test_accounts_round_trip(fake):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    assert clickhouse.get_account("nonexistent", client=client) is None
    clickhouse.write_account("alice", "hash123", "+4912345678", client=client)
    acc = clickhouse.get_account("alice", client=client)
    assert acc is not None
    assert acc["username"] == "alice"
    assert acc["password_hash"] == "hash123"
    assert acc["phone"] == "+4912345678"
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}", fake.accounts["alice"]["updated_at"])


