# How to join (Big Berlin Hack team)

Everything happens in one GitHub repo. A dispatcher on our team server runs AI agents
for everyone 24/7, with shared API keys. **You don't need any accounts or keys of your own.**

## Required (5 min)
1. **Send Ricards your GitHub username and Discord user ID**
   (Discord: Settings → Advanced → Developer Mode on, then right-click your name → Copy User ID).
2. **Accept the GitHub org invite** (github.com/notifications or email).
3. **Turn on Discord notifications** for the team channel. You only get pinged for things assigned to you.

That's it. You can now work.

## How you work
- **Get something built:** open an issue (what should work when done, which module) and add the label
  `agent-ready`. The dispatcher picks it up within a minute, an agent implements it and opens a PR.
- **Get something planned:** for a big chunk ("Fusion engine"), add `agent-plan` instead. An agent splits it
  into small issues, and the ones that need no human are already marked `agent-ready`.
- **Review PRs** in your module. Merge captain merges.
- **When Discord pings you** (`needs-human`, assigned to you): open the link, do the step
  (e.g. test a real call on your phone), comment the result, remove the label.
  No reaction in 20 min → backup gets pinged; 45 min → everyone.

## Optional: drive your own agent too
Use any tool (Claude Code, Codex, Jules, Gemini CLI, Antigravity, Cursor). It reads `AGENTS.md` automatically.
- **Cloud tools:** connect GitHub in the tool's web app, pick the repo, setup script = `scripts/cloud-setup.sh`.
- **Local tools:** `gh repo clone <org>/<repo>`; ask Ricards for the `.env` values.
- Claim an issue first: assign yourself, labels `in-progress` + `agent:<tool>`. Then prompt:

    > Implement issue #N in this repo. Follow AGENTS.md exactly: branch `N-short-slug`,
    > stay in the module named in the issue, run `./scripts/check.sh`, open a PR with
    > `Closes #N` and the template filled in. Flag anything you can't do or test as needs-human.

## Rules that matter
- One issue → one branch → one PR. Small PRs. Stay in your module.
- Nothing counts as working until it's in `docs/STATUS.md`.
- Submission deadline: **Sunday 14:00**. Feature freeze Sunday 11:00.
