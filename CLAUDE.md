@AGENTS.md

## Claude Code specifics
- Role subagents live in `.claude/agents/` (researcher, builder, reviewer, integrator, pitch).
  Delegate research to `researcher` and review to `reviewer` before opening a PR.
- Partner API knowledge: `docs/partners/` (also exposed as the `partner-apis` skill).
- Aikido security rule: `.claude/skills/aikido/SKILL.md` (exposed as the `aikido` skill).
- In cloud sessions, if a partner API is blocked by the network allowlist, follow the
  needs-human protocol in AGENTS.md §4 (the human adds the domain to the environment).
- Use `ultracode` only for wide fan-out jobs (research across many sources, reviewing all
  open PRs). It burns usage quickly.
