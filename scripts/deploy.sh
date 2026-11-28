#!/usr/bin/env bash
# Idempotent deploy on the VM: build + (re)start the app, then wait until it answers on :8000.
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose up -d --build --remove-orphans

for i in $(seq 1 60); do
  if curl -fsS --max-time 2 http://localhost:8000/api/health >/dev/null; then
    echo "deploy ok: http://localhost:8000 answers (after ${i}s)"
    exit 0
  fi
  sleep 1
done
echo "deploy FAILED: http://localhost:8000/api/health did not answer within 60s" >&2
docker compose logs --tail 50 app >&2 || true
exit 1
