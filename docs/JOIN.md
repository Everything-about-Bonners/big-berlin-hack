# How to join (Big Berlin Hack team)

Everything happens in one GitHub repo. A dispatcher on our team server runs AI agents
for everyone 24/7, with shared API keys. 
**Repo: https://github.com/Everything-about-Bonners/big-berlin-hack**

**You don't need any accounts or keys of your own.**

## Required (5 min)
1. **Send Ricards your GitHub username** and accept the GitHub org invite (github.com/notifications or email).
2. **Watch the repo** on GitHub (Watch → All activity) so you see PRs to review.

That's it. You can now work.

## How you work
You own one lane (docs/ROLES.md): Core, Experience or Proof. Filter issues by your `lane:*` label,
review PRs in your lane, and take other lanes' `todo` issues when yours is empty.
- **Get something built:** open an issue (what should work when done, which module) and add the label
  `agent-ready`. The dispatcher picks it up within a minute, an agent implements it and opens a PR.
- **Get something planned:** for a big chunk ("Fusion engine"), add `agent-plan` instead. An agent splits it
  into small issues, and the ones that need no human are already marked `agent-ready`.
- **Give feedback or ask for a change:** comment on any open issue or PR and mention `@brain`.
  The brain reviews and merges PRs itself; nobody merges by hand.
- **Things only a human can do** (real phone test, keys, decisions) are flagged `needs-human`
  and routed to Ricards, who hands them out. If he asks you, do the step, comment the result, remove the label.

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
