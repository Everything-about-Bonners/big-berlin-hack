# Architecture: BureauCat

The stack is **FastAPI (Python 3.12)** with a **static HTML/JS frontend** that FastAPI serves itself.
It is one Docker container on port 8000, with no build step for the frontend.
Every partner integration sits behind a module with a stub. A missing key switches only that
integration to a labelled stub (`mode: "stub (...)"`). With `AMTSHELFER_ALLOW_STUBS=0`, a missing key
returns 503 instead, and the error names the variable.

```
browser (web/) ──/api──▶ app/api.py ──▶ app/agent.py ──▶ integrations/gemini.py  (understand, checklist)
                                   │                └──▶ integrations/tavily.py  (official sources)
                                   ├──▶ app/forms/   (schema, preview, PDF)
                                   ├──▶ integrations/vonage.py   (Verify OTP, SMS)
                                   └──▶ integrations/clickhouse.py (cases, reminders)
```

## Modules and owners
| Module | Path | Lane | Notes |
|---|---|---|---|
| API routes + models (contract) | `app/api.py`, `app/models.py` | lane:core | Contract changes go through a separate PR, reviewed by core and experience |
| Agent pipeline | `app/agent.py` | lane:core | Message → situation → sources → checklist. Deadlines are computed in code, never by the LLM. Loads `docs/amtshelfer.md` to define rules/sources. |
| Gemini | `app/integrations/gemini.py` | lane:core | Uses `gemini-3.5-flash` (with fallback to `gemini-3.8-flash`; see `docs/SOURCES.md`). Never receives a field with `sensitive: true` |
| Tavily | `app/integrations/tavily.py`, `app/integrations/stub_data.py` | lane:core | `include_domains` = official sites only |
| Vonage | `app/integrations/vonage.py` | lane:core | Verify v2 plus Messages SMS. Never log phone numbers |
| ClickHouse | `app/integrations/clickhouse.py` | lane:core | Tables `cases` and `reminders`; in-memory stub |
| Direct actions | `app/actions.py` | lane:core | `GET /api/actions`: per city + service, Tavily search + Extract → Gemini → code verifies every URL/phone/address against the official page; cached 24 h |
| Reminder worker | `app/reminders.py` (new) | lane:core | Background loop: due reminders → Vonage SMS |
| Form library | `app/forms/` (`library/`, `schemas/`, `filler.py`, `preview.py`) | lane:core | real official city PDFs, filled from one canonical schema per service (see "Form library") |
| Auth tokens | `app/auth.py`, `app/config.py` | lane:core | HMAC case token issued after Verify; owner token (creating browser) and account session (password + SMS) for My cases |
| My cases (several cases per person) | `app/cases.py`, `web/cases.js` | lane:core (API) + lane:experience (UI) | Account and device case lists, restore, delete; see "My cases" contracts |
| Tell it once (profile + packet) | `app/profile.py`, `app/packet.py`, `web/cases.js`, `web/path.js` | lane:core (API) + lane:experience (UI) | One profile per person from all their cases; "Download everything" packet; see "Tell it once" contracts |
| Snap a letter | `app/letters.py`, `web/letters.js`, `web/samples/` | lane:core (API) + lane:experience (UI) | Photo/PDF of an official letter → Gemini vision → masked fields, deadline (computed in code), branch on the path map, SMS reminders; flag `snap_letter` |
| Call the Amt for me | `app/calls.py`, `app/call_policy.py`, `app/call_brain.py`, `app/call_audio.py`, `app/integrations/vonage_voice.py`, `app/integrations/gradium_stream.py`, `web/call.js` | lane:core (API + bridge) + lane:experience (UI) | AI phone call in German (Vonage Voice + Gradium streaming STT/TTS + Gemini), live translated transcript, appointment on the map; flag `call_amt` (default OFF); see "Call the Amt" |
| Frontend | `web/` (`index.html` + `path.js`/`path.css` = main page; `app.js` shared helpers + case page; `style.css` case page) | lane:experience | Calls only the contracts below |
| Case page (SMS link) | `web/case.html` (new) | lane:experience | Opened from the SMS link `/case.html?id=<case_id>` |
| Voice (stretch) | `web/voice.js`, `app/integrations/gradium.py` | lane:experience | Experience owns the UI. The backend file needs a ping to core |
| Demo data + simulator | `fixtures/` | lane:proof | Invented people only |
| Tests / e2e | `tests/` | lane:proof | Each lane adds unit tests for its own logic. Proof owns `tests/test_demo_flow.py` and e2e |
| README, pitch, video, Aikido report | `README.md`, `docs/pitch/` | lane:proof | |
| Infra + deploy + CI | `Dockerfile`, `docker-compose.yml`, `scripts/`, `.github/` | lane:head | |
| Admin dashboard | `admin/` | lane:head | Host service at `/admin`, see "Admin dashboard" below |
| Product docs | `docs/BRIEF.md`, `docs/ARCHITECTURE.md` | lane:head | |

## Contracts
The source of truth is `app/models.py`, which pydantic validates. All bodies are JSON, and every date
is ISO `YYYY-MM-DD`. Do not use `/health` or `/brain*` at the app level: Caddy on the VM owns them.

### `GET /api/health`
```json
{ "status": "ok",
  "integrations": { "gemini": "live", "tavily": "stub (TAVILY_API_KEY missing)",
                    "clickhouse": "stub (not implemented yet)", "vonage": "stub (...)" },
  "config": { "app_secret": "set", "public_base_url": "missing", "allow_stubs": true },
  "gemini_model": "gemini-3.5-flash" }
```

### `GET /api/config`: public UI settings (admin dashboard)
Response `{"flags": {"clarify", "voice", "language_picker", "form_filling", "sms_verify", "direct_actions": bool}, "languages": [str],
"max_message_chars": int, "maintenance": bool, "maintenance_message": str, "announcement": str,
"quick_start": [{"id", "label": {lang: str}, "prompt": {lang: str}}]}` (additive: intro pills from the case types with
quick start on; `web/path.js` keeps the static pills when the list is empty). Never contains
secrets or the domain list. Read by `web/config.js` (hides the mic, disabled languages, the form/secure steps,
skips `/api/clarify`, shows the banner). Values come from the live settings file (see "Admin dashboard" below).
Flag off / maintenance: `/api/ask` and `/api/ask/stream` → 503 with the maintenance message; `/api/clarify` →
`{"questions": []}`; voice → `/api/voice/*` 503; form filling → form submit + PDF 503; SMS verify →
`/api/verify/start` 503 (all with header `X-Planned-Unavailable: 1`, logged as info, not as errors);
direct actions → `/api/actions` returns `{"actions": [], "mode": "off"}` (200) and the UI skips the call.

### `GET /api/metrics/funnel`
```json
{ "total_cases": 120,
  "forms_started": 85,
  "verified_users": 60 }
```

### `POST /api/ask`: demo steps 1–2
Request: `{ "message": "I moved from Bonn to Berlin. How do I register?", "move_in_date": "2026-11-20" | null }`
Response:
```json
{ "case_id": "1edff03fa43c",
  "situation": { "service": "anmeldung", "from_city": "Bonn", "to_city": "Berlin",
                 "move_in_date": "2026-11-20", "people": 1, "language": "en" },
  "answer": "You moved from Bonn to Berlin. You must register ... within 14 days ...",
  "checklist": [
    { "id": "register", "title": "Register your new address (Anmeldung)", "detail": "...",
      "due": "2026-12-04", "due_label": "by 4 Dec",
      "sources": [ { "title": "Anmeldung einer Wohnung – Service Berlin",
                     "url": "https://service.berlin.de/dienstleistung/120686/", "as_of": "2026-11-28" } ],
      "depends_on": ["landlord"], "documents": [] }
  ],
  "form_id": "berlin-anmeldung",
  "mode": { "gemini": "live", "tavily": "live", "clickhouse": "live" } }
```
Rules:
- The web app opts into intake with `clarify: true`. If address registration needs a destination,
  the response has `clarification: "destination_city"`, an empty checklist and no case ID. No
  research runs for that turn. Resend the original message with `destination_city` to continue.
  The same question is asked when the person moves to Germany from abroad and names no city. Resend with
  `city_unknown: true` (additive) for "I don't know yet": a nationwide plan, no assumed city.
- An item without a source is dropped.
- `phase` (additive, default null): moving from abroad, `"before_entry"` (done before entering Germany) or
  `"after_entry"`. Set by `app/plan_rules.py`; the map and the case page draw a "You enter Germany" divider.
- `depends_on` (additive, default `[]`): ids of EARLIER items this step needs first; `[]` = can start right
  away. The backend drops forward, unknown and self references (`agent.link_steps`). The web map draws
  parallel branches from it; without it the map falls back to the list order.
- `documents` (additive, default `[]`): the papers a step is about, one short name each. The web map shows
  a step with 2+ papers as a stack that fans out into one node per paper. Names are in the answer language,
  with the official German name in brackets.
- `document_notes` (additive, default `[]`): one note per entry of `documents`, same order: what the paper is
  and where to get it. May be shorter than `documents` (never longer); the web pane shows it when a paper is opened.
- `due` for `register` is move-in + 14 days. Without a move-in date, it counts from today.
- Response codes: 503 if a key is missing and stubs are off; 422 if the body is invalid;
  413 if the body is over 16 KB; 429 (with `Retry-After` and a plain-language `detail`) over the per-IP rate
  limit (default 30/min, 300/day per IP, 600/min for everyone together; see `app/guard.py`).
- The case is written to ClickHouse right after the response is sent (background task); the `case_id` in the
  response is final. Case endpoints wait up to ~5 s for a case that is still being written (form prefill via `gemini.map_fields` also runs in that background step).

### `GET /api/actions?city=<city>&service=<service>`: "Do it directly" (additive)
Direct actions for one city + service, looked up lazily by the UI after the path map is shown (never part of
`/api/ask`, so the answer is never slower). No case id, no personal data: the result is shared and cached per
city + service for 24 h.
```json
{ "city": "Berlin", "service": "anmeldung", "mode": "live | live (cached) | stub (...) | off | failed (...)",
  "actions": [
    { "kind": "booking", "label": "Book a Bürgeramt appointment", "value": "https://service.berlin.de/terminvereinbarung/",
      "step": "appointment",
      "source": { "title": "Termin buchen – Service Berlin", "url": "https://service.berlin.de/terminvereinbarung/",
                  "as_of": "2026-11-29", "official": true } } ] }
```
- `kind`: `online_service` | `account` | `booking` (value = URL) · `phone` | `address` | `hours` (value = text).
- `step`: `register` | `form` | `appointment` | `account`: which step pane shows it (UI: appointment → the appointment
  step; register/form/account → the form step, or the first step when there is no form).
- Guarantees (checked in code, `app/actions.py`): every URL is on the official-domain allowlist (incl. verified city
  sites from `app/citydomains.py`) and is a link on (or is) its official source page; every phone/address/hours
  string literally appears on its source page. Anything else is dropped. At most 8 actions. Nothing is ever booked
  or submitted for the user.
- `service`: `anmeldung` and `wohngeld` are looked up; any other service → `[]`. Unknown city / no official city
  site → `[]`.
- Never 5xx: Tavily/Gemini failure, timeout (20 s budget) or the `direct_actions` flag off → 200 with `"actions": []`.
  Berlin always gets the hand-checked set (`stub_data.BERLIN_ACTIONS`, mode `live (hand-checked)`); other cities are
  looked up live; stub mode (no Tavily/Gemini key): `[]` for them.

### `POST /api/ask/stream`: same request, server-sent events
Same request body, limits and final answer as `/api/ask`, streamed as `text/event-stream`; each event is one
`data: <json>` line followed by a blank line:
- `{"type": "step", "kind": "understand|understood|search|found|write|done|queue", "text": "..."}`: live progress.
  `queue` = high demand: the answer is waiting for a free slot or for an identical question asked a moment
  earlier ("High demand right now: your answer starts in about N s…"). Show it like any other step.
- `{"type": "item", "data": <ChecklistItem>}`: one checklist item, sent the moment Gemini has written it
  (already sourced, `due` filled in code). Show it immediately. Items may arrive 0..n times.
- `{"type": "result", "data": <AskResponse>}`: the complete answer, exactly what `/api/ask` returns. It is
  authoritative: the UI replaces the streamed items with `data.checklist` (hand-checked demo items may be
  added or swapped there).
- `{"type": "error", "status": 503, "detail": "..."}`: the request failed.

Questions longer than 1000 characters (`ASK_MAX_CHARS`) get `413 {"detail": "..."}` on both endpoints.
Messages that try to override the assistant's instructions ("ignore all previous instructions", "reveal your
system prompt") get an `out_of_scope`-style answer without any Gemini/Tavily call (`app/safety.py`).

### `GET /api/ready`
Load-balancer readiness for Caddy's active health check: `200 {"ready": true, "open_streams": 0}`, or
`409 {"ready": false, "open_streams": N}` while the container drains during a blue/green deploy.
`open_streams` = `/api/ask/stream` responses still open in this container; `scripts/deploy.sh` waits for 0 (max
60 s) before stopping a draining container. Not for humans or monitoring (use `/api/health`).

### `GET /api/metrics` (Prometheus text) and `GET /api/metrics/summary` (JSON)
Counters and histograms aggregated over all workers and both containers through Redis (`# scope: cluster`;
`scope: process` = Redis down, this worker only). Series: `bbh_http_requests_total{route,method,status}`,
`bbh_http_request_duration_seconds{route,method}` (time to response start), `bbh_ask_seconds{phase=first_content|answer}`,
`bbh_integration_duration_seconds{provider,op}`, `bbh_integration_calls_total`, `bbh_integration_errors_total`,
`bbh_cache_total{cache=answer|situation|tavily|map_fields,result=hit|miss}`, `bbh_coalesced_total{kind}`,
`bbh_rate_limited_total{scope=ip|global}`, `bbh_provider_queued_total`, `bbh_provider_degraded_total{reason}`,
`bbh_gemini_tokens_total{model,kind}`, `bbh_blocked_messages_total`, `bbh_open_streams`.
The summary is the small JSON for the brain dashboard:
`{"scope", "store": "redis|sqlite", "requests", "error_rate_5xx", "ask": {"streams", "first_content_p50_s",
"first_content_p95_s", "answer_p50_s", "answer_p95_s", "open_streams_here"}, "cache_hit_rate": {...},
"coalesced", "rate_limited": {"ip", "global"}, "providers": {"gemini|tavily|clickhouse": {"calls", "errors",
"p95_s", "queued", "degraded"}}, "gemini_tokens", "quota_today": {"gemini|tavily": {"used", "cap"}},
"circuits": {"gemini": false, "tavily": false}, "blocked_messages"}`. Totals count since Redis started;
quantiles are estimated from the histogram buckets. No personal data in either.

### `GET /api/forms/{form_id}`: demo step 3
```json
{ "form_id": "berlin-anmeldung", "title": "...", "title_de": "Anmeldung bei der Meldebehörde",
  "source_url": "https://service.berlin.de/dienstleistung/120686/", "as_of": "2026-11-28", "note": "...",
  "fields": [ { "key": "family_name", "label": "Family name", "label_de": "Familienname",
                "section": "person_1", "type": "text|date|select|postcode", "required": true,
                "sensitive": false, "signature": false, "options": null } ] }
```

### `POST /api/cases/{case_id}/form`: demo step 4
- Header `Authorization: Bearer <token>` is required once a phone is bound to the case. Returns 401 without a valid token.
- Request: `{ "fields": { "family_name": "Koval", ... } }`. Only non-sensitive keys are allowed; unknown keys are ignored. This is a **partial update**: sent keys are merged into the stored form, and an empty value clears a field.
- A **sensitive key returns 422** and is never stored.

Response (`FormPreview`):
```json
{ "case_id": "...", "form_id": "berlin-anmeldung",
  "fields": [ { "key": "id_number", "label": "...", "label_de": "Seriennummer",
                "value": "enter via secure link", "status": "filled|missing|secure_link|signature" } ],
  "missing": ["birth_date"],
  "pdf_url": "/api/cases/<id>/pdf",
  "appointment_url": "https://service.berlin.de/terminvereinbarung/",
  "next_steps": [ { "title": "...", "detail": "...", "url": "..." | null, "source": { ...Source } | null } ],
  "documents": [ { "form_id": "berlin-wohnungsgeber", "title": "Landlord confirmation (Berlin)",
                   "title_de": "Wohnungsgeberbestätigung", "audience": "you|landlord",
                   "pdf_url": "/api/cases/<id>/pdf?doc=berlin-wohnungsgeber", "source_url": "https://www.berlin.de/...",
                   "source_domain": "berlin.de", "stand": "2016-11-02" | null,
                   "label": "Official form from berlin.de, version 2016-11-02",
                   "thumbnail_url": "/api/forms/berlin-wohnungsgeber/thumbnail.png" } ] }
```
`documents` (additive, default `[]`): the official PDFs of the case, main form first; empty for the federal demo
forms (`kg1`, `wohngeld`). `appointment_url` is the Berlin booking page for Berlin, else the city's official portal.

### `GET /api/cases/{case_id}/pdf[?doc=<form_id>]`
- Header `Authorization: Bearer <token>` is required once a phone is bound to the case. Returns 401 without a valid token.
- Library forms: the **real official PDF**, filled (still an editable AcroForm; flat forms get a text overlay).
  Sensitive fields (`id_number`, `religion`) and the signature are always blank. `doc` selects another document from
  `documents` (404 if it is not one of the case's documents). 503 if the shipped original fails its sha256 check.
- `kg1` / `wohngeld`: a generated copy stamped "DEMO COPY – NOT FOR SUBMISSION".

Secure values: `POST /api/cases/{case_id}/secure-fields` (token) validates (tax ID = 11 digits, IBAN checksum; 422
messages never echo the value), stores, and returns `{ok, secure_fields_set, masked: {key: "•••• •••• 901"},
added_to_pdf, message}`; an empty value removes a key. `GET /api/cases/{id}` adds `secure_masked`. With the case token,
`/pdf` merges the secure values into the official PDF server-side (rules marked `secure`), uncached. Form schemas add
optional `hint` and `target` (which official field a secure value fills) per field.

### `GET /api/forms/{form_id}/thumbnail.png`
Public PNG of page 1 of the blank official form (cached 1 day). 404 for non-library forms.

### `POST /api/verify/start` and `POST /api/verify/check`: demo step 6 (Vonage 2FA)
- Start, request: `{ "case_id": "...", "phone": "+49..." }` (optional: `"username": "...", "password": "..."` for account login/registration). Response: `{ "request_id": "...", "mode": "live|stub (...)" }`
- Check, request: `{ "request_id": "...", "code": "123456" }`. Response: `{ "verified": true, "token": "<case_id>.<hmac>" }`
- In stub mode only, code `123456` is accepted.
- A case is bound to the first phone number that starts Verify. A different number returns 409.
- If account credentials are provided: existing accounts require matching password (401) and phone (409); new accounts are registered only after 2FA code is verified via check.

### `POST /api/cases/{case_id}/secure-fields` (header `Authorization: Bearer <token>`)
- Request: `{ "fields": { "id_number": "..." } }`. Only keys with `sensitive: true` are allowed.
- Response: `{ "ok": true, "secure_fields_set": ["id_number"] }`. Values are never echoed back.
- Codes: 401 without a valid token; 422 for a non-sensitive key.

### `GET /api/cases/{case_id}` (header `Authorization: Bearer <token>`): case page
```json
{ "case_id": "...", "situation": { ... }, "checklist": [ ... ], "preview": { ...FormPreview } | null,
  "secure_fields_set": ["id_number"],
  "reminders": [ { "send_at": "2026-12-01T09:00:00+01:00", "text": "...", "status": "scheduled|sent|failed" } ],
  "history": [ { "role": "user|assistant", "text": "...", "timestamp": "2026-11-28T15:00:00+00:00" } ],
  "updated_at": "...", "form_id": "berlin-anmeldung" | null, "progress": { "done": 3, "total": 8, "label": "3 of 8 done" } }
```
- `form_id`, `progress` (additive): the fillable form even before it was first saved (so the page can show secure
  fields), and the map position stored by the main page (`PATCH /api/cases/{id}/meta`), as in `GET /api/me/cases`.
- `history` (additive, oldest first, `[]` if none): every `POST /api/cases/{case_id}/followup` appends the user question and the assistant answer. Stored in the case's ClickHouse `data` JSON.

### `PATCH /api/cases/{case_id}/timeline` (additive): the person's time frame
- Header `Authorization: Bearer <case token>` (SMS token; 401 without it).
- Request: `{ "move_in_date": "2027-07-29" | null }` (null = already here). 422 outside a year ago .. 3 years ahead.
- Sets `situation.move_in_date` and only the dates the rules give (`app/timeline.py`): register the address + the
  landlord confirmation within 14 days after moving in (BMG § 17), visa / entry steps by the arrival day; other steps
  keep their labels. Scheduled SMS reminders are rebuilt (3 days before each deadline, 30 days before arrival-day
  steps); sent / failed ones are kept. Response: the case page (`GET /api/cases/{case_id}` shape).

### `POST /api/cases/{case_id}/followup`
- Request: `{ "message": "Can I bring my dog to the appointment?" }`
- Side effect: the question and answer are appended to the case `history` (see `GET /api/cases/{case_id}`), with the
  optional `context` (the step the question was asked on). If storing fails, the answer is still returned.
- The last 6 history messages are given to the answer, so "and how much does it cost?" refers to the earlier question.

### `GET /api/cases/{case_id}/history` (additive)
- Header `Authorization: Bearer <case token>` (same token as the case page; 401 without it).
- Response: `{ "case_id": "...", "history": [ { "role": "user|assistant", "text": "...", "timestamp": "...", "context": "the step \"...\"" | null } ] }`
- One conversation per case: the step chat ("Any questions on this part?") and the case page Q&A both append to it,
  so it survives new tabs and devices. The step chat keeps its sessionStorage copy as an instant cache.
- Response:
```json
{ "answer": "Yes, but you must register the dog separately.",
  "new_checklist_items": [ { "id": "dog", "title": "Register your dog", ... } ] }
```

### My cases: several cases per person (additive, `app/cases.py`, UI `web/cases.js`)
A person can have several cases (Anmeldung + Kindergeld + Wohngeld …) and switch between them. Proof of ownership,
one of: the case's **SMS token** (after Verify); the **owner token** the creating browser gets with the answer
(`POST /api/ask` / `/ask/stream` result field `owner_token`, signed `owner:<case>.<exp>`, 180 days, never accepted
where an SMS token is required); an **account session** `acct.<exp>.<hmac>.<username>` (30 days, after password + SMS
code) for cases attached to that account (`case.account`). No endpoint lists a case without one of these proofs.
Account sessions go in `X-Account-Session` (or `Authorization` on `/api/me/*`).
- `POST /api/account/login` `{username, password}` → SMS code to the account's phone: `{request_id, mode, phone_hint}`;
  401 wrong user/password (same message); 503 if Vonage fell back to the stub (never a stub second factor).
- `POST /api/account/verify` `{request_id, code}` → `{verified, username, account_token}`. Unknown or used request ids
  return `{verified:false}` without calling Vonage.
- `POST /api/verify/check` (additive): when the check creates an account or logs in to an existing one (username +
  password given at `/verify/start`), the case is attached to it and the response also has `account_token`, `username`.
- `GET /api/me/cases` (account session) → `{username, cases: [CaseSummary]}`, newest first. `CaseSummary` =
  `{case_id, goal, service, city, created_at, updated_at, progress: {done, total, label: "n of m done"}, phone_bound, account}`.
- `POST /api/me/cases` `{case_id, token}` (account session + the case's owner/SMS token) attaches a case; 403 without
  a valid case token, 409 if it belongs to another account. Used for new cases while logged in and, at login, for
  the cases this device already has.
- `POST /api/cases/lookup` `{cases: [{case_id, token}]}` (max 50) → `{cases: [CaseSummary]}` for the cases whose token
  is valid (the device list without an account; invalid, deleted, unknown ones are left out).
- `GET /api/cases/{id}/state` → `{case_id, situation, checklist, form_id, answer, goal, form, history, summary, cur, mode,
  token?}`: everything to reopen the map. Owner token: OK unless a phone is bound (then 401, like `/form`). SMS token or
  the owning account: also `token`, a fresh SMS-grade case token, so `/form`, `/pdf`, `/secure-fields`, `/history`
  and the case page work on a new device (the account login already passed the SMS factor).
- `PATCH /api/cases/{id}/meta` `{goal?, answer?, cur?, total?}` (any proof) → `CaseSummary`. The map progress and goal
  text, so lists on other devices show them. Form values are not sent here.
- `DELETE /api/cases/{id}` (owner token if no phone is bound, else SMS token or owning account) → `{ok}`. The case is
  replaced by a tombstone `{case_id, deleted: true}`: no data, no phone, no reminders; every case endpoint then 404s.
- UI: header "My cases" (count badge) opens a drawer (goal, city, "n/m steps done", last update; Open, Case page,
  Delete with an inline confirm); "＋ New case" (was "Start over") starts a fresh goal and keeps the others. The device
  list lives in `localStorage["bureaucat:cases"]` (ids, owner/SMS tokens, goal, city, progress; never form values),
  the account session in `localStorage["bureaucat:account"]`. Opening a case writes its state into the tab's saved
  case (`sessionStorage["bureaucat:case"]`) and reloads; unsent form edits of the case you leave stay in this tab.
  `/?case=<id>` opens a case, `/?cases=1` opens the drawer; `case.html?id=` works for any of your cases.

### Tell it once: profile + packet (additive, `app/profile.py`, `app/packet.py`; flag `tell_it_once`)
Proof = the same as My cases: `X-Account-Session` (all the account's cases, full access) and/or `cases:
[{case_id, token}]` (owner or SMS token per case, max 50). A phone-bound case shown with only its owner token is
left out. Nothing is listed or filled without proof; a case's values never reach a caller without its token.
- `POST /api/profile {cases, case_id?}` -> `{enabled, form_id, values, missing, from_cases:[{case_id, goal, service}]}`.
  `values` = answers for the fields of `case_id`'s form that the case has not filled itself, from the person's other
  cases (precedence: own value > newest form save (`form_at`) > older cases > derived: new address of a move =
  current `street/postcode/city`, move-in date = `tenancy_start`). Never sensitive keys, never signatures. `missing` =
  required questions still empty ("2 more questions for your form"). 401 without proof, 403 if `case_id` is not
  proven. Flag off: `{enabled: false, values: {}, ...}`.
- `POST /api/packet {cases, format: "zip"|"pdf"}` -> `application/zip` (default) or one merged `application/pdf`,
  `Content-Disposition: attachment`, `Cache-Control: no-store`, `X-Packet-Files`. ZIP: `00-index.pdf` (cover: form
  title, office, source URL, Stand, case), `01-what-to-bring.pdf` (per case: office, in person vs by post, booking /
  online links from "Do it directly" (cache only, never a new lookup), originals vs copies, deadlines, steps), then
  every official document of every case (`NN-<title>-<where>.pdf`; online applications: a `.txt` with the answers to
  copy). Values = the case's own + profile gaps; secure values merged server-side only for cases with full access
  (SMS token or owning account). Built in memory per request. Merged PDF: fields renamed per document (`-p<n>`).
  401 without proof, 503 when `tell_it_once` or `form_filling` is off. Rate limit bucket `packet` (6/min, 60/day).
- UI: the form step fills empty fields from `/api/profile` (only when another case exists on the device/account),
  shows "✓ N answers filled in from your other cases · M more questions for your form" and hides the filled fields
  ("Show all questions"). "📦 Download everything" (+ "as one PDF") in the My cases drawer, on the review step and on
  the case page.
### `POST /api/letters`: Snap a letter (additive, `app/letters.py`, UI `web/letters.js`)
Request `{image: <base64, no data: prefix>, mime: "image/jpeg"|"image/png"|"image/webp"|"application/pdf",
case_id?: str, language?: str}`; header `Authorization: Bearer <SMS token or owner token>` when `case_id` is given
(a phone-bound case needs the SMS token). Max 6 MB decoded (body cap 8 MB), rate bucket `letter` 6/min, 40/day per IP.
The browser sends a downscaled JPEG (≤1600 px, q 0.8) with the user's black boxes already painted into the pixels.
Response `{case_id, new_case, owner_token|null, letter, new_item_ids, checklist, situation, answer,
sms: {confirmation: "sent"|"not_verified"|"no_phone"|"rate_limited"|"failed", reminders: n}, mode, stub}`;
`letter` = `{id, sender_office, letter_type, subject, letter_date, law_area, key_facts, amount_eur, reference_masked,
deadline (ISO|null), deadline_kind ("stated"|"computed"|null), deadline_why [lines], deadline_action, deadline_quote,
explanation, next_steps [{title, detail}], consult_advice, advice_reason, language, created_at}`.
Without `case_id` a new case with `situation.service = "letter"` is created (joins My cases via the owner token).
With one, `checklist` items with `kind: "letter"` (root, `depends_on: []`, due chip) and `kind: "letter_step"`
(chained) are appended, the letter is stored in `case.letters`, and a verified phone (`phone_verified`) gets reminders
at deadline −3 d and −1 d 09:00 Berlin plus one immediate confirmation SMS (max 3 per case per day). Errors: 401 no
proof, 409 too many letters, 413 too large, 415 not an image/PDF, 422 not a letter, 502/503 Gemini, 503 flag off
(`X-Planned-Unavailable`). `ChecklistItem` gained optional `kind` and `letter_id`; `Situation.service` gained
`"letter"` (both additive).

### Call the Amt for me (additive, `app/calls.py`, UI `web/call.js`; flag `call_amt`, default OFF)
Call flow:
```
browser (web/call.js)                 app (any worker; state in Redis)                    partners
 "📞 Call for me" on an appointment step
 confirm name/goal/dates/consent ──POST /api/calls──► allowlist + limits + safe facts ──► Vonage Voice POST /v1/calls
                                                       (JWT, from = VONAGE_VOICE_FROM,       NCCO connect → wss://…/api/calls/ws/{id}?k=…
                                                        length_timer 240 s)                   audio/l16;rate=16000
 poll GET /api/calls/{id} (0.7 s) ◄── transcript ◄── Bridge (WS /api/calls/ws/{id}) ◄──── 20 ms PCM frames (clerk)
   German + translation, timer                         clerk audio ──► Gradium STT stream (de, pcm_16000) ── text + VAD
   hang-up ──POST …/hangup──► callhup:{id}             end of turn (VAD 2 steps) → flush → Gemini 3.5-flash-lite
                                                       (next German sentence + both translations, JSON) → Gradium
                                                       TTS stream (Jule, pcm_16000) → 640-byte frames ─────► Vonage
                                                       → {"action":"notify"} = playback done; barge-in → {"action":"clear"}
 outcome card ◄── Gemini extracts {result,date,time,place,reference,bring,summary} after the call
 "Add to my plan" ──POST …/confirm──► case.appointment (+ case.calls transcript) → path map node + Vonage SMS
```
- `GET /api/calls/config` → `{available, flag, configured, numbers: [{index, label: "+49 ••• ••• 678"}], max_s}`;
  `available` only when the flag is on AND `VONAGE_APPLICATION_ID`, `VONAGE_PRIVATE_KEY_B64`, `VONAGE_VOICE_FROM`,
  `CALL_ALLOWED_NUMBERS`, `GRADIUM_API_KEY`, `PUBLIC_BASE_URL` are set. Numbers are never sent in full.
- `POST /api/calls` (header `Authorization: Bearer <SMS token or owner token>`; a phone-bound case needs the SMS
  token) `{case_id, number_index, name, goal, preferred_dates?, notes?, needs?, language?, consent: true}` →
  `{call_id, view_token, to, max_s}`. Errors: 400 no consent, 401 not your case, 403 index not on the allowlist,
  404 case, 429 limits (5 calls/hour overall, 3/hour per IP, one call at a time), 502 Vonage refused, 503 flag off /
  not configured (`X-Planned-Unavailable`).
- `GET /api/calls/{id}` (header `X-Call-Token: <view_token>`) → `{call_id, status: dialing|ringing|connecting|live|
  ending|ended, to, elapsed_s, max_s, transcript: [{who: agent|clerk, de, tr, t, interrupted?}], end_reason,
  outcome|null, outcome_confirmed, latency_ms: [...], language}`.
- `POST /api/calls/{id}/hangup` (X-Call-Token) → `{ok}`. `POST /api/calls/{id}/confirm` (X-Call-Token)
  `{result: appointment|info|none, date: YYYY-MM-DD, time: HH:MM, place, reference, bring: [..], summary}` →
  `{ok, outcome, appointment|null, sms: sent|failed|no_phone}`; 409 while the call runs. An appointment is stored as
  `case.appointment` `{date, time, place, reference, bring, source: "call", call_id, confirmed_at}`; the last 5 calls
  (transcript, outcome, confirmed) as `case.calls`. `GET /api/cases/{id}/state` returns both (additive).
- `POST /api/calls/admin-test` (header `Authorization: Bearer <ADMIN_TOKEN>`) `{number_index, name?, goal?,
  preferred_dates?, city?, language?}` → same as `POST /api/calls`, without a case and with the flag OFF: the first real
  end-to-end test call. Same allowlist, limits and safety rules.
- `POST /api/calls/vonage/events` (Vonage status webhook; only known call uuids are used) and
  `GET|POST /api/calls/vonage/answer` (fallback NCCO for calls without our inline NCCO).
- WS `/api/calls/ws/{id}?k=<per-call secret>`: Vonage only; first text message `websocket:connected`, then binary
  20 ms L16 frames both ways; JSON `notify`/`clear` actions from us, `websocket:notify|cleared|dtmf` events from Vonage.
- Health: `config.calls` = `live` or `off (<missing keys>)`. No audio is stored anywhere.

### Internal Python interfaces (core-internal; tests rely on them)
- `tavily.search_official(query, max_results=5) -> list[Page{title,url,content,as_of}]`
- `gemini.understand(message) -> Situation`
- `gemini.write_checklist(situation, pages, question=None, timeout=25, on_item=None, registration=None, leaving=False,
  max_pages=4) -> (summary, list[ChecklistItem])`
  (with `on_item`, the checklist is streamed as NDJSON via `streamGenerateContent` and `on_item(item)` is called
  per sourced item; at most `gemini.MAX_PAGES` = 4 pages, each trimmed to its most relevant ~1500 characters)
- `vonage.start_verify(phone) -> request_id`
- `vonage.check_verify(request_id, code) -> bool`
- `vonage.send_sms(phone, text) -> bool`
- `clickhouse.create_case(dict, case_id=None) -> case_id` (`case_id` pre-generated for the background write)
- `clickhouse.get_case(id)`
- `clickhouse.update_case(id, **changes)` (special key `append_history=[...]` extends `history` instead of replacing it)
- `clickhouse.find_by_verify_request(request_id)`

Each integration module exposes `IMPLEMENTED` and `mode()`. Set `IMPLEMENTED = True` once live code exists.

## Form library (official PDFs)
`app/forms/library/<city_key>/<slug>/` holds one official form each (11 city forms in 7 cities, plus federal forms
in `bund/` with `scope: "federal"`, valid in every city: Kindergeld KG 1 and its per-child Anlage Kind, joined by the
`bundle` entry in KG 1's meta.json):
- `form.pdf`: the original government download, **byte-identical** (sha256 in `meta.json`, checked before every fill).
- `meta.json`: `form_id` (`<city_key>-<service>`, e.g. `dortmund-anmeldung`; Berlin keeps `berlin-anmeldung`),
  `city`, `city_key`, `service` (`anmeldung|wohnungsgeber|beiblatt|abmeldung`), `title_de`, `title_en`, `source_url`,
  `source_verified`, `stand` (version printed on the form, or null + `stand_note`), `sha256`, `pages`,
  `kind` (`acroform|flat`), `encrypted` (Frankfurt, Hamburg: AES, empty user password), optional `thumbnail_page`.
- `mapping.json` (acroform): reviewed rules `{pdf, value: "{template|transform}", when: {key: [values]}, export,
  font_size, multiline}`. `overlay.json` (flat: Bonn, Köln): `{page, x, y, size, max_width, value | mark, when}` in
  PDF points (origin bottom-left, y = baseline). `thumb.png`: page preview. `fields.json`: scan output (build only).

Canonical schemas: `app/forms/schemas/fields.json` (one definition per key, `sensitive` flags, person keys:
`persons[0]` = unprefixed keys, `persons[1]` = `p2_*`) and one file per service listing its keys and required flags.
`GET /api/forms/<library form_id>` returns the service schema, so the UI asks each canonical field once and any
city's form is filled from the same answers. `app/forms/filler.py` drops sensitive keys before any rule runs,
decrypts, fills (DD.MM.YYYY dates, checkbox export values read from the PDF, radio exports, comb digits), sets
`NeedAppearances` and never flattens. Selection: `forms.determine_form_id(city, service, text)` (city names
normalised: München/Munich → `muenchen`, Köln/Cologne → `koeln`): the city's Anmeldung; else its
Wohnungsgeberbestätigung (Bonn, Köln) or Beiblatt (Hamburg) plus a note to get the registration form at the
Bürgeramt; else `not-supported` with that note and the city's official domain. `forms.documents_for` adds the
landlord confirmation ("for your landlord") and, when a previous flat is kept, the Beiblatt.
Build tools (`scripts/forms/`, not shipped): `scan.py`, `render_review.py`, `propose_mapping.py` (Gemini, once,
offline), `thumbnail.py`. See README "Add a city form".

**Land forms and online applications (forms round 3).** Services that differ per Bundesland live in
`library/land-<code>/<service>/` (`scope: "land"`, `land`, `land_key` = ISO 3166-2 code without "DE-"): Wohngeld
(all 16 Länder, filled PDFs) and Elterngeld (12 filled PDFs, 4 official online applications). `app/forms/laender.py`
maps ~600 cities and the Land names to a Land (`land_of("Leipzig") == "sn"`). Selection order in
`forms.determine_form_id`: the city's own form → the Land's form → the federal one (`bund/`). For goals the
understand step reports as `other`, `forms.detect_service` recognises elterngeld, kinderzuschlag, wohngeld,
buergergeld, bafoeg, steuer_erfassung, gewerbe, rundfunk and fuehrerschein from the words of the goal.
`kind: "link"` = an official online application with no fillable PDF (meta.json only, `source_url` = the
application): `GET /api/forms/<id>` adds `kind`, `apply_url`, `source_domain` (additive; sensitive fields are left
out, they are typed into the official site), `FormPreview.documents[]` gets `kind: "link"`, `apply_url` and
`summary` (the answers as copyable text, never sensitive values; `pdf_url` empty), `/pdf` answers 404. The UI shows
"Official application: <title> ↗ (online, on <domain>)" with a Copy button and skips the secure step.
Rule language additions: `household.N.*` (other household members: partner, then children), `eg_months.N` /
`p2_eg_months.N` (Elterngeld months), `children.N.surname`, `when: {key: {"not": [...]}}`, transforms
`street_only`, `house_no`, `income_de`, `eur`, `dmy`, `marital_num`, `sex_num`. meta `fill: "widgets"` fills widget
by widget (forms whose widgets are missing from the /Fields tree); meta `also: [...]` adds a second document
(Rundfunkbeitrag Anmeldung + Befreiung).

## Privacy rules (enforced in code and tests)
1. Form fields with `sensitive: true` (`id_number`, `religion`, and later tax ID and IBAN) are
   rejected by `/form` and are never written into any official PDF (the user writes them by hand). They are accepted only by `/secure-fields` with a Verify token, and they are
   never passed to `gemini.*`.
2. Phone numbers and sensitive values are never logged.
2a. Snap a letter: the image is never stored (no ClickHouse, store, disk or log; processed in memory and dropped
   after the Gemini call). Users black out ID / tax / bank numbers in the browser before upload. Every text Gemini
   returns is masked (IBAN, Steuer-ID, passport/ID, social insurance, 10+ digit numbers, the reference number keeps its
   last 3 characters) before it is stored or shown (`tests/test_letters.py`).
3. Validation errors (422) never echo submitted values. `MissingKey` becomes 503 everywhere.
4. `/form` and `/pdf` endpoints require a Verify token once a phone is bound to the case. Before a phone is bound, they only require the unguessable `case_id`.
5. Every external call has a timeout (`HTTP_TIMEOUT_S`, default 15 s) and a clear error. The live
   demo must not hang.

## Deployment
- **Public URL:** https://35-234-86-120.sslip.io. Caddy on the VM sends `/admin*` to the admin dashboard
  (`admin/`), `/brain*` and `/team*` to private team tools (not part of this repo), answers `/health` itself, and proxies everything else to the app on
  `localhost:8000` (blue) / `localhost:8001` (green) with `lb_policy first` and an active health check on
  `/api/ready`. Caddy also sets HSTS, `nosniff`, Referrer-Policy and a CSP (`script-src 'self'`: no inline
  scripts in `web/`), compresses responses (zstd/gzip; not `/api/ask/stream`), and caches assets requested as
  `name?v=<hash>` for a year (the HTML is served with these hashed URLs by `app/main.py`).
- **How to deploy (zero downtime):** automation on the VM runs `scripts/deploy.sh` on every new `main`
  (a teammate can also deploy, restart or roll back from the admin dashboard; both share `/srv/bbh/deploy.lock`). Blue/green: build the
  image, start `app-green` on :8001, wait for `/api/ready`, smoke test (`POST /api/ask` with the demo question must
  return ≥ 3 sourced steps). On failure green is removed, the old image tag restored, blue keeps serving and the
  script exits 1 (a fix ticket is opened). On success blue drains (`/api/ready` → 409, Caddy moves traffic to green),
  waits until its open answer streams are done (`open_streams` in `/api/ready`, max 60 s), stops gracefully, is
  recreated with the new image, and green is drained the same way and removed. At rest the live container is
  always `app` on :8000.
- **Redis** (compose service `redis`, not published, no persistence, 256 MB LRU): shared answer cache, Tavily page
  cache (24 h), map_fields cache, rate limits (per IP + global), request coalescing locks, the reminder lock and
  metrics, for all workers and both containers, so caches survive deploys. If it is down the app logs a warning
  and uses a per-container SQLite store on `/tmp` (`app/store.py`); nothing fails.
- **Scale (see `/srv/bbh/SCALE_REPORT.md` on the VM, `loadtest/`):** answers run on a bounded pool per worker
  (`ASK_THREADS`); Gemini/Tavily calls go through `app/providers.py` (semaphore per provider and worker, circuit breaker:
  5 failures in 30 s → 60 s on the fallback path, daily caps → cached / hand-checked pages); identical
  questions asked at the same time share one Gemini/Tavily run (`app/singleflight.py`). Background jobs (SMS
  reminders) run once across all workers and containers via a Redis lock with TTL.
- **Container:** `Dockerfile`, python:3.12-slim, non-root, `uvicorn app.main:app --port 8000` with 5 workers
  (`WEB_CONCURRENCY`), `mem_limit: 1g`, graceful shutdown.
- **Env:** compose reads `env_file: /etc/bbh/app.env` (optional) on the VM.
- **Who can deploy:** the merge automation and the admin dashboard (`/admin`, `ADMIN_TOKEN`). Nobody deploys by hand
  on the shell. Keys are changed in the admin dashboard (status only, never values).
- **Local:** `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/uvicorn app.main:app --reload --port 8000`
- **Checks:** `./scripts/check.sh` runs ruff and pytest.

## Admin dashboard (`admin/`, lane:head)
A separate small service (Python stdlib only, no app imports): `admin/server.py` + `admin/index.html` +
`admin/admin.js`. It runs **on the VM host**, not in the app container, because it needs host access (docker,
`scripts/deploy.sh`, `/etc/bbh/app.env`, the live settings file). systemd unit `admin/bbh-admin.service` runs it
from the deploy checkout (`/srv/bbh/deploy`) on `127.0.0.1:8092`; Caddy routes `https://<host>/admin*` to it. It
restarts itself when a deploy changes `admin/server.py` (only while no admin action runs).

- **Login**: `ADMIN_TOKEN` (env, else `/etc/bbh/app.env`; min. 16 chars; missing = login disabled), compared with
  `hmac.compare_digest`. `POST /admin/api/login {token, name}` sets an httpOnly, Secure, SameSite=Strict session
  cookie (12 h, Path=/admin); scripts may send `Authorization: Bearer <ADMIN_TOKEN>`. 10 failed logins per IP in
  10 min → 429. Everything under `/admin/api/*` except login is 401 without auth.
- **Changes** are `POST` with a JSON body only (415 otherwise: no cross-site form posts), validated, written
  atomically, and appended to the audit log `/srv/bbh/admin_audit.jsonl` (time, login name, action, old→new; never
  secret values). Strict CSP (`script-src 'self'`, no inline handlers), `frame-ancestors 'none'`, `no-store`.
- **Sections / endpoints** (`GET` read, `POST` change; `case-types`: see "Case types" above):
  `overview` (health, integration modes, deployed sha vs origin/main, containers, Redis, metrics, funnel),
  `config` (the **live settings file** `/srv/bbh/appconfig/settings.json`, mounted read-only into both app
  containers at `/srv/app/config/settings.json` and read by `app/live_config.py` at most every 10 s; keys:
  `official_domains`, `web_fallback`, `min_official`, `flags.*`, `languages`, `limits.{rate_per_min, rate_per_day,
  max_message_chars, ask_budget_s}`, `models.{answer, understand}`, `cache.answer_ttl_s`,
  `content.{maintenance, maintenance_message, announcement}`), `keys` (names + set/missing + integration mode,
  never values; set/replace/remove → atomic write with backup, then a blue/green restart), `action` (deploy
  origin/main, roll back to `bureaucat:previous`, restart = `SKIP_BUILD=1 scripts/deploy.sh`, clear the answer
  cache, e2e smoke check, warm the demo questions), `job` (live log of the running action), `logs` (last 200 app
  log lines, redacted), `content` (official form library, cached answer count), `audit`.
- **Deploy lock**: deploy / rollback / restart hold the flock `/srv/bbh/deploy.lock`; anything else that deploys on
  the VM takes the same lock, so two deploys never overlap. A deploy writes `/srv/bbh/deployed_sha`.

## Case types (`app/case_types.py`, lane:head; admin section "Case types")
The request types BureauCat recognises are configuration, not code. Stored in the live settings file under
`case_types` (a list); no key / not a list / empty / only broken entries = the built-in `DEFAULTS` (today's behaviour
plus the common types: anmeldung, abmeldung, residence_permit, kindergeld, elterngeld, wohngeld, buergergeld,
tax_id_elster, gewerbe, health_insurance, bank_account, rundfunkbeitrag, driving_licence). The module is stdlib only:
the admin service imports it for strict validation (`validate_all`, readable messages), the app reads it leniently
through `live_config.case_types()` (cached with the settings file; a broken entry is dropped, unknown form ids and
domains off the allowlist are ignored, a deleted built-in comes back from the defaults).
- **Fields**: `id` (slug; not other/out_of_scope), `enabled`, `names` {en required, de/uk/ar/ru/tr/es/fr optional},
  `description` + 2–5 `examples` (recognition), `form_ids` (null = automatic, else library ids; `[]` = no form),
  `search_queries` (German, `{city}`), `preferred_domains` (must be on the official allowlist), `must_include`
  (keywords, `a|b` alternatives), `clarify_questions` (0–3 {id, question, 2–5 options}), `checklist_notes`,
  `needs_registration` / `needs_city` (true/false/"auto" = Gemini + the existing guards), `quick_start`
  {enabled, label, prompt per language}.
- **Engine**: understand's `service` enum = enabled ids + other + out_of_scope, descriptions/examples in the prompt.
  `Situation.case_type` (additive field) carries the id. The four legacy ids stay `Situation.service`; every other
  type is answered as service `other`, so all guards (NATIONWIDE/LOCAL, NO_REGISTRATION, leaving Germany,
  postcheck) still apply on top of the type. The type adds: its first search query after understand's own ones (last of max 3)
  (single-part goals; multi-part goals keep understand's queries), its preferred domains, its form list
  (`agent.determine_form_id`: the automatic choice if it is in the list, so city Anmeldung forms still win, else the
  first listed form valid in the city), its needs_registration/needs_city, notes + must-include lines for the writer
  and one rewrite when a must-include keyword is missing. `/api/clarify`: when some enabled type has questions,
  understand runs in parallel with the generic Gemini clarify; a recognised type with questions wins (English only,
  other languages get the localised generic questions). A switched-off type = "other" (also in the keyword fallback).
- **Cache keys**: unchanged while the types are the defaults; an edited configuration adds a fingerprint to the
  exact-message key, and a non-legacy or edited type adds `ct=<id>:<hash>` to the situation key.
- **Admin**: `GET /admin/api/case-types` (types, defaults, form library, allowlist), `POST /admin/api/case-types
  {case_types[, dry_run]}` (validate; save = atomic write of only that key + audit `case_types: +kita; residence_permit:
  search_queries`), `POST /admin/api/case-types/test {message[, case_types]}` → app
  `POST /api/admin/case-types/test` (header `Authorization: Bearer <ADMIN_TOKEN>`, 401 otherwise): understand +
  clarify, returns the chosen type, service, city, language and the follow-up questions; no case is created.
  Saving App config keeps `case_types` (and vice versa).

## Environment variables
See `.env.example`. Real values live only in `/etc/bbh/app.env` on the VM and in each tool's secret store.

| Var | Used by | Required for |
|---|---|---|
| `GEMINI_API_KEY` | gemini.py | live understanding/checklist (already on the VM) |
| `TAVILY_API_KEY` | tavily.py | live official-source search |
| `VONAGE_API_KEY`, `VONAGE_API_SECRET` | vonage.py | Verify + SMS |
| `VONAGE_APPLICATION_ID`, `VONAGE_PRIVATE_KEY_PATH` | vonage.py | only if we use JWT auth (Messages/Voice) |
| `VONAGE_SMS_FROM` | vonage.py | sender name for SMS (default `BureauCat`) |
| `VONAGE_PRIVATE_KEY_B64`, `VONAGE_VOICE_FROM` | vonage_voice.py | "Call the Amt": Application private key (base64 PEM) and the owned voice number (caller id) |
| `CALL_ALLOWED_NUMBERS` | call_policy.py | comma-separated E.164 numbers that may be called (editable in /admin → Keys); empty = no calls |
| `CALL_DEBUG` | calls.py | `1` = timing trace of the phone bridge on stdout (no text, no numbers) |
| `CLICKHOUSE_HOST`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` | clickhouse.py | persistent cases + reminders |
| `APP_SECRET` | auth.py | signing case tokens. If unset, a random value is used and tokens die on restart |
| `PUBLIC_BASE_URL` | SMS links | `https://35-234-86-120.sslip.io` |
| `AMTSHELFER_ALLOW_STUBS` | config.py | `1` (default) = stubs on a missing key; `0` = fail loudly |
| `HTTP_TIMEOUT_S` | all integrations | default 15 |
| `GRADIUM_API_KEY` | stretch voice | |
| `GEMINI_UNDERSTAND_MODEL` | gemini.py | model for `understand` (default `gemini-3.5-flash-lite`) |
| `RATE_LIMIT_PER_MIN`, `RATE_LIMIT_PER_DAY`, `RATE_LIMIT_ENABLED` | guard.py | per-IP limit on `/api/ask*` (30, 300, `1`) |
| `AGENT_CACHE_TTL_S`, `AGENT_SITUATION_CACHE_TTL_S` | agent.py | exact-message cache (24 h), situation cache (6 h) |
| `WEB_CONCURRENCY` | Dockerfile | uvicorn worker processes (5) |
| `REMINDERS_ENABLED` | main.py | `0` on the temporary green container: SMS reminders go out once |
| `REDIS_URL` | store.py | shared store (`redis://redis:6379/0` in compose); unset = per-container SQLite |
| `GLOBAL_RATE_LIMIT_PER_MIN` | guard.py | all clients together on `/api/ask*` (600) |
| `LOADTEST_TOKEN` | guard.py | optional: load tests through Caddy are limited per `X-Loadtest-Client` |
| `ASK_MAX_CHARS` | safety.py | max question length (1000) |
| `ASK_THREADS`, `SYNC_THREADS` | api.py, main.py | answer pool (32) and sync-endpoint pool (100) per worker |
| `GEMINI_MAX_CONCURRENT`, `TAVILY_MAX_CONCURRENT` | providers.py | concurrent calls per worker (8, 3) |
| `GEMINI_DAILY_CAP`, `TAVILY_DAILY_CAP` | providers.py | live calls per day before falling back (5000, 300) |
| `BREAKER_FAILURES`, `BREAKER_WINDOW_S`, `BREAKER_OPEN_S` | providers.py | circuit breaker (5, 30, 60) |
| `TAVILY_CACHE_TTL_S`, `AGENT_COALESCE_WAIT_S` | tavily.py, agent.py | page cache (24 h), max wait for an identical in-flight question (40 s) |
| `CLICKHOUSE_TIMEOUT_S` | clickhouse.py | read timeout (8 s, connect 3 s) |
