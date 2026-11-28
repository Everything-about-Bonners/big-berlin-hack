# AGENTS.md — rules for every coding agent and human on this repo

This file is the single source of truth. Claude Code (via CLAUDE.md), Codex, Jules,
Gemini CLI, Cursor and any other tool must follow it. If your tool has its own
instruction file, it must only point here.

## 1. The project
Read `docs/BRIEF.md` (what we build, for whom, demo script, track, partner tech)
and `docs/ARCHITECTURE.md` (modules, owners, API contracts) before any work.
If they contradict your task, stop and ask in the issue. Do not guess.

## 2. Unit of work = one GitHub issue
Every issue has exactly one lane label (`lane:head`, `lane:core`, `lane:experience`, `lane:proof`);
see docs/ROLES.md. Stay in the modules of your issue's lane. The lane owner reviews the PR.
Two ways an issue gets worked on:
- A human claims it and drives their own agent (labels `in-progress` + `agent:<tool>`).
- Anyone with write access adds `agent-ready` (implement) or `agent-plan` (split into
  sub-issues). The dispatcher on the team VM claims it and runs Claude on it automatically.

- Work only on an issue that is assigned to you (or your human) and labelled `in-progress`.
- Branch: `<issue-number>-<short-slug>`, e.g. `14-vonage-verify-flow`.
- One issue → one branch → one PR. PR body must contain `Closes #<n>`.
- Keep PRs small (aim < 400 changed lines). Split big issues into sub-issues.
- Stay inside the module(s) your issue names. Touching another module's files
  requires a note in the PR and a ping to that module's owner (see ARCHITECTURE.md).
- Never change an API contract in `docs/ARCHITECTURE.md` silently. Contract changes
  are their own PR, reviewed by both sides.

## 3. Before opening or updating a PR
1. `git fetch origin && git rebase origin/main` — resolve conflicts yourself.
2. Run `./scripts/check.sh` (lint + tests). It must pass. If you can't run it, say so in the PR.
3. Fill every section of the PR template, including "Needs human".
4. Do NOT edit `docs/STATUS.md` (the brain records status after each merge). Append to
   `docs/DECISIONS.md` only for a design choice others must know.
5. Push early and often. Cloud sandboxes expire; unpushed work is lost.

## 4. Needs-human protocol (IMPORTANT — flag rarely, early, and only when truly blocked)
Humans answer on their phones. Every flag interrupts someone, so:
- Decide technical and product details yourself (pick the sensible default, log it in docs/DECISIONS.md).
- Never flag for: choosing a library/approach, CI/workflow tweaks, future reminders, nice-to-haves.
- Before flagging, check open `needs-human` issues; add to an existing one instead of opening a duplicate.
- Write the flag as ONE short plain-language question a non-developer can answer in a sentence.
The moment you hit something you cannot do or cannot truly verify, flag it.
Do NOT fake it, mock it silently, or claim it works. Typical cases:
- real phone calls, SMS, WhatsApp, 2FA codes to a real number
- anything needing a physical device, microphone, camera, or the venue network
- creating accounts, API keys, credits, paid plans, operator/partner approvals
- network access blocked in your sandbox (403 / ENOTFOUND on a partner API)
- a public URL / deployment / webhook that needs a human to configure
- usage or rate limits that stop you from finishing
- legal, safety, medical, or privacy judgement calls

How to flag (use the first that works):
1. Open an issue with the "Needs human" template, label `needs-human` AND exactly one type label:
   `nh:phone` (real call/SMS test), `nh:keys` (accounts, keys, credits), `nh:review`,
   `nh:decision`, `nh:other`. The type decides which ONE person gets pinged (docs/owners.json).
2. If you cannot create issues: add the label `needs-human` to your PR and fill
   the PR's "Needs human" section.
3. If you cannot label either: append an entry to `docs/NEEDS_HUMAN.md` in your PR.

Every flag contains: what is needed, why you can't do it, exact steps for the
human to test it, expected result, and what it blocks. Then continue with the
parts you CAN do (behind a clearly named stub or feature flag).
A GitHub Action posts every `needs-human` flag to the team Discord.

## 5. Secrets and public repo
- ALL partner keys (Gemini, Tavily, ClickHouse, Vonage, F13) are already configured on the VM and live.
  Check https://35-234-86-120.sslip.io/api/health before assuming anything is missing. NEVER ask a human for keys
  that health reports as live. You do not get the keys locally by design: test integrations against the live app.
- The repo is public. Never commit keys, tokens, phone numbers, or personal data.
- Read keys only from environment variables; names are listed in `.env.example`.
- If a key is missing, fail with a clear error message that names the variable.

## 6. Partner technology (hackathon rule: at least 4)
- Use partner tech for real work, never decoratively.
- Every partner SDK/API you touch must be listed in README.md "Partner tech used"
  with one line on what it does in our product.
- Partner API notes: `docs/partners/`. If you learn a gotcha, add it there.

## 7. Code style
- Prefer boring, readable code. No new framework without a DECISIONS.md entry.
- Every external call: timeout + clear error. The live demo must not hang.
- Demo paths first: anything in the demo script in BRIEF.md beats polish elsewhere.
- Write a short test for logic you add. No test needed for pure UI glue.

## 8. Automation contract
- Start every GitHub comment you post with 🤖 (humans' comments are how the brain detects answers).
- Open PRs as draft while still working; the brain reviews and merges every non-draft PR with green CI.
- Humans don't write code or run git. Never ask a human to edit files; ask a precise question instead.

## 9. When unsure
Ask in the issue thread, tag the issue owner, and continue on something unblocked.
