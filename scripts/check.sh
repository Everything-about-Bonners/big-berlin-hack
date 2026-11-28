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

# Python app (FastAPI, repo root): ruff lint + pytest in a local venv (.venv, git-ignored).
if [ -f requirements-dev.txt ]; then
  echo "== python: app/ + tests/"
  PY=python3
  if [ -z "${CI:-}" ]; then
    [ -x .venv/bin/python ] || python3 -m venv .venv
    PY=.venv/bin/python
  fi
  $PY -m pip install -q --disable-pip-version-check -r requirements-dev.txt
  $PY -m ruff check app tests
  $PY -m pytest -q
  bash -n scripts/deploy.sh
  ran=1
fi

# Shell scripts: syntax check.
bash -n scripts/smoke.sh

[ "$ran" = 1 ] || echo "No package.json / requirements.txt / pyproject.toml yet: nothing to check."
