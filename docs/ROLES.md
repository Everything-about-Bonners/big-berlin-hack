# Roles: fixed lanes, fluid tasks

**Humans write zero code and do zero git.** Humans only prompt (issues, comments) and answer
(`needs-human`). Agents write code, branch, open PRs; the brain reviews, fixes, merges and deploys.

## Kickoff (one prompt from the head)
1. Ricards opens ONE issue with the idea and adds label `brain-kickoff`.
2. The brain writes BRIEF + ARCHITECTURE, scaffolds a running skeleton with deploy, opens a PR and one epic per lane.
3. The PR is reviewed and merged automatically, the app deploys to https://35-234-86-120.sslip.io.
4. The brain releases the epics (`agent-plan`), splits them into tasks, and announces on Discord that lanes are open.
5. Lanes run non-stop on the VM; when a lane runs dry, its autopilot opens the next tasks from BRIEF/STATUS.
Watch everything live: **https://35-234-86-120.sslip.io/brain**

4 humans, each with agents. Every lane has one owner who decides inside it and reviews
its PRs. When your lane has no open issues, pick any `todo` issue from another lane.
**From Sunday 09:00 lanes dissolve: everyone works on `demo-path` issues only.**

| Lane | Label | Owner | Owns | Agent focus |
|---|---|---|---|---|
| **Head / brain** | `lane:head` | Ricards (liskovich) + Claude on the VM | Product decisions, BRIEF + ARCHITECTURE, splitting work, review + merge, **infra and deployments**, `needs-human` triage, keeping `main` demo-ready | Planner, integrator, reviewer, autonomous `agent-ready` work |
| **Core** | `lane:core` | Fux4ik | Backend, data model, AI/model calls (Gemini, track partner API), integrations | Builder: APIs, pipelines, prompts, evals |
| **Experience** | `lane:experience` | tvran | Frontend/UI, the wow moment on screen, demo flow, visual polish | Builder: UI components, animations, demo screens |
| **Proof** | `lane:proof` | schniebly-scott | Making it real and judged well: test data + simulator, end-to-end checks, metrics for the track's scoring, real-world tests (`nh:phone` etc.), partner-tech compliance (≥4, Aikido scan), README, 2-min video, pitch | QA/eval + pitch agent |

## How the brain works
- Plans (`agent-plan`), implements (`agent-ready`), reviews every non-draft PR when CI is green, squash-merges approved
  PRs, fixes red CI / conflicts / review comments itself (2 tries, then `needs-human`), deploys every new `main`.
- All `needs-human` alerts go to Ricards on Discord (20 min → reminder, 45 min → again).

## How a lane owner works (prompting only)
1. Your lane's agents run on the VM non-stop. Watch your column on the brain dashboard.
2. Steer by prompting: open an issue in your lane with what you want and label it `agent-ready`
   (small task) or `agent-plan` (bigger chunk). On any open issue or PR, write a comment that
   mentions **`@brain`** (feedback, a bug, a change) and an agent acts on it.
3. Answer `needs-human` items in your lane by commenting; the brain continues from your answer.
4. Optional: drive your own agent (Codex, Claude, Jules…) on your lane's issues; it opens PRs and the brain
   reviews and merges them like any other. Open PRs as **draft** while your agent is still working.
   Push your branch to **this repo** (you are an org owner), not to a fork; fork PRs get copied over by the brain.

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
| Sun 11:00–13:30 | Proof lane leads: video, README, pitch (agents draft, humans record the video). |
| Sun 14:00 | Submission deadline. |
