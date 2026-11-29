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

## 14:45 — ClickHouse: one JSON row per case version, failures are 502 (#22)
`cases` is a ReplacingMergeTree keyed by `case_id`, versioned by `updated_at` (DateTime64(3), so
two updates in the same second still order correctly), read with `FINAL` and
`select_sequential_consistency=1` (read-your-writes on ClickHouse Cloud). The whole case is a
JSON string in `data`. Reminders are also written to `reminders` for the worker. If ClickHouse
fails we raise `IntegrationError` (HTTP 502) instead of falling back to memory: mixing stores
would make a case vanish mid-flow. Errors never include row data.

## 2026-11-28 — Voice endpoints answer 503 while Gradium is a stub (#21)
Why: no silent mocks. `POST /api/voice/stt` (raw audio body → `{text}`) and `POST /api/voice/tts` (`{text}` → audio/wav) return 503 while Gradium is a stub, instead of a canned transcript. The read-aloud button then falls back to the browser's `speechSynthesis` (not Gradium, not counted as partner tech). `/api/health` is unchanged (no `gradium` key) to avoid a silent contract change; adding it and listing the voice endpoints in ARCHITECTURE.md is a separate contract PR.

## 2026-11-28 — Expected 503s logged at warning severity instead of error (#189)
Why: `log_errors` middleware logged all status >= 500 as `level: "error"`, triggering production alerts on expected 503s from unimplemented stretch integrations (Gradium voice STT/TTS) and missing optional keys (`MissingKey`). Expected 503s are now logged at `level: "warning"` with their integration name (`gradium`), while unexpected 5xx failures continue to log at `level: "error"`. The HTTP 503 contract with `web/voice.js` is preserved.

## 2026-11-28 #35 Container runs with a read-only root filesystem
The app container is read-only except a 64 MB tmpfs at `/tmp` (`HOME` and `TMPDIR` point there).
Any new code that writes files (caches, generated PDFs, uploads) must write to `/tmp` or stay in
memory, otherwise it fails in production with "Read-only file system". `.dockerignore` keeps
tests, docs, ops, fixtures, scripts and all `*.md` out of the image.

## #27 — Source-check test checks reachability per URL
Why: some official hosts (`www.gesetze-im-internet.de`) time out from the VM/CI. Per #49 ("decide in code"),
the HTTP-200 check tries each URL separately: any `httpx.HTTPError` marks only that URL unreachable
(with a warning naming it), every reached URL must answer 200, and the test skips only if no URL at all
is reachable. Domain and `as_of` checks are a separate offline test that always runs. `service.berlin.de`
is reachable, so the 200 check really runs in practice. Swapping the BMG §17 source for a
service.berlin.de page is a lane:core content choice, not done here.

## 2026-11-28 #80 Follow-up answers keep the #79 contract
Follow-up answers keep the #79 contract (`answer` + `new_checklist_items`). Official-source citations are appended to `answer` as a "Sources:" list instead of a new `sources` field (adding a field would be a contract change = its own PR). `new_checklist_items` is empty for now.

## 2026-11-28 #40 Aikido infra findings: #90 accepted for now, workflow pins listed
Aikido's first scan raised one infra finding: #90 "3rd party GitHub Actions should be pinned"
(`claude.yml`, `ci.yml`, `needs-human-notify.yml`). Accepted, not fixed here: the brain's token
cannot edit `.github/workflows/` on purpose (#47), so a human with workflow rights applies the pins
later. Pins resolved from the current tags on 2026-11-28 (keep the tag as a comment):
- `actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4` (claude.yml, ci.yml, needs-human-notify.yml)
- `actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020 # v4` (ci.yml)
- `actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5` (ci.yml)
- `anthropics/claude-code-action@4411a9e9b0283becf4b924f7bce360fd7756c78c # v1` (claude.yml)
Aikido raised no finding for the Dockerfile or docker-compose.yml (hardened in #35). The base image
stays `python:3.12-slim` without a digest: every deploy rebuilds and picks up Debian/Python security
patches, and nobody runs Dependabot to bump a digest during the hackathon. If Aikido flags it later,
pin to `python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`
(index digest on 2026-11-28).

## 2026-11-28 #94 Rebase of demo-path PRs: the wizard wins, both PDF views stay
- #53 vs #86: the step-by-step wizard stays. "Fill demo case" now fills `state.formValues` for every
  section and redraws the current one (it no longer only fills inputs that are visible).
- #52 vs #16: the split view's PDF iframe is added, and the token-protected "Open PDF in new tab" link stays. Once
  verified, the iframe loads the PDF via a Bearer fetch (blob URL) so it doesn't show a 401.
- `tests/test_checklist_urls.py`: HTTP 429/503 counts as "not verified" (with a warning), not a failure;
  service.berlin.de rate-limits CI runners and that turned unrelated PRs red.

## #14 "Fill demo case" reads a static copy of the fixture
`web/demo_case.json` is a copy of `fixtures/demo_case.json` (owned by lane:proof), served by the existing static mount. That keeps the button in lane:experience: no new API endpoint, no contract change, and no Dockerfile change (the image only ships `app/` and `web/`). `tests/test_web_demo_case.py` fails if the two copies drift. If you edit the fixture, copy it to `web/` too.

- #124 Dispatcher un-hold rule: every loop, an open non-draft PR labelled `hold` is un-held (labels `hold`, `attempt-1/2`, `needs-human`, `nh:review` removed + one 🤖 comment) when it is MERGEABLE, all checks pass, its newest commit is newer than the newest `hold`/`needs-human` label event, no `nh:*` label other than `nh:review` is on it, no dispatcher task is running on it, that `hold` was added by the dispatcher's own login (`BOT_LOGIN`, else the GH_TOKEN user), and no review requests changes. Caveat: the token currently belongs to a human's account, so holds that human adds by hand look like bot holds; a dedicated bot account token for the dispatcher would tell them apart.

## 2026-11-28 #117 Conversational followups for missing info
`write_checklist` system prompt handles Kindergeld (warns that benefit is paid back only 6 months before the application) and Wohngeld (says she may be eligible, never names an amount). `gemini.answer_followup` prompt updated to ask the user for missing details specific to the service (like twins/children for kindergeld, rent for wohngeld) if they are not present in the situation.

## 2026-11-28 #123 Multi-service chatbot (#106) accepted, below the demo path
#106 (general chatbot: Kindergeld, Wohngeld, other cities, a `data/` folder of city documents) is
accepted because the head owner requested it. Rules:
- It ranks below every `demo-path` issue. Agents pick demo-path work first.
- It must not change the Anmeldung output for the demo sentence in BRIEF step 2 ("I moved from Bonn
  to Berlin. How do I register?"): same checklist and `form_id: "berlin-anmeldung"`.
- Berlin stays the demo city. Other cities get sourced steps and a clear "only the Berlin form is
  supported yet" notice, never the Berlin form (folded from #74 into #116).
- Form ids: `berlin-anmeldung` (unchanged), `kg1`, `wohngeld`.
Backlog: #105 closed as duplicate of #106. Of the two splits, #114–#117 (from #106) are kept, plus
#110, which was already `in-progress`. #111–#113 were folded into #116/#117 and closed. #114 is on hold
(no `agent-ready`) until #110 merges. BRIEF "Out of scope" was updated to match.
## 2026-11-28 #108 /api/ask timeout budget bounded below the 30s UI timeout
To prevent the UI from aborting `/api/ask` after 30s (which hides the fallback checklist from the user), `/api/ask` now enforces a 25s overall time budget. This budget is dynamically shared across both Gemini calls (understanding + writing). If Gemini hangs or uses the whole budget, `gemini.py` aborts early and gracefully returns the deterministic sourced checklist. The UI timeout remains at 30s as a safety net.

## Sat 18:20 — Sources and scope: the "middle way" (decided by Ricards, head)
- Scope: ANY German bureaucracy / official procedure is answered (incl. bank account, insurance). Only non-bureaucracy
  (recipes, jokes, trivia, coding) is refused.
- Sources: government domains from docs/amtshelfer.md are searched FIRST. Only if fewer than 3 official pages exist,
  the open web fills the gap, and those sources are labelled "not an official site" in the UI.
- This overrides the stricter "government domains only / listed topics only" rule in docs/amtshelfer.md. Do not revert.

## 2026-11-28 #240 Switch default Gemini model to gemini-3.5-flash for response time
Switched `MODEL` from `gemini-3.8-flash` to `gemini-3.5-flash` (with `FALLBACK_MODEL = "gemini-3.8-flash"`).
Benchmarking showed a consistent speedup (map_fields latency down from ~9s to ~3s). The fast path for short
follow-up questions in `_call_gemini` routes directly to `MODEL` (`gemini-3.5-flash`).

## 2026-11-28 — Answer speed: thinking off, lite model for understand, streamed NDJSON checklist (perf)
Measured on the live app (p50 over 5 new questions): full answer 17.9 s before. Gemini "thinking" was most of it:
`understand` takes 4.3 s on gemini-3.5-flash with thinking and 0.6 s on gemini-3.5-flash-lite with
`thinkingLevel: minimal`; the checklist call uses gemini-3.5-flash with `thinkingBudget: 0` (per-model config in
`gemini.THINKING`, because 3.5-flash-lite rejects `thinkingBudget: 0` and 3.8-flash rejects `minimal`; a 400 about
thinking retries without it). `/api/ask/stream` streams the checklist: `streamGenerateContent` (SSE) with the model
writing one JSON object per line (NDJSON) and the summary last; each sourced item is sent as an `item` event and
rendered at once. The `result` event stays authoritative. `/api/ask` keeps the single JSON-schema response.
Without thinking the model wrote shorter lists (2 steps), so the prompt asks for "usually 3 to 6 steps ... as far
as the pages support it". All rules stay in code: unsourced items dropped, deadlines computed, out_of_scope.
Pages: at most 4 per prompt, each trimmed to its ~1500 most relevant characters (sentences ranked by query terms).

## 2026-11-28 — Speculative search, deferred case write, broader cache (perf)
Tavily searches start from the raw message (keyword service guess + city guess) in parallel with `understand` and
are reused when the understood query is the same; otherwise the refined search runs. The ClickHouse case write
runs after the answer is sent (case id generated in code; case endpoints wait up to ~5 s for a case still being
written). Answer cache: exact message (24 h, any message ≤ 500 chars, before `understand`) plus situation
`(service, city, origin de/eu/non_eu, people, language[, topic for "other"])` for 6 h after `understand`; the
summary prompt avoids user-specific details so a cached answer fits the same situation. Both caches are shared
by all workers of a container through SQLite on `/tmp` (`app/store.py`); only live, non-fallback answers are cached.

## 2026-11-28 — Production hardening: 3 workers, rate limit, body cap (infra)
uvicorn runs 3 workers (`WEB_CONCURRENCY`), container `mem_limit: 1g`, graceful shutdown 50 s. Only one worker
sends SMS reminders (file lock). `/api/ask` and `/api/ask/stream` are limited per client IP (10/min, 100/day,
friendly 429 with `Retry-After`; counters in the shared SQLite store, so per container) and bodies over 16 KB get
413. Client IP = last `X-Forwarded-For` entry when the peer is private (Caddy is the only way in; it overwrites
the header); internal requests without it (deploy smoke test) are not limited.

## 2026-11-28 — Blue/green deploys with Caddy `lb_policy first` (infra)
`scripts/deploy.sh` never stops the live container before a smoke-tested replacement serves: green (:8001)
starts with the new image and must pass `/api/ready` + the demo-question smoke test; then blue (:8000) drains
via `/api/ready` → 409 (a 4xx on purpose, so the brain's log watcher does not ticket it), is recreated, and green
is removed. Caddy (`/etc/caddy/Caddyfile`, VM-only) proxies to both with active health checks every 2 s. Live
ends on :8000 at rest because the brain's error watcher reads the container publishing port 8000.
Rejected: switching the Caddy upstream by rewriting the Caddyfile on every deploy (needs root, more moving parts).
Measured with a load test against a test Caddy during a deploy: 0 failed health checks out of ~1,400 and
0 failed streamed answers caused by the switch.

## 2026-11-28 — Official form library: real government PDFs, originals untouched, sensitive fields blank (forms)
- The app fills the real official PDFs (`app/forms/library/`, 11 forms from berlin.de, dortmund.de, karlsruhe.de,
  frankfurt.de, hamburg.de, bonn.de, stadt-koeln.de) instead of generated forms. The generated Berlin template and
  `berlin_anmeldung.json` are gone; `berlin-anmeldung` keeps its id and its field keys.
- Originals are byte-identical to the download (sha256 in `meta.json`, verified before every fill; mismatch = 503,
  never a fill of a modified file). Fill output is a new, still-editable PDF (AcroForm kept, `NeedAppearances` set,
  not flattened; encrypted originals are written out unencrypted so any viewer can edit them). Display-only tweaks
  (smaller font / multiline for too-small official fields) are applied to the output, never to the original.
- Sensitive canonical fields (`id_number`, `religion`, `p2_religion`) are never pre-filled into any PDF and never
  sent to the LLM; the user writes them by hand. The signature and "Ort, Datum" fields stay blank.
- Mappings: Gemini proposed them once offline (`scripts/forms/propose_mapping.py`, with numbered page images); every
  rule was then reviewed by hand against field rects/tooltips and rendered fills. Only reviewed `mapping.json` is
  committed; `mapping.proposed.json` is git-ignored.
- Flat PDFs (Bonn, Köln) get a text overlay drawn with fpdf2 (already a dependency) instead of adding reportlab.
- Cities without their own registration form never get another city's form: Bonn/Köln get their landlord
  confirmation, Hamburg its multi-flat Beiblatt, each with a note to pick up the registration form at the Bürgeramt;
  other cities (e.g. München) get that note plus the city's official domain. This replaces the #123 notice
  "Only the Berlin form is supported yet". The landlord confirmation of the same city is offered as a second
  document ("for your landlord"); the Beiblatt when a previous flat is kept.
- `cryptography` added to requirements: pypdf needs it to open the AES-encrypted Frankfurt and Hamburg forms.
- Provenance: 9 files re-downloaded from the official URL on 2026-11-28 with identical sha256. Frankfurt's host
  answered 403 to automated downloads (not re-verified); Köln offers only an online form, our PDF is a print of it
  (`source_verified: false` in both meta.json files).

## Sat 20:30 — Main page = goal prompt → path map → workspace pane (design 3a)
Why: the old page showed all five steps at once. The redesign (handoff "3a") maps the steps as a graph and opens
one step at a time in a side pane. Code: `web/path.js` + `web/path.css`; `app.js` keeps the shared helpers + case page.
- The map is built in the browser from the existing `/api/ask` checklist (`buildSteps` in path.js: keyword-typed
  nodes, plus our own form → secure → review steps before the first appointment). No contract change. Better:
  the agent returns typed steps `{id, type, title, subtitle, dependsOn[]}`; that is its own contract PR.
- Step completion is kept per browser tab (sessionStorage `bureaucat:case`, like the unlock token), so no personal data
  stays on a shared laptop; the case page shows it when opened from the same tab. Form values still go to the server.
- Left out on purpose (no data behind them, would be invented): appointment slot list, drafted landlord letter,
  ID expiry check, "what it unlocks" list, add-to-calendar.
- Fonts from Google Fonts (Source Serif 4, Geist, Geist Mono), with system fallbacks.
Rejected: a frontend framework (no build step, see 14:30).
## 2026-11-28 — Redis as the shared store; single-flight; one reminder sender (scale)
A `redis` compose service (redis:7.4-alpine, no persistence, 256 MB `allkeys-lru`, not published, non-root,
read-only) holds the answer/situation caches, the Tavily page cache (24 h, was per process and per day), a
map_fields cache (1 h), rate-limit counters, single-flight locks, the reminder lock and metrics, for all workers
and both blue/green containers. Before, every deploy (several per hour today) emptied the caches. `app/store.py`
keeps its API and falls back to the per-container SQLite store when Redis is unreachable (warning, retry after
15 s). Identical questions (exact message, then the same situation after `understand`) and identical Tavily
searches asked at the same time share one run (`app/singleflight.py`); waiters get a `queue` step and the
leader's cached answer, and compute themselves if the leader produced nothing cacheable. SMS reminders: one
sender across all workers and containers via a store lock with a 150 s TTL renewed before every pass (replaces
the per-container file lock). Added dependency: `redis` (redis-py). Rejected: a separate `worker` service
(one more container to deploy and watch for one loop).

## 2026-11-28 — Backpressure, circuit breakers, daily caps, metrics (scale)
Every pooled client (Gemini, Tavily, ClickHouse) is wrapped by `app/providers.InstrumentedClient`: semaphore per
provider and worker (Gemini 12, Tavily 4; a waiting request is told "high demand, about N s"), circuit breaker
for Gemini/Tavily (5 failures = 5xx/429/network in 30 s → 60 s of skipped calls, shared via the store), daily caps
(Tavily 300 calls/day for the ~1000/month free tier, Gemini 5000), and latency/error/token metrics. A skipped call
raises `ProviderSkipped` (an `httpx.TransportError`) so each integration's existing fallback runs unchanged
(regex parser, deterministic checklist, hand-checked pages). `/api/ask/stream` is async: the agent runs on a
bounded pool per worker (`ASK_THREADS`, now 32) and events go through an `asyncio.Queue`, so an open stream no longer
holds one of Starlette's 40 sync threads. ClickHouse: `async_insert=1`; new cases with
`wait_for_async_insert=0` (the case endpoints already retry a missing case, now up to 12 s), updates with
`wait_for_async_insert=1` because the next read-modify-write must see them; 8 s read / 3 s connect timeouts.
`/api/metrics` (Prometheus) and `/api/metrics/summary` (JSON for the brain) aggregate through Redis.
Questions > 1000 chars → 413; a narrow prompt-injection pattern list answers without any provider call;
global limit 600 asks/min on top of the per-IP limit. Deploys wait for open streams (max 60 s) before
stopping a draining container.

## 2026-11-28 — 5 workers, PDF cache, empty prefill cached (scale)
Load test at 100 users: the app container ran at ~230 % CPU with 3 workers (one GIL each); filling an official
PDF costs ~0.2 s CPU (pypdf parse + clone) and the UI asks for the same PDF several times per case. Now
`WEB_CONCURRENCY=5` (~90 MB each, `mem_limit` stays 1g; provider semaphores per worker lowered to Gemini 8,
Tavily 3; answer pool 32), filled PDFs are cached for 5 min in the store by (form id, values) hash (sensitive
fields are never in them), and an empty `map_fields` result is cached for 10 min (before, every repeat of a
question without personal details cost one Gemini call: ~500 of 700 Gemini calls in one load test).

## 2026-11-28 — Per-IP limit 30/min, 300/day (was 10/100) (scale)
At a live demo the audience shares one venue Wi-Fi, i.e. one public IP: 10 questions a minute for everyone
together would turn most of them away. Abuse is now also capped by the global limit (600 asks/min across all
clients, Redis), the answer cache + coalescing (repeats cost nothing) and the providers' daily caps and circuit
breakers, so the per-IP limit can be looser. Still env-configurable (`RATE_LIMIT_PER_MIN`, `RATE_LIMIT_PER_DAY`).

## 2026-11-28 — Live config file + feature flags (admin dashboard)
The team changes app behaviour from the admin dashboard (`/team/admin`) without a redeploy. One JSON file on the
VM (`/srv/bbh/appconfig/settings.json`, mounted read-only into the containers) holds sources, feature flags
(clarify, voice, language picker + enabled languages, form filling, SMS verify), limits, Gemini models, answer
cache TTL, maintenance mode and an announcement banner. `app/live_config.py` re-reads it at most every 10 s; a
missing or broken file, or any invalid value, falls back to today's defaults (env vars), so the file can never take
the app down. Every flag defaults to on. Models are restricted to a known list. The UI reads the public subset via
`GET /api/config` (no secrets). Flag-off and maintenance responses are 503 with `X-Planned-Unavailable: 1` and are
logged as info with a `planned-unavailable` marker, so the brain's error watcher does not open bug tickets for them.

## 2026-11-29 — "Do it directly": direct actions per city, verified against the official page
Each step used to link only to a general official page. `GET /api/actions?city=&service=` (lazy, after the map
is shown, never inside `/api/ask`) finds the booking page, online service, account step (BundID/Servicekonto),
office phone, address and opening hours: 2 Tavily searches on the city's official domains → Tavily Extract of the
top 3 pages → Gemini proposes candidates → **code keeps only what is provably on the page** (URL host on the
allowlist and a link on that page, or the page itself; phone/address/hours as exact strings). Shared per
city + service (no personal data), cached 24 h (failures 15 min), ~3 Tavily credits per new lookup, max 60 new
lookups/day. Only `anmeldung` and `wohngeld` are looked up. Nothing is booked or submitted; forms stay PDFs.
Berlin (the demo city) always uses the hand-checked set (`stub_data.BERLIN_ACTIONS`: online Anmeldung, BundID,
booking page, 115 and its hours), live or stub, so the demo is stable and costs no credits; other cities are
looked up live (stub mode: `[]`).
Live-config flag `direct_actions` (default on) turns it off without a deploy.
`serviceportal.gemeinsamonline.de` (Dataport's "Gemeinsam Online" portal, linked as "Jetzt online erledigen" from
service.berlin.de for the online Anmeldung), `wohnsitzanmeldung.gov.de` / `wohnsitzanmeldung.de` (the Federal
Ministry of the Interior's electronic residence registration, linked from Köln/Leipzig/Stuttgart) and
`service-bw.de` (Baden-Württemberg's state service portal) are added to the official-domain allowlist after review.

## 2026-11-29 — Several cases per person ("My cases"): owner tokens + account sessions
The header said "My case" and "Start over" destroyed the only case. Now a person keeps several cases and switches.
Ownership without an account = an **owner token** handed to the creating browser with the answer (domain-separated
HMAC, 180 days), kept with the case id in `localStorage` (not only the tab), so My cases works across tabs on that
device. It is deliberately weaker than the SMS token: it lists, reopens (map, progress, form values, chat) and deletes
an unbound case, but never unlocks secure fields or the case page, and once a phone is bound it no longer reopens or
deletes the case. Across devices = the existing account (username + password + SMS code) now issues a stateless
**account session**; cases are attached via `case.account` (on account creation/login at Verify, new cases while
logged in, and the device's cases at login). With the session, `GET /cases/{id}/state` hands out an SMS-grade case
token: the login already passed the SMS factor. Progress (`cur/total`) and the goal text are stored with the case
(`PATCH /meta`) so lists elsewhere show "n of m done". Delete is explicit (inline confirm) and writes a tombstone
(ReplacingMergeTree: newest row wins) without any data, phone or reminders. Known limits: sessions are not revocable
server-side before expiry (log out = forget it on the device); listing scans `cases` by `JSONExtractString(data,
'account')` (fine at our size; add a column if accounts grow).

## 2026-11-29 — Federal forms (Kindergeld) and secure values in the official PDF (forms2)
- Kindergeld fills the real Familienkasse forms: KG 1 "Antrag auf Kindergeld" (01.25, Stand September 2025) plus one
  "Anlage Kind" per child, merged into ONE PDF (each child's copy gets uniquely named fields: `...-Kind1`, `-Kind2`).
  Both are byte-identical downloads from arbeitsagentur.de in `app/forms/library/bund/` with `scope: "federal"`:
  any city gets them (`forms.determine_form_id(city, "kindergeld") == "kg1"`). The generated `kg1.json` demo form is
  gone; the form id `kg1` is kept. XFA layers are removed from the filled copy so Adobe shows the AcroForm values.
- Sensitive = tax IDs (applicant, partner, each child), IBAN, ID/passport numbers, religion. Still never sent to the AI
  and never accepted on `/form`. CHANGE: they are no longer always blank in the PDF. Values typed on the SMS-verified
  secure page are validated (11-digit tax ID, IBAN checksum), stored for the case and merged into the official PDF
  server-side at download, only when the request carries the case token. Such PDFs are never put in the PDF cache.
  Mapping rules that use a sensitive key must be marked `"secure": true` with a `label` (the official field shown
  next to the input); a test enforces that AI-fillable rules never reference sensitive keys.
- Responses show saved secure values only masked (`•••• •••• 901`): `secure-fields` returns `masked` + `message`,
  the case page returns `secure_masked`. Empty value = remove.
- No federal Abmeldung form exists (deregistration forms are municipal), so "moving abroad" keeps using the city forms.

## 2026-11-29 — "Tell it once": the profile is derived from the person's cases, not a second store (once)
- One profile per person = the merge of the form values of every case the caller proves is theirs (account session
  or this browser's case tokens). No new table and no copy: filling any form updates its case and so the profile;
  deleting a case removes its answers; access rules are exactly those of My cases. Precedence: the case's own value >
  newest form save (`form_at`, set by `POST /form`) > older cases > derived values (new address of a move becomes
  the current address of later applications). A case's own answer is never overwritten.
- Sensitive values (tax IDs, IBAN, ID numbers, religion) are never profile values. In the packet they are merged
  server-side from cases opened with full access (SMS token or owning account) only, like `/pdf`.
- The packet ("Download everything") is built in memory per request (no disk, no shared cache, `no-store`). Its
  "What to bring" sheet uses only already known "Do it directly" links (hand-checked set or the 24 h cache): a
  download never spends Tavily credits. DejaVu fonts (Dockerfile) so the sheets print every UI language.
- Kill switch: live flag `tell_it_once` (admin dashboard). Off = no prefill, no packet; forms work as before.
## 2026-11-29 — Snap a letter: image never stored, redaction on the device, deadlines computed in code
- **Privacy (hard rule).** Before upload the user blacks out areas on a canvas; the boxes are painted into the pixels
  and only that re-encoded JPEG (≤1600 px, q 0.8) is sent, so covered parts never leave the device. The server
  processes the image in memory only: never written to ClickHouse, the store, disk or a log, and the reference is
  dropped right after the Gemini call. Only the extracted, masked fields are kept (`case.letters`).
- **PDFs** are sent to Gemini as PDF (`inline_data application/pdf`), not rendered in the browser: a client PDF
  renderer (pdf.js) would be a new ~1 MB dependency. PDFs therefore cannot be redacted on the device; the dialog says
  so and requires an explicit "send anyway" tick, and recommends a photo/screenshot for full privacy.
- **Masking server-side** of everything Gemini returns (IBAN, Steuer-ID, passport/ID-card, Rentenversicherungs-Nr.,
  any 10+ digit number; the reference number keeps its last 3 characters, wherever Gemini repeats it).
- **Deadlines** are never taken from the model when the letter only gives a period: Gemini returns the period
  (amount, unit, start, quote) and `compute_deadline` adds it. Bekanntgabefiktion = **4 days** after posting
  (§ 41 Abs. 2 VwVfG, § 37 Abs. 2 SGB X, § 122 Abs. 2 AO since 1 Jan 2025, checked on gesetze-im-internet.de via
  Tavily; the plan's "+3 days" is the pre-2025 rule), § 188 BGB month ends, then the next working day if the end is a
  weekend or nationwide public holiday (§ 31 Abs. 3 VwVfG / § 26 Abs. 3 SGB X / § 108 Abs. 3 AO). Land holidays are
  ignored on purpose (an earlier date is the safe side). If the letter date is unreadable we count from today.
- **Sources**: the office's page (Tavily `search_official`) and, for computed deadlines, the law's page
  (Tavily on `gesetze-im-internet.de`; if Tavily is late the known official URL of that paragraph is used). Nothing
  is invented: no office page found = no office link.
- **Map**: a letter is a branch from the goal (`kind: "letter"`, never tied to the form chain); a letter outside a case
  creates a case of service `letter`. Progress stays index-based (known limit: a letter added to a case whose later
  steps were already marked done shows those later steps as not done again).
- **SMS**: only to a verified phone (`phone_verified`), confirmation max 3 per case per day, reminders −3 d / −1 d.
- Kill switch: live flag `snap_letter` (admin dashboard), default on.
## 2026-11-29 — Case types are configuration (admin dashboard), legacy ids keep their exact behaviour
- The request types live in the live settings file (`case_types`), edited in the admin dashboard; defaults in code
  (`app/case_types.py`), so a missing or broken config is always the built-in behaviour. One stdlib module is shared by
  the admin service (strict validation) and the app (lenient reading), so both apply the same rules.
- `Situation.service` stays the old enum (API contract, web UI, forms, deadlines, cache keys); a configured type is
  `Situation.case_type`, answered as service `other` plus the type's settings. This keeps every quality guard
  (registration, nationwide topics, leaving Germany, postcheck) in force and the Bonn→Berlin demo byte-for-byte on the
  old path. Legacy cache keys are unchanged while the types are the defaults.
- `needs_registration` / `needs_city` are tri-state (`auto` = Gemini + regex guards, as today); explicit values only
  replace Gemini's guess, they never override the guards (e.g. no registration step for health insurance).
- understand's prompt says a multi-procedure goal (job start, arrival, refugee) is `other` with all parts: with 13
  types listed, the lite model otherwise filed "I start a job in Hamburg" as `anmeldung` and lost tax ID/health
  insurance (quality probe eu_worker).
- A type's curated search query is added after understand's own queries (last slot, not instead of them): those
  finds the city's own page (probe `elterngeld` needs stuttgart.de).
- Configured follow-up questions are English only; for other languages the generic Gemini clarify (localised) runs.


## 2026-11-29 — Land forms, official online applications, no demo forms (forms3)
- Services that differ per Bundesland (Wohngeld, Elterngeld) pick the form of the city's Land via a hand-written
  city → Land table (`app/forms/laender.py`); unknown cities get the federal official page (`wohngeld-bund`,
  `elterngeld-bund`), never another Land's form. City forms win over Land forms, Land forms over federal ones.
- Where no official fillable PDF exists, or the only PDF is flat/outdated (Elterngeld Hessen, Baden-Württemberg,
  Sachsen; Saarland online only), the library holds a `kind: link` entry to the official online application and the
  user gets the answers as copyable text. We never generate a look-alike form; the old Wohngeld demo copy is gone.
- Originals come from the responsible authority's page. Where a Land site blocks automated downloads, the copy of
  the Land capital / a city of that Land is used (noted in `source_note`); form servers that generate the PDF per
  request (Niedersachsen, Thüringen) are stored with the sha256 of our download.
- Mappings for forms without readable field names were proposed by Gemini (`propose_mapping.py`) and every rule was
  reviewed against field positions and a filled render; checkbox labels sit right of the box in the Bund layouts.
- Tests fill one form per identical-mapping family (big PDFs cost ~2 s to clone); the other members are checked
  field by field without filling.


## 2026-11-29 — "Call the Amt for me": AI phone calls (reverses BRIEF's "no Vonage Voice")
Decided by the head. The agent phones an office in German while the user follows a translated live transcript.
**Hard safety rules (enforced in code and tests, `app/call_policy.py`, `tests/test_calls.py`):**
- Calls go ONLY to numbers on the allowlist `CALL_ALLOWED_NUMBERS` (env, comma-separated E.164; a key in /admin →
  Keys). Never a real office or hotline. Empty allowlist = calling disabled. The browser never sends a number: it
  picks an index into the allowlist, shown masked; `vonage_voice.create_call` checks the allowlist again.
- At the start of every call the agent says in German that it is an AI assistant calling on behalf of the user. This
  is a fixed sentence in code (`call_brain.greeting`), not left to the model. The browser shows that a call is live,
  with a timer and a hang-up button.
- Sensitive values (tax ID, passport/ID numbers, IBAN, religion) are NEVER spoken or sent to the AI: only
  whitelisted, non-sensitive case facts (name, goal, city, preferred dates, what is needed, a free note) are used;
  sensitive keys are dropped and sensitive patterns redacted from free text before any prompt (`safe_facts`,
  `redact`). The model is told to answer such questions with "the person brings it themselves".
- Max 4 minutes per call (Vonage `length_timer` + NCCO `limit` 240 s, and our own goodbye at 215 s), max 5 calls per
  hour overall, 3 per hour per IP, one call at a time. No audio is stored; the transcript is stored with the case
  (`case.calls`) like the chat.
- Ship behind the live-config flag `call_amt`, which defaults to OFF (the only default-off flag) and stays off until a
  real end-to-end call has worked.
**Technical choices:**
- Vonage Voice API with an inline NCCO `connect` → our WebSocket (`audio/l16;rate=16000`, 20 ms frames); JWT (RS256)
  from a Vonage Application; the private key is kept base64-encoded in one env line (`VONAGE_PRIVATE_KEY_B64`) so the
  admin's one-line key editor and docker's env_file can hold it. Caller id = a voice number the account already owns
  (`VONAGE_VOICE_FROM`). No spending: no number is rented by the code or by agents.
- Gradium streaming STT and TTS over WebSocket, both `pcm_16000`, so the phone audio is bridged without resampling
  (`call_audio.resample` exists for other formats). End of the clerk's turn = Gradium's VAD inactivity probability
  (2 s horizon) > 0.6 on 2 consecutive 80 ms steps, then an STT `flush` for the last words. If the clerk keeps talking
  while we think (a pause mid-sentence), the reply is dropped and the whole sentence is answered (turn merging).
  Barge-in: 2 recognised words while we speak → Vonage `{"action":"clear"}`.
- Gemini `gemini-3.5-flash-lite` (thinking minimal; fallback 3.5-flash) writes the next sentence AND translates the
  clerk's sentence and ours into the UI language in one JSON call (~0.7 s); the prompt carries a 14-day calendar so
  "nächsten Dienstag" resolves to the right date. Outcome extraction after the call uses 3.5-flash.
- Shared state in the store (Redis): the bridge, the live view (polled every 0.7 s; no SSE, so no Caddy buffering
  issue) and the Vonage webhook can run in different workers/containers. An open call counts as an open stream, so a
  blue/green deploy waits for it (up to 60 s).
- Measured on the VM in a live loopback (real Gradium + Gemini, synthetic clerk voice): first agent audio 1.9–2.6 s
  after the clerk stops speaking (VAD ~0.8–1.1 s, STT flush ~0.3 s, Gemini ~0.6–0.9 s, TTS ~0.2 s).

## 2026-11-29 — Deterministic plan rules after the writer (core)
Live testing (student from Chile, newborn in Bonn, job loss in Cologne, freelance web designer in Hamburg) found
mistakes a prompt note alone did not fix reliably. `app/plan_rules.py` runs after Gemini + postcheck and before the
answer cache: Bürgergeld → Grundsicherungsgeld (since 1 July 2026, arbeitsagentur.de), Arbeitslosengeld before the
Jobcenter, before/after-entry phases and a "find a flat" step for moves from abroad, a "Freiberuf or Gewerbe?" step
for freelancers, health insurance and the tax-ID letter for a newborn. Every added step cites an official page read
on 2026-11-29 (constants `VERIFIED`); no deadline is invented. Case types got translated clarify questions (`i18n`)
so the demo cases ask the same questions every run, and a new `unemployment` type.
Rejected: only adding checklist notes for Gemini (the live runs ignored them often enough to matter in a demo).

## 2026-11-29 — "Call the Amt": first-turn latency fix (first real call: 13.2 s before the first reply)
- Cause (from the real call's per-stage record: VAD 1.2 s, STT 0.3 s, "llm" 9.8 s, "tts" 2.0 s):
  - (1) the turn's Gemini request went through the shared, per-worker Gemini client, whose semaphore (8 slots,
    queueing up to 20 s) answers `/api/ask` too; a QA run was using production at that moment;
  - (2) line hiss above the fixed voice threshold looked like "the clerk keeps talking", so the turn-merging logic
    waited for more speech;
  - (3) the old timing put the merge wait under "tts".
- Fix:
  - the call path has its own Gemini client and threads (`call_brain._client`, `_pool`; calls are max 5/h);
  - every turn is a hedged request: `gemini-3.5-flash-lite`, plus `gemini-3.5-flash` in parallel if no answer after
    1.5 s or on an error, first answer wins, hard budget 6 s;
  - Gemini connections are warmed, the fixed disclosure is pre-synthesised and the opening request is written as
    soon as the call connects (while the clerk says hello);
  - translations never block the call (filled in when they arrive);
  - a per-line noise floor (voice = > 3x the hiss and > VOICE_RMS);
  - merging needs recognised words, or ≥ 0.5 s of voice (Gradium's VAD fires ~0.3 s before the last syllable ends),
    and gives up after 1.2 s without a new word;
  - timing now records `llm`, `merge`, `tts` and `model` separately and logs them per turn (no text, no audio).
  The first turn uses exactly the same VAD/merge rules as later turns; barge-in and all safety rules are unchanged.
