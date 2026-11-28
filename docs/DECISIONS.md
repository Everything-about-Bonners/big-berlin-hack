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

## 15:05 — Secret scanning uses the gitleaks CLI, not gitleaks-action (#34)
`gitleaks-action@v2` needs a paid `GITLEAKS_LICENSE` for org repos, so CI downloads the pinned
gitleaks binary and checks its SHA-256. Allowlist lives in `.gitleaks.toml`: `.env.example`
(names only) and Discord user IDs in `docs/owners.json` (public IDs, not credentials). Add new
false positives there, scoped to a path + rule, never globally.
