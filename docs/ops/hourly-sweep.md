# Hourly sweep (paste as a Claude Code scheduled task)

Create with `/schedule` or at claude.ai/code/routines, hourly, on the hackathon repo.
It runs on one person's plan; only that person owns it.

Prompt:

> You are the integrator for this repo. Follow AGENTS.md.
> 1. List open PRs. For each: CI status, mergeable or conflicting, `needs-human` label, age.
> 2. For conflicting PRs, comment on the PR asking the author to rebase (do not rewrite their branch).
> 3. Look for claims of "works" or "tested" in PR bodies merged in the last hour that involve phones,
>    SMS, external accounts or deployments, without a human having confirmed it. Open a `needs-human`
>    issue for each, with exact test steps.
> 4. Check `docs/NEEDS_HUMAN.md` and open `needs-human` issues for entries that have none yet.
> 5. Post one summary comment on the pinned issue titled "Status board": merged this hour, open PRs,
>    blocked items, needs-human items, and the riskiest gap in the demo script (docs/BRIEF.md).
