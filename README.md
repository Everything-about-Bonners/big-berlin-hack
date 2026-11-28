# Amtshelfer: an AI agent for German bureaucracy

Describe your situation in one sentence. You get a sourced checklist with deadlines and a pre-filled
official form to review. You sign and submit it yourself. First slice: the Berlin address registration
(Anmeldung). Live at https://35-234-86-120.sslip.io.
See `docs/BRIEF.md` and `docs/ARCHITECTURE.md`.

Run locally: `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/uvicorn app.main:app --port 8000`

## Partner tech used
- **Gemini**: understands the user's message and writes the checklist only from the official pages it is given, citing each claim (`app/integrations/gemini.py`; stub in the skeleton).
- **Tavily**: searches official Berlin and federal sources; every claim links to its source with an "as of" date (`app/integrations/tavily.py`; live Search API with `include_domains`, stub when `TAVILY_API_KEY` is unset).
- **Vonage**: Verify SMS code unlocks the personal case page where sensitive numbers go, plus reminder SMS (`app/integrations/vonage.py`; stub in the skeleton).
- **ClickHouse**: case store and the reminder queue over the HTTP interface (`app/integrations/clickhouse.py`; tables `cases` and `reminders`, in-memory stub when `CLICKHOUSE_HOST` is unset).
- **Aikido**: security scan of this repo (planned, lane:proof).
- **Gradium** (stretch): voice input (STT) for the situation and read-aloud (TTS) for the checklist (`app/integrations/gradium.py`; stub, not live yet).

---

# Team kit notes (boilerplate)

Tool-agnostic setup for a 24h hackathon where each teammate drives their own AI coding
agents: Claude Code, Codex, Jules, Gemini CLI / Antigravity, Cursor, or plain hands.
Copy this into the fresh submission repo on Saturday. Replace this README with the
project README later (the `pitch` agent can write it).

## The one idea: GitHub is the central place

Every tool reads the repo, works on a branch, and opens a PR. Nothing else is shared
between vendors, so we don't try to.

| Shared thing | Where | Read by |
|---|---|---|
| Rules for every agent | `AGENTS.md` | Codex, Jules and others read it natively; Claude via `CLAUDE.md` → `@AGENTS.md`; Gemini CLI via `GEMINI.md` → `@./AGENTS.md` |
| What we build, demo script | `docs/BRIEF.md` | everyone |
| Modules, owners, API contracts | `docs/ARCHITECTURE.md` | everyone |
| Partner API facts and gotchas | `docs/partners/README.md` | everyone (Claude also as a skill) |
| Task queue | GitHub Issues + a Project board | humans claim, agents execute |
| Integration point | Pull requests into `main` (CI must pass) | merge captain |
| Shared memory | `docs/STATUS.md`, `docs/DECISIONS.md` | updated in every PR |
| Human alerts | `needs-human` label → Discord | whole team |

## Roles
Fixed lanes, fluid tasks: see **docs/ROLES.md**. Head/brain (Ricards + Claude dispatcher on the VM),
Core, Experience, Proof. Lanes dissolve Sunday 09:00 into a demo-path swarm.

## The loop (same for every tool)
1. Pick a `todo` issue → assign yourself → label `in-progress` + `agent:<tool>`.
2. Hand it to your agent (cloud or local), pointing at the issue:
   - **Claude Code cloud:** `claude --cloud "Implement issue #14 in <repo>. Follow AGENTS.md."` or start it at claude.ai/code. You can also comment `@claude ...` on the issue (GitHub Action).
   - **Codex cloud:** start a task on the repo from the Codex web app with the same prompt.
   - **Jules:** start a task on the repo from the Jules web app with the same prompt.
   - **Local tools (Gemini CLI, Cursor, Claude local):** work in a branch `<issue>-<slug>`.
3. Agent pushes branch, opens a PR with `Closes #14`, template filled.
4. CI runs `scripts/check.sh`. Another person (or the `reviewer` agent) reviews.
5. Merge captain merges. STATUS.md says what now works.
6. Anything an agent can't do or verify → `needs-human` → Discord ping → a human tests it.

Rule of thumb: 2–4 agents per human at once, each on a different module. More than that
and merge conflicts eat the gain.

## Joining the team (each teammate, ~10 min)
The repo lives in a team GitHub **organization** where every teammate is an owner.
Reason: Codex, Jules and the Claude GitHub App are GitHub Apps, and only an owner/admin of
the account that owns the repo can install them. A collaborator on someone's personal repo
can't connect their own tool's app.

1. Send your GitHub username → get invited to the org → accept the invite (github.com/notifications or email).
2. Join the Discord channel where `needs-human` alerts arrive. On GitHub, "Watch" the repo (All activity).
3. Connect your tool to the repo:
   - **Claude Code:** claude.ai/code → connect GitHub → pick the repo → create a cloud environment
     (setup script = `scripts/cloud-setup.sh`, your keys as network secrets, partner domains allowed).
   - **Codex:** Codex web app → connect GitHub → grant the repo → create an environment (same setup script + keys).
   - **Jules:** Jules web app → connect GitHub → grant the repo → set the setup script.
   - **Local tools (Gemini CLI, Antigravity, Cursor, Claude local):** `git clone` the repo, copy `.env.example` to `.env`, fill your keys.
4. Your tool reads `AGENTS.md` (Claude via CLAUDE.md, Gemini via GEMINI.md). Nothing else to configure.
5. Follow "The loop" below. `@claude` comments on GitHub run on the token of whoever set
   `CLAUDE_CODE_OAUTH_TOKEN`, so heavy `@claude` users should use their own Claude sessions instead.

## Before Saturday (today)
Each person:
- [ ] Paid plan on your tool(s); log in to its web app and connect GitHub.
- [ ] Sign up for partner free tiers (see `docs/partners/README.md`): Gemini key, Gradium, Tavily, Vonage (add your phone as a test number), ClickHouse Cloud trial, Aikido, distil labs.
- [ ] Join the hackathon Discord and the Gradium Discord.

One person:
- [ ] Create a team Discord channel `#agents` with a webhook (Channel settings → Integrations → Webhooks). Keep the URL private.

## Saturday 10:45 bootstrap (≈20 min, after the hack opens)
```bash
gh repo create <team-org>/<project> --public --clone
cd <project>
cp -r ../team-kit/. .          # this kit
chmod +x scripts/*.sh
git add -A && git commit -m "Team kit boilerplate" && git push -u origin main
./scripts/setup-labels.sh <org-or-user>/<project>
gh secret set DISCORD_WEBHOOK_URL            # paste webhook URL
gh variable set DISCORD_MENTION --body "@here"   # optional
```
Then:
- [ ] Teammates are org owners already (see "Joining the team"), so no per-repo invites are needed.
- [ ] Settings → Branches: protect `main` (require PR + `ci` check).
- [ ] Install each tool's GitHub app on the repo (Claude GitHub App via `/install-github-app`; Codex and Jules from their web apps).
- [ ] Claude `@claude` in GitHub: `gh secret set CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`; uses that person's plan).
- [ ] Create a GitHub Project (board) with columns Todo / In progress / Review / Done; add the repo.
- [ ] Open a pinned issue "Status board" (the hourly sweep posts there).
- [ ] Each person: configure their cloud environment (see below).
- [ ] 11:00–11:45: fill `docs/BRIEF.md` + `docs/ARCHITECTURE.md` together, commit contract stubs, then open 10–20 issues.

## Cloud environment per tool (each person does their own)
- **Setup script:** contents of `scripts/cloud-setup.sh`.
- **Secrets:** the keys from `.env.example` you need. In Claude Code cloud use *network secrets*, not env vars (env var values are visible to everyone in the environment).
- **Network:** partner API domains must be reachable. Claude cloud's default "Limited" mode blocks unlisted hosts: add the partner domains or switch to Full. If an agent hits 403/ENOTFOUND, it flags `needs-human`.
- **Claude Code extras:** `.claude/agents/` (researcher, builder, reviewer, integrator, pitch) and the `partner-apis` skill load automatically from the repo. Optional: paste `docs/ops/hourly-sweep.md` into `/schedule` (runs on your plan).

## Known limits (the system flags these to you)
- Real calls/SMS/2FA can't be tested in a cloud sandbox, and Vonage trial accounts only reach verified numbers.
- Webhooks (Vonage voice) need a public URL: deploy a backend early (Fly/Render/Railway/Vercel) and put it in `PUBLIC_BASE_URL`.
- Cloud sandboxes expire when idle: agents push often.
- Usage limits: parallel agents share each person's plan. If an agent stops on limits, it flags `needs-human`.
- Merge conflicts aren't auto-fixed: the integrator/sweep asks the author to rebase.
- CI failure on `main` posts to Discord.
