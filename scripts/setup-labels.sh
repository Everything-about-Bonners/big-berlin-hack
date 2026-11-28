#!/usr/bin/env bash
# Creates the labels the workflow uses. Run once after creating the repo:
#   ./scripts/setup-labels.sh owner/repo
set -euo pipefail
repo="${1:?usage: setup-labels.sh owner/repo}"

mk() { gh label create "$1" --repo "$repo" --color "$2" --description "$3" --force; }

mk needs-human   d93f0b "A human must do or verify this (posted to Discord)"
mk todo          ededed "Ready to pick up"
mk in-progress   fbca04 "Claimed by a human + agent"
mk blocked       b60205 "Waiting on something else"
mk demo-path     0e8a16 "Part of the live demo script: top priority"
mk contract      5319e7 "Changes an API contract in ARCHITECTURE.md"
mk agent-ready  1d76db "Dispatcher: an agent implements this automatically"
mk agent-plan   1d76db "Dispatcher: an agent splits this into sub-issues"
mk nh:phone     f9d0c4 "needs-human: real phone/SMS/call test"
mk nh:keys      f9d0c4 "needs-human: accounts, API keys, credits, billing"
mk nh:review    f9d0c4 "needs-human: review or judgement"
mk nh:decision  f9d0c4 "needs-human: product/design decision"
mk nh:other     f9d0c4 "needs-human: anything else"
mk esc-1        e99695 "Escalated to backup"
mk esc-2        b60205 "Escalated to everyone"
mk brain-kickoff  b60205 "Head: turn this idea into brief, architecture, skeleton and lane epics"
mk kickoff        b60205 "Kickoff in progress (epics wait until it closes)"
mk epic           5319e7 "Lane epic"
mk waiting-kickoff ededed "Epic waiting for the kickoff PR to merge"
mk hold           000000 "Brain leaves this PR alone"
mk attempt-1      ededed "Brain fix/review attempt 1"
mk attempt-2      ededed "Brain fix/review attempt 2"
mk lane:head       5319e7 "Lane: head / brain (product, planning, merging)"
mk lane:core       0052cc "Lane: backend, data, AI/model calls, integrations"
mk lane:experience 0e8a16 "Lane: frontend, wow moment, demo flow"
mk lane:proof      fbca04 "Lane: tests, metrics, real-world checks, video, pitch"
mk agent:claude  c5def5 "Worked on with Claude Code"
mk agent:codex   c5def5 "Worked on with Codex"
mk agent:jules   c5def5 "Worked on with Jules"
mk agent:gemini  c5def5 "Worked on with Gemini CLI / Antigravity"
mk agent:human   c5def5 "Human only"
