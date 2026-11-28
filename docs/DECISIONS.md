# Decisions

Append-only. One entry per decision that someone else (human or agent) needs to know.

<!--
## 12:10 — Use FastAPI for the backend (#7)
Why: team knows it, async websockets for Vonage audio.
Rejected: Node/Express (fewer people know it).
-->

## 14:30 — Stack: FastAPI + static HTML/JS, one container on :8000 (#3)
Why: one language for backend and AI calls, no frontend build step, fast to deploy on the VM.
Rejected: Vite/React (extra build and toolchain for little demo value).

## 14:30 — Stubs per integration, `AMTSHELFER_ALLOW_STUBS` flag (#3)
Each partner module returns labelled stub data when its key is missing (`mode` shows "stub (...)").
On stage, set it to 0 so a missing key fails loudly instead of faking data.

## 14:30 — Privacy: sensitive form fields bypass the LLM (#3)
Fields with `sensitive: true` in the form schema are rejected by `/form` and only accepted on
`/secure-fields` after a Vonage Verify code. Deadlines are computed in code, not by Gemini.

## 14:09 — Vonage Verify and SMS via Basic Auth and HTTPX (#24)
Why: Both Verify v2 and Messages API SMS endpoints support Basic Auth using the API Key and Secret, which simplifies configuration without needing JWT. Used `httpx` instead of adding `requests` since we have `httpx` installed in `requirements.txt` already.

## 2026-11-28 — Vonage errors become clear JSON errors, not 500s (#24)
Why: demo step 6 must never show a bare 500. Vonage failures raise `VonageError` (with the HTTP status to return), and `app/main.py` turns it into a JSON `{"detail"}` response next to `MissingKey`: timeout → 504, network → 503, 409 open request → cancel + retry once, then 409 "code already sent", 429 → 429, other 4xx/5xx → 502 with Vonage's title/detail. Messages never contain the phone number. `send_sms` returns False instead of raising, so the reminder worker can't crash.

## 14:19 — PDF Preview Colors (#26)
Why: to show form status at a glance without reading.
- Dark Green: filled
- Red: missing
- Blue: secure_link
- Orange: signature

## 15:00 — Tavily failure policy: fall back to hand-checked pages (#20)
If the live Tavily call errors, times out, or returns no official result, `search_official`
returns the hand-checked pages from `stub_data` (with their own `as_of` date) so `/api/ask`
still shows a sourced checklist, and `mode.tavily` reads "live (last call fell back ...)".
With `AMTSHELFER_ALLOW_STUBS=0` it raises `IntegrationError` instead, which `main.py` maps to
HTTP 502. Only live results are cached, per (query, max_results, day).
