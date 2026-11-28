# Load test (Locust)

Simulates N visitors doing the demo flow: `POST /api/ask/stream` → `GET /api/forms/{id}` →
`POST /api/cases/{id}/form` → `GET /api/cases/{id}/pdf`, with 2–6 s reading time between steps.
Questions come mostly from a small repeated pool (`questions.py`, answered from the cache after the warm-up) and
a few brand-new ones per run (random city/people/date, so every cache misses), capped by `LOADTEST_NEW_MAX` to keep
Gemini/Tavily spend small.

```bash
python3 -m venv /tmp/lt && /tmp/lt/bin/pip install locust
LOCUST=/tmp/lt/bin/locust LOADTEST_NEW_MAX=4 loadtest/run.sh before http://127.0.0.1:8000 10 50 100
```

Custom metrics (type `SSE` in Locust): `first_event` (first progress step), `first_content` (first checklist
item or the result: the "first step" the user waits for), `answer` (final result). `[new]` = uncached question.
A failure is any non-2xx (incl. 429), an SSE `error` event or a stream that ends without a result.
`summarize.py` prints p50/p95/error rate per metric and level from Locust's CSVs (`loadtest/results/`, git-ignored).

Rate limits are per client IP. On the VM against `http://127.0.0.1:8000` each simulated user sends its own
`X-Forwarded-For` (trusted from private peers, see `app/guard.py`), so each counts as one visitor. Through Caddy all
users share the VM's IP; set `LOADTEST_TOKEN` to the server's value to use `X-Loadtest-Client` as the client key.
Note: every answered question creates a real case in ClickHouse.
