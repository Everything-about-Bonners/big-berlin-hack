"""BureauCat load test: N users doing the demo flow (ask stream -> form -> PDF). See loadtest/README.md.

Each simulated user loops:
  1. POST /api/ask/stream with a question: mostly from a small pool of repeated questions (warm cache), sometimes
     a brand-new one (random city/people/date, so every cache misses). New questions are capped per run
     (LOADTEST_NEW_MAX) to keep Gemini/Tavily spend small.
  2. GET /api/forms/{form_id} and POST /api/cases/{case_id}/form with a few fields (like the wizard).
  3. GET /api/cases/{case_id}/pdf.
Custom metrics (request type "SSE"):
  first_event   time to the first server-sent event (a progress step)
  first_content time to the first checklist item or the result: what the user waits for ("first step")
  answer        time to the final result event
Failures: any non-2xx (incl. 429), an SSE "error" event, a stream without a result.

Rate limits are per client IP. Locally (host http://127.0.0.1:8000, behind Caddy's place) each user sends its own
X-Forwarded-For so it counts as a separate visitor; through Caddy every user shares the VM's IP unless
LOADTEST_TOKEN matches the server's (then X-Loadtest-Client is used as the client key).
"""

import json
import os
import random
import threading
import time

from locust import HttpUser, between, events, task
from requests.adapters import HTTPAdapter

from questions import CITIES, ORIGINS, POOL

FORM_FIELDS = {"family_name": "Muster", "first_names": "Erika", "birth_date": "1990-01-01",
               "new_street": "Musterstraße 1", "new_postcode": "10115"}

_new_lock = threading.Lock()
_new_used = 0


def _new_budget_ok() -> bool:
    global _new_used
    with _new_lock:
        if _new_used >= int(os.environ.get("LOADTEST_NEW_MAX", "5")):
            return False
        _new_used += 1
        return True


def new_question() -> str:
    """A question no cache has seen: random origin, city, people and day."""
    day = random.randint(1, 28)
    people = random.randint(1, 5)
    return (f"We are {people} people and moved from {random.choice(ORIGINS)} to {random.choice(CITIES)} on "
            f"{day} November. What do we need to do first? (ref {random.randint(1000, 9999)})")


def _metric(name: str, start: float, exc: Exception | None = None, length: int = 0) -> None:
    events.request.fire(request_type="SSE", name=name, response_time=(time.perf_counter() - start) * 1000,
                        response_length=length, exception=exc, context={})


class _SNIAdapter(HTTPAdapter):
    """Connect to https://127.0.0.1 (the VM's Caddy) but speak TLS for the public hostname, so the test goes
    through Caddy and its blue/green upstreams exactly like real users (LOADTEST_SNI_HOST=<hostname>)."""

    def init_poolmanager(self, *args, **kwargs):
        host = os.environ["LOADTEST_SNI_HOST"]
        kwargs["server_hostname"] = host
        kwargs["assert_hostname"] = host
        super().init_poolmanager(*args, **kwargs)


class Visitor(HttpUser):
    wait_time = between(2, 6)   # reading time between steps

    def on_start(self) -> None:
        if os.environ.get("LOADTEST_SNI_HOST"):
            self.client.mount("https://", _SNIAdapter())
            self.client.headers["Host"] = os.environ["LOADTEST_SNI_HOST"]
        self.ip = f"{random.randint(11, 99)}.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}"
        self.headers = {"X-Forwarded-For": self.ip, "X-Loadtest-Client": self.ip}
        if os.environ.get("LOADTEST_TOKEN"):
            self.headers["X-Loadtest-Token"] = os.environ["LOADTEST_TOKEN"]

    def ask(self) -> dict | None:
        new = random.random() < float(os.environ.get("LOADTEST_NEW_RATE", "0.1")) and _new_budget_ok()
        msg = new_question() if new else random.choice(POOL)
        start = time.perf_counter()
        got_first = got_content = False
        result = None
        with self.client.post("/api/ask/stream", json={"message": msg}, headers=self.headers, stream=True,
                              name="/api/ask/stream" + (" [new]" if new else ""), catch_response=True,
                              timeout=90) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
                return None
            try:
                for line in resp.iter_lines(decode_unicode=True):
                    if not line or not line.startswith("data: "):
                        continue
                    ev = json.loads(line[6:])
                    if not got_first:
                        got_first = True
                        _metric("first_event", start)
                    if ev["type"] in ("item", "result") and not got_content:
                        got_content = True
                        _metric("first_content" + (" [new]" if new else ""), start)
                    if ev["type"] == "error":
                        resp.failure(f"SSE error {ev.get('status')}: {str(ev.get('detail'))[:80]}")
                        return None
                    if ev["type"] == "result":
                        result = ev["data"]
                        _metric("answer" + (" [new]" if new else ""), start)
            except Exception as e:  # noqa: BLE001 - broken stream = failure
                resp.failure(f"stream broke: {type(e).__name__}")
                return None
            if result is None:
                resp.failure("stream ended without a result")
                return None
            resp.success()
        return result

    @task
    def demo_flow(self) -> None:
        res = self.ask()
        if not res or not res.get("case_id") or res.get("form_id") in ("", "not-supported", None):
            return
        case_id, form_id = res["case_id"], res["form_id"]
        time.sleep(random.uniform(2, 5))
        self.client.get(f"/api/forms/{form_id}", headers=self.headers, name="/api/forms/[id]")
        # Each visitor types their own data, so PDFs are really filled (no cache hit across users).
        fields = {**FORM_FIELDS, "family_name": f"Muster{random.randint(1, 10**6)}"}
        with self.client.post(f"/api/cases/{case_id}/form", json={"fields": fields}, headers=self.headers,
                              name="/api/cases/[id]/form", catch_response=True) as r:
            if r.status_code == 404:
                r.failure("case not found (write not finished)")
                return
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
                return
        time.sleep(random.uniform(1, 3))
        self.client.get(f"/api/cases/{case_id}/pdf", headers=self.headers, name="/api/cases/[id]/pdf")
