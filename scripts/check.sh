#!/usr/bin/env bash
# Lint + tests for whatever stacks exist in the repo. Agents and CI both run this.
# Extend it once the stack is chosen; keep it fast (< 2 min).
set -euo pipefail
cd "$(dirname "$0")/.."

ran=0

# Node projects (any folder with package.json, excluding node_modules)
while IFS= read -r pkg; do
  dir=$(dirname "$pkg")
  echo "== node: $dir"
  (cd "$dir" && { [ -f package-lock.json ] && npm ci || npm install; } \
    && npm run lint --if-present && npm test --if-present)
  ran=1
done < <(find . -name package.json -not -path '*/node_modules/*' -not -path './.git/*')

# Python projects
while IFS= read -r dir; do
  echo "== python: $dir"
  (cd "$dir" \
    && { [ -f requirements.txt ] && pip install -q -r requirements.txt || true; } \
    && { [ -f pyproject.toml ] && pip install -q -e . || true; } \
    && { ls tests test_*.py */test_*.py >/dev/null 2>&1 && python -m pytest -q || echo "no python tests"; })
  ran=1
done < <(find . \( -name requirements.txt -o -name pyproject.toml \) -not -path './.git/*' -not -path '*/node_modules/*' -printf '%h\n' | sort -u)

[ "$ran" = 1 ] || echo "No package.json / requirements.txt / pyproject.toml yet: nothing to check."
