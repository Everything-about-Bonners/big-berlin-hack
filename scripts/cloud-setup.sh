#!/usr/bin/env bash
# Setup script for cloud agent environments (Claude Code cloud env, Codex env, Jules setup).
# Paste its contents into each tool's "setup script" field, or call it from there.
# Keep it under ~5 minutes so Claude cloud can cache it.
set -euo pipefail
cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"

find . -name package.json -not -path '*/node_modules/*' -not -path './.git/*' | while read -r pkg; do
  (cd "$(dirname "$pkg")" && { [ -f package-lock.json ] && npm ci || npm install; })
done

find . -name requirements.txt -not -path './.git/*' | while read -r req; do
  pip install -q -r "$req"
done

command -v gh >/dev/null || echo "note: gh CLI not installed; agents can't open issues/labels from the shell"

command -v gemini >/dev/null && gemini mcp add aikido npx -y @aikidosec/mcp@latest || echo "note: gemini CLI not installed; skipping Aikido MCP server installation"
