# Status
- Sat 17:07 #192 #175: Update Gemini understand() prompt to strictly refuse unrelated topics
- Sat 17:06 #182 #137 Animate the checklist journey
- Sat 17:03 #196 Bigger BureauCat logo and favicon
- Sat 17:01 #191 #176: Inject Amtshelfer rules into Gemini checklist and followup prompts
- Sat 17:00 #157 Fix UI issues after Vonage verification
- Sat 16:58 #135 #116: Core: Update agent.ask to use local data and dynamic form IDs
- Sat 16:57 #188 #177: Update stub data with the recommended Hackathon set
- Sat 16:56 #162 #155: Experience: Polish the reminders list on the case page
- Sat 16:50 #186 #173: Create docs/amtshelfer.md with official sources and form library
- Sat 16:49 #184 #168: Core: Enforce strict government domain allowlist for searches
- Sat 16:48 #178 #156: Add loading state to form wizard and secure buttons
- Sat 16:48 #183 #167: Core: Save Amtshelfer MD and restrict Gemini to allowed topics
- Sat 16:44 #179 #165: Add Aikido security rule to agent skills
- Sat 16:41 #180 #164: Aikido MCP: Add MCP server installation to environment scripts
- (now) #154 On case page load, the saved Q&A history from the backend is rendered, styled like newly asked questions.
- (now) #143 Added Funnel Metrics API (`GET /api/metrics/funnel`) that queries ClickHouse for total cases, forms started, and verified users for the pitch dashboard.
- (now) #116 agent.ask handles multi-city and multi-service queries dynamically with local data and Tavily, choosing form_id appropriately.
- (now) #134 Verified live API prompt mapping for new services and added fallback queries + tests.
- (now) #144 Display the anonymised funnel metrics from ClickHouse on the dispatcher (brain) dashboard and team inbox.
- (now) Rebrand: app is now BureauCat, with the cat logo + wordmark in the header and the icon as favicon.
- (now) #110 Situation model and gemini.understand stub updated to support kindergeld and wohngeld, and extract cities correctly.
- (now) #104 Structured error log for 5xx and exceptions (with X-Request-ID and fallback warnings) is implemented for QA.

One line per merged PR: what now works end to end. Newest on top.
- (now) #140 Live ClickHouse client missing methods (get_due_reminders, update_reminder_status) implemented.
- (now) #142 FastAPI endpoints (/ask, /form, /secure-fields, /followup) are fully wired to store and update cases in ClickHouse instead of the stub.
- (now) #120 Checklist items now deduplicate and normalise multiple source links pointing to the same `service.berlin.de` page (removing `/de_plain` and `/standort/...` clutter).
- (now) #81 Every follow-up question and answer is saved to the case in ClickHouse and returned as `history` by GET /api/cases/{id} (the case page does not load saved history on reload yet).
- 16:20 #94 Demo-path PRs #53, #52, #68, #62, #91, #69, #58 rebased on main and green locally; source-check test no longer fails on service.berlin.de rate limits (429).
- (now) #98 Checklist items are now deterministically sorted so the computed deadline ("register") appears first.
- 16:00 QA: Form wizard pre-fills move-in date, new city and previous city from the question (no retyping).
- (now) #80 Follow-up questions endpoint uses Gemini and Tavily to answer user queries with official sources.
- (now) #77 User journey checklist now renders as a connected steps graph with visual distinctions for user vs. system actions and completed steps.
- (now) #117 Conversational followups handle Kindergeld/Wohngeld specific rules and ask for missing details.
- 15:07 #82 Case page has a follow-up Q&A box: asks POST /api/cases/{id}/followup, shows the answer and appends any new_checklist_items (backend still returns a stub answer).
- #79 API contract defined for POST /api/cases/{case_id}/followup (returning stub response).
- 15:30 #18 Gemini structured extraction and checklist generation from official pages
- 15:45 #83 Form refactored to a step-by-step wizard (auto-saves each section).

The demo owner reads this every hour to decide what goes into the demo.
- (now) #122 Head: unstuck and merged the 6 PRs (#53, #52, #62, #68, #69, #58) on hold.
- (now) #32 Pitch scripts: 5-minute pitch and 2-minute video drafted in docs/pitch/.

- 15:05 #19 UI polish: one Stub/Live badge (names the stubbed integrations, stays correct after asking) and a clear "you submit it yourself" footer.
- #28 `gemini.map_fields()` maps free text to non-sensitive form fields (offline-tested; not wired into any endpoint yet).
- 15:20 #27 Source-check test validates official domains and `as_of` dates for every checklist source, and asserts HTTP 200 per URL where the network reaches it (service.berlin.de verified 200 from the VM; www.gesetze-im-internet.de times out from the VM, so its 200 is not verified).
- 15:00 #12 Chat-style progressive loading state is shown while the agent processes the input.
- #16 Protected `/form` and `/pdf` endpoints with a Verify token once a phone is bound.
- 15:20 #40 Aikido infra findings triaged: #90 (unpinned Actions) accepted with exact SHA pins in DECISIONS.md; no Dockerfile/compose findings.
- 14:45 #31 README.md rewritten with Amtshelfer details, architecture diagram, and partner tech descriptions for final submission.
- 15:00 #13 Frontend checklist items now render with a deadline badge and styled clickable source chips.
- 14:20 #35 Container hardened: non-root UID 10001, read-only root fs (+tmpfs /tmp), cap_drop ALL, no-new-privileges, 512m mem limit; health + PDF download verified in the hardened container.
- 15:07 #14 Form UX (capitalised section legends, required-field markers) and "Fill demo case" button (fills the step-by-step wizard from #86, all sections): loads static `web/demo_case.json` (copy of `fixtures/demo_case.json`); verified served from the Docker image.
- (now) #15 Split view layout for preview stage (PDF iframe + field-status table with legend and next steps).
- 14:07 #17 Implemented `web/case.html`, a dedicated secure case page that unlocks via Verify (stub tested with code 123456; live SMS needs-human).
- 14:55 #9 Checklist stays sourced with live Tavily (stub Gemini now matches live URLs, falls back to hand-checked pages).
- 14:45 #22 ClickHouse Cloud persistence for cases and reminders (verified live on the VM: create, update, verify lookup, reminder rows).
- 14:40 #20 Tavily live search on official domains (include_domains, per-day cache, falls back to hand-checked pages on error/empty).
- 14:19 #26 PDF generation for Berlin Anmeldung using official layout with status colours works.
- (now) #37 `GET /api/health` now reports `APP_SECRET` and `PUBLIC_BASE_URL` readiness.
- 14:18 #21 Voice buttons in the UI (🎤 situation input, 🔊 read checklist). Gradium backend is a stub: /api/voice/* answer 503; read-aloud falls back to the browser voice.
- 14:22 #25 Reminder worker loop runs every 60 s on stubs: due reminders → vonage.send_sms (stub, no real SMS sent) → status scheduled→sent/failed in the in-memory store. Real Vonage SMS and ClickHouse not yet live; nothing in the API creates reminders yet.
- 14:07 #36 Form field share per persona metric calculation (stretch metric) script works in fixtures/.
- 14:09 #24 Vonage Verify v2 and Messages API SMS implemented (pending live human test).
- 14:30 #3 Kickoff skeleton: FastAPI + static UI on :8000. The whole demo slice (ask → sourced checklist → form → PDF preview → stub SMS code → secure fields) runs end to end on stubs; no partner API is live yet.
- #23 `scripts/smoke.sh <url>` checks the demo flow end to end (ask → form → PDF → verify). Curl calls time out after 30s. The verify step is skipped when Vonage is live unless `SMOKE_VERIFY_PHONE` is set.
- #93 Deps: fastapi 0.165.0 + starlette 1.10.0 (pinned) fix Aikido #88/#89; check.sh and smoke.sh pass on the new versions.
- #124 Dispatcher un-holds `hold` PRs that were updated after the hold and are now mergeable + green (bot-added holds only), and puts them back into review.
<!-- - 13:40 #14 Vonage Verify flow sends + checks OTP (tested by human on real phone) -->
