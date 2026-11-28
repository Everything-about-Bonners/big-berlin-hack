# Roles: fixed lanes, fluid tasks

4 humans, each with agents. Every lane has one owner who decides inside it and reviews
its PRs. When your lane has no open issues, pick any `todo` issue from another lane.
**From Sunday 09:00 lanes dissolve: everyone works on `demo-path` issues only.**

| Lane | Label | Owner | Owns | Agent focus |
|---|---|---|---|---|
| **Head / brain** | `lane:head` | Ricards (liskovich) + Claude dispatcher on the VM | Product decisions, BRIEF + ARCHITECTURE, splitting work (`agent-plan`), merging, `needs-human` triage, keeping `main` demo-ready | Planner, integrator, reviewer, autonomous `agent-ready` work |
| **Core** | `lane:core` | _TBD_ | Backend, data model, AI/model calls (Gemini, track partner API), integrations, deploy on the VM | Builder: APIs, pipelines, prompts, evals |
| **Experience** | `lane:experience` | _TBD_ | Frontend/UI, the wow moment on screen, demo flow, visual polish | Builder: UI components, animations, demo screens |
| **Proof** | `lane:proof` | _TBD_ | Making it real and judged well: test data + simulator, end-to-end checks, metrics for the track's scoring, real-world tests (`nh:phone` etc.), partner-tech compliance (≥4, Aikido scan), README, 2-min video, pitch | QA/eval + pitch agent |

## How the head works
- Turns the idea into `docs/BRIEF.md` + `docs/ARCHITECTURE.md`, then opens epics with `agent-plan`.
- The planner splits epics into issues, each with exactly one `lane:*` label and, if no human is needed, `agent-ready`.
- The dispatcher (head's Claude) implements `agent-ready` issues around the clock; lane owners review those PRs.
- All `needs-human` alerts go to the head, who reassigns them to whoever can act.

## How a lane owner works
1. Filter issues by your lane label. Keep 2–4 of your agents busy on them (different files each).
2. Review and approve every PR labelled with your lane, whoever made it (agent or human).
3. Add new issues to your lane when you see gaps; mark easy ones `agent-ready` so the brain takes them.
4. Lane empty? Take any `todo` issue and tell its lane owner in the issue.

## Prompt for your agent (paste once per session, then give it issue numbers)
> You work on the `lane:<your lane>` lane of this repo. Read AGENTS.md, docs/BRIEF.md,
> docs/ARCHITECTURE.md and docs/ROLES.md. Only take issues with your lane label unless I say otherwise.
> For each issue: branch `N-short-slug`, stay in your lane's modules, run `./scripts/check.sh`,
> open a PR with `Closes #N`. Flag anything you can't do or verify as needs-human.

## Timeline
| When | Mode |
|---|---|
| Sat → Sun 09:00 | Lanes. Build breadth: every demo step works roughly. |
| Sun 09:00–11:00 | Swarm on `demo-path` only. Feature freeze at 11:00. |
| Sun 11:00–13:30 | Proof lane leads: video, README, pitch; others fix only demo bugs. |
| Sun 14:00 | Submission deadline. |
