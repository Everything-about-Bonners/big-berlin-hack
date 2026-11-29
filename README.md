# BureauCat: AI Agent for German Bureaucracy

**German bureaucracy made easy. Describe your situation in one sentence. Get a sourced checklist with deadlines and a pre-filled official form to review.**

BureauCat is built for Germany, where there are no state registers to plug into. It works dynamically from public official pages and the user's own words. The agent never submits anything; you sign and submit it yourself. 

Our first slice: the Berlin address registration (Anmeldung).

🌍 **Live Demo:** [https://35-234-86-120.sslip.io](https://35-234-86-120.sslip.io)

---

## 🛑 The Problem

**186,222 people moved to Berlin in 2024.** Every one of them must register within **14 days** of moving in. Registering late is an offence with a fine of up to **€1,000**. 

Currently, Berlin's online Anmeldung requires BundID plus an eID card and does not work with the electronic residence permit (eAT). For many non-EU newcomers, this means navigating official German portals, dealing with a paper form, and often forgetting mandatory documents like the landlord confirmation (*Wohnungsgeberbestätigung*).

## 💡 The Solution

1. **One sentence in:** *"I moved from Bonn to Berlin. How do I register?"*
2. **Sourced checklist out:** Computes deadlines and requirements. Each item links directly to `service.berlin.de` with an "as of" date for full transparency.
3. **Pre-filled official form:** Automatically maps details to the official form structure. 
4. **Lock it down:** Sensitive fields like passport numbers are secured behind Vonage 2FA and never sent to the LLM.

## 🏗️ Architecture

The stack is **FastAPI (Python 3.12)** with a static HTML/JS frontend served by FastAPI. Every partner integration sits behind a modular interface with fallback stubs.

```text
browser (web/) ──/api──▶ app/api.py ──▶ app/agent.py ──▶ integrations/gemini.py  (understand, checklist)
                                   │                └──▶ integrations/tavily.py  (official sources)
                                   ├──▶ app/forms/   (schema, preview, PDF)
                                   ├──▶ integrations/vonage.py   (Verify OTP, SMS)
                                   └──▶ integrations/clickhouse.py (cases, reminders)
```

## 🤝 Partner Tech Used

We integrated multiple partner technologies, each doing real, essential work in the product pipeline:

| Partner | What it does in BureauCat | Where / status |
| :--- | :--- | :--- |
| **Gemini** (Google DeepMind) | Turns the free-text message (any language) into a structured situation. Writes the checklist *only* from retrieved official pages, citing each claim. Maps conversation details to form fields. **Gemini vision ("Snap a letter")** reads a photo or PDF of an official letter (structured JSON: office, type, deadline or period, amount, next steps) so the deadline lands on the user's plan. | `app/integrations/gemini.py` (live REST API with structured JSON output; stub when `GEMINI_API_KEY` is unset) |
| **Tavily** | Searches and extracts strictly **official** sources (e.g., `service.berlin.de`, `gesetze-im-internet.de`). Every checklist item links to the page it came from with an "as of" date. | `app/integrations/tavily.py` (live Search API with `include_domains`; **Extract** API reads the full official page with its links for "Do it directly": booking page, online service, phone, address, opening hours per city, `app/actions.py`; stub when `TAVILY_API_KEY` is unset) |
| **Vonage** | **Verify:** A one-time SMS code unlocks the personal case page for entering sensitive numbers (2FA). **Messages:** Sends SMS reminders (e.g., "3 days left to register", and for a snapped letter "Got it: reply by 12 Dec" plus reminders 3 days and 1 day before the deadline, only to verified phones). | `app/integrations/vonage.py` (stub in the skeleton) |
| **Vonage Voice** | **"Call the Amt for me":** places the outbound phone call to the office (only numbers on the `CALL_ALLOWED_NUMBERS` allowlist) and streams the call audio (16 kHz linear PCM) to our WebSocket bridge via an NCCO `connect`; the agreed appointment is confirmed by Vonage SMS. | `app/integrations/vonage_voice.py`, `app/calls.py` (JWT/Application auth; behind the admin flag `call_amt`, off until a real test call worked) |
| **ClickHouse** | Case store (situations, checklists, form states, secure fields) and the reminder queue that drives SMS notifications, over the HTTP interface. Also provides the anonymised funnel dashboard for the pitch. | `app/integrations/clickhouse.py` (tables `cases` and `reminders`; in-memory stub when `CLICKHOUSE_HOST` is unset) |
| **Aikido** | Security scan of this repository. [Read the scan report](docs/aikido-report.md). | Installed via MCP in `scripts/cloud-setup.sh` |

**Gradium** (voice): voice input (STT) for the situation and read-aloud (TTS) for the checklist (`app/integrations/gradium.py`, REST). **On the phone call** Gradium does the realtime ears and voice: streaming German STT over WebSocket with VAD end-of-turn detection hears the clerk, and streaming German TTS (voice Jule, `pcm_16000`, first audio in ~0.2 s) speaks the agent's sentences straight onto the phone line (`app/integrations/gradium_stream.py`). **Gemini** (fast model, thinking off) writes each next German sentence from the case facts and translates both sides live into the user's language.

## 📄 Official form library: add a city form
The app fills the **real** government PDFs in `app/forms/library/` (Berlin, Dortmund, Karlsruhe, Frankfurt,
Hamburg, Bonn, Köln). To add one (needs `pip install -r requirements-dev.txt`):
1. **Drop** the official PDF, unmodified, as `app/forms/library/<city_key>/<service>/form.pdf`
   (`city_key` = lower-case ASCII, e.g. `muenchen`; service = `anmeldung|wohnungsgeber|beiblatt|abmeldung`).
2. **Meta**: write `meta.json` like the others (source URL on the city's site, `stand` printed on the form,
   `sha256sum form.pdf`, pages, `kind`, `encrypted`).
3. **Scan**: `python scripts/forms/scan.py app/forms/library/<city>/<service>/form.pdf` → `fields.json`
   (flat PDF: printed text boxes for overlay placement).
4. **Propose**: `python scripts/forms/render_review.py <form dir> /tmp/rev` then
   `GEMINI_API_KEY=... python scripts/forms/propose_mapping.py <form dir> --images /tmp/rev`
   → `mapping.proposed.json` (git-ignored).
5. **Review**: check every rule against the tooltips/rects and the numbered page images; write the final
   `mapping.json` (or `overlay.json` for a flat PDF). Never map ID numbers, religion, signature or office fields.
   Run `python scripts/forms/thumbnail.py <form dir>`.
6. **Test**: add the form's expected values to `tests/test_forms_library.py`, run `./scripts/check.sh`, and eyeball
   the fill with `render_review.py <form dir> /tmp/out --filled filled.pdf`.

**Land forms and online applications.** A form that differs per Bundesland goes to
`app/forms/library/land-<code>/<service>/` with `"scope": "land", "land": "Sachsen", "land_key": "sn"` in meta.json
(Wohngeld: all 16 Länder; Elterngeld: all 16). Federal forms (Bürgergeld, BAföG, KiZ, Rundfunkbeitrag) live in
`bund/` with `"scope": "federal"`. If there is no fillable official PDF, add only a `meta.json` with
`"kind": "link"` and the official online application as `source_url`: the app shows the link and the user's
answers as copyable text. Round-3 forms are tested by `tests/test_forms_land.py` (no per-form edits needed).

## 🛠 Admin dashboard
`https://35-234-86-120.sslip.io/admin`: one page (phone or laptop) to run the live product without a redeploy:
health and metrics, feature flags (follow-up questions, voice, languages, PDF form filling, SMS verify), rate
limits, Gemini models, answer cache, maintenance mode and an announcement banner, official sources, API keys
(status only, never values), deploy / rollback / restart / e2e check, redacted logs, the official form library and
an audit log. **Case types** (Anmeldung, Kindergeld, residence permit, Bürgergeld, tax ID / ELSTER, Gewerbe, …) are
defined there too: switch a type on/off, edit its name, example questions, German search queries, preferred official
domains, forms, follow-up questions, must-include steps, notes and intro pill, add/duplicate/delete types, and "Test"
an example question to see which type is chosen. Log in with the admin token (`ADMIN_TOKEN` on the server). Code: `admin/` (standalone stdlib service,
systemd unit `admin/bbh-admin.service`); details in docs/ARCHITECTURE.md "Admin dashboard".

## 🧰 Frameworks & Tools

| Layer | Technology | Use |
| :--- | :--- | :--- |
| Backend | **Python 3.12**, **FastAPI**, Starlette, Uvicorn, Pydantic | REST + server-sent events API, WebSocket phone bridge |
| HTTP client | **httpx** | every partner call, each with a timeout and a stub fallback |
| PDF | **pypdf** (fill official AcroForms), **fpdf2** (overlays, packet sheets), pdfplumber (dev: form scanning) | official form library in `app/forms/` |
| Shared state | **Redis 7** (caches, rate limits, request coalescing, metrics); SQLite fallback | `app/store.py` |
| Security | stdlib `hmac` (signed case tokens), **cryptography** (RS256 JWT for Vonage Voice) | `app/auth.py`, `app/integrations/vonage_voice.py` |
| Frontend | Static HTML, CSS and vanilla JavaScript (no build step), i18n JSON in `web/i18n/` | served by FastAPI from `web/` |
| Admin | Standalone Python stdlib service | `admin/` |
| Ops | Docker, Docker Compose (blue/green), Caddy (TLS reverse proxy), systemd | `Dockerfile`, `docker-compose.yml`, `scripts/deploy.sh` |
| Quality | pytest, ruff, GitHub Actions, Aikido scan, Locust load test | `tests/`, `scripts/check.sh`, `loadtest/` |

## 🚀 Setup & Installation

**Prerequisites:** Python 3.12, `git`. Optional: Docker + Docker Compose.

```bash
# 1. Clone
git clone https://github.com/Everything-about-Bonners/big-berlin-hack.git
cd big-berlin-hack

# 2. Virtual environment + dependencies
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

# 3. (Optional) API keys: copy the template and fill in what you have
cp .env.example .env
set -a; source .env; set +a

# 4. Run
uvicorn app.main:app --port 8000
# open http://localhost:8000  ·  health: http://localhost:8000/api/health
```

**No keys needed to try it.** Every missing key switches only that integration to a labelled stub
(`/api/health` shows `mode: "stub (...)"` per partner), so the whole demo flow runs offline.
Set `AMTSHELFER_ALLOW_STUBS=0` to fail loudly instead (503 naming the missing variable).

| Variable | Enables |
| :--- | :--- |
| `GEMINI_API_KEY` | live understanding, checklist, form mapping, letter reading |
| `TAVILY_API_KEY` | live official-source search and extract |
| `VONAGE_API_KEY`, `VONAGE_API_SECRET` | SMS 2FA (Verify) and reminder SMS |
| `VONAGE_APPLICATION_ID`, `VONAGE_PRIVATE_KEY_B64`, `VONAGE_VOICE_FROM`, `CALL_ALLOWED_NUMBERS` | "Call the Amt for me" |
| `CLICKHOUSE_HOST`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` | persistent cases and reminder queue |
| `GRADIUM_API_KEY` | voice in/out |
| `APP_SECRET` | stable signing key for case tokens |

The full list with defaults is in [docs/ARCHITECTURE.md → Environment variables](docs/ARCHITECTURE.md#environment-variables).

**With Docker:**

```bash
docker build -t bureaucat:latest .
docker run --rm -p 8000:8000 --env-file .env bureaucat:latest
# production-like stack (app + Redis, blue/green): docker compose up -d
```

**Tests and lint:**

```bash
./scripts/check.sh                       # ruff + full pytest suite
scripts/smoke.sh http://localhost:8000   # end-to-end demo flow against a running app
```

## 🔌 API Overview

All endpoints live under `/api` (`app/api.py`). Request/response contracts with examples:
[docs/ARCHITECTURE.md → Contracts](docs/ARCHITECTURE.md#contracts).

| Endpoint | Purpose |
| :--- | :--- |
| `POST /api/ask`, `POST /api/ask/stream` | one sentence in → sourced checklist (JSON or SSE) |
| `GET /api/forms/{form_id}` | official form schema |
| `POST /api/cases/{case_id}/form`, `GET /api/cases/{case_id}/pdf` | pre-fill and download the official PDF |
| `POST /api/verify/start`, `POST /api/verify/check` | Vonage SMS 2FA |
| `GET /api/cases/{case_id}`, `POST /api/cases/{case_id}/secure-fields` | protected case page, sensitive fields (never sent to the LLM) |
| `GET /api/actions` | "Do it directly": booking page, online service, phone, opening hours |
| `POST /api/letters` | Snap a letter (Gemini vision) |
| `POST /api/voice/stt`, `POST /api/voice/tts` | Gradium voice |
| `GET /api/health`, `/api/ready`, `/api/metrics` | health, readiness, Prometheus metrics |

## 📁 Repository Layout

```text
app/            FastAPI app: agent pipeline, API, cases, reminders, calls
app/integrations/  one module per partner (Gemini, Tavily, Vonage, ClickHouse, Gradium) + stubs
app/forms/      official form library (real PDFs) and filling logic
web/            static frontend (HTML/CSS/JS, translations)
admin/          admin dashboard service
tests/          pytest suite
scripts/        check, smoke, deploy, form tooling, QA probes
loadtest/       load test
docs/           technical documentation (below)
```

## 📚 Technical Documentation

| Document | Contents |
| :--- | :--- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | modules, API contracts, form library, privacy rules, deployment, admin, env vars |
| [docs/BRIEF.md](docs/BRIEF.md) | product, users, problem, demo script |
| [docs/DECISIONS.md](docs/DECISIONS.md) | design decisions log |
| [docs/partners/README.md](docs/partners/README.md) | partner API notes and gotchas |
| [docs/amtshelfer.md](docs/amtshelfer.md), [docs/SOURCES.md](docs/SOURCES.md) | official sources, domain allowlist, AI models |
| [docs/SECURITY.md](docs/SECURITY.md), [docs/aikido-report.md](docs/aikido-report.md) | security posture and scan results |
| [docs/QUALITY.md](docs/QUALITY.md) | answer-quality evaluation |
