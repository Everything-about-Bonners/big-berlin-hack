#!/usr/bin/env bash
# Zero-downtime blue/green deploy on the VM (run by the brain from its checkout after merges).
#
#   blue  = compose service "app"       on 127.0.0.1:8000  (the live container at rest)
#   green = compose service "app-green" on 127.0.0.1:8001  (only runs during a deploy)
# Caddy proxies to both (lb_policy first, active health check on /api/ready), so requests always go to a
# ready container. Steps:
#   1. build the new image (the previous one is kept for rollback)
#   2. start green with it, wait until ready, smoke test: POST /api/ask with the demo question must return
#      >= 3 sourced steps. On failure: remove green, restore the previous image tag, blue keeps serving, exit 1.
#   3. drain blue (/api/ready -> 409, Caddy moves traffic to green), wait until its open answer streams
#      (SSE) are finished (up to STREAM_DRAIN_MAX s, from /api/ready's open_streams), stop it gracefully,
#      recreate blue with the new image, wait until ready.
#   4. drain and remove green. Live is back on :8000 (the brain's log watcher reads that container).
# SKIP_BUILD=1 skips step 1 (admin dashboard: restart with a new /etc/bbh/app.env, or roll back to an image).
set -euo pipefail
cd "$(dirname "$0")/.."

export BLUE_PORT=${BLUE_PORT:-8000} GREEN_PORT=${GREEN_PORT:-8001} APP_IMAGE=${APP_IMAGE:-bureaucat:latest}
DRAIN_WAIT=${DRAIN_WAIT:-5}          # > Caddy health_interval (2 s): time for Caddy to see the drain
DRAIN_FILE=/tmp/bureaucat-draining   # same path as app/api.py DRAIN_FILE
STREAM_DRAIN_MAX=${STREAM_DRAIN_MAX:-60}   # max seconds to wait for open answer streams on a draining container
SMOKE_MESSAGE='{"message": "I moved from Bonn to Berlin. How do I register?", "move_in_date": "2026-11-20"}'
compose() { docker compose --profile green "$@"; }
log() { echo "[deploy $(date +%H:%M:%S)] $*"; }

wait_ready() {   # port, seconds
  for i in $(seq 1 "$2"); do
    if curl -fsS --max-time 2 "http://127.0.0.1:$1/api/ready" >/dev/null 2>&1; then
      log "ready on :$1 after ${i}s"; return 0
    fi
    sleep 1
  done
  return 1
}

smoke() {        # port: the demo question must give >= 3 steps that each have a source
  local out n
  out=$(curl -fsS --max-time 90 -H 'Content-Type: application/json' -d "$SMOKE_MESSAGE" \
        "http://127.0.0.1:$1/api/ask") || { log "smoke: /api/ask failed on :$1"; return 1; }
  n=$(printf '%s' "$out" | jq '[.checklist[] | select((.sources | length) > 0)] | length') || return 1
  log "smoke on :$1: $n sourced steps"
  [ "$n" -ge 3 ]
}

wait_streams() {     # port: wait until the draining container has no open /api/ask/stream responses
  local n=""
  for i in $(seq 1 "$STREAM_DRAIN_MAX"); do
    n=$(curl -s --max-time 2 "http://127.0.0.1:$1/api/ready" | jq -r '.open_streams // 0' 2>/dev/null) || n=0
    [ -z "$n" ] && n=0
    if [ "$n" = 0 ]; then log "no open streams on :$1 after ${i}s"; return 0; fi
    sleep 1
  done
  log "still $n open stream(s) on :$1 after ${STREAM_DRAIN_MAX}s, stopping anyway"
}

drain_and_stop() {   # service port
  if [ -n "$(compose ps -q --status running "$1" 2>/dev/null)" ]; then
    compose exec -T "$1" touch "$DRAIN_FILE" 2>/dev/null || true
    sleep "$DRAIN_WAIT"   # Caddy stops sending new requests here
    wait_streams "$2"     # open answers finish streaming
    compose stop "$1"     # SIGTERM: uvicorn finishes in-flight requests (stop_grace_period 60 s)
  fi
  compose rm -f "$1" >/dev/null 2>&1 || true
}

# Keep the running image under a tag: once the build moves $APP_IMAGE, an untagged image cannot be re-tagged by id.
PREV_TAG="${APP_IMAGE%:*}:previous"
have_prev=0
if docker image inspect "$APP_IMAGE" >/dev/null 2>&1; then docker tag "$APP_IMAGE" "$PREV_TAG" && have_prev=1; fi
rollback() {
  log "FAILED: $1. Keeping the old container live."
  compose logs --tail 60 app-green >&2 || true
  compose rm -sf app-green >/dev/null 2>&1 || true
  if [ "$have_prev" = 1 ]; then docker tag "$PREV_TAG" "$APP_IMAGE" && log "restored $APP_IMAGE to the previous image"; fi
  exit 1
}

if [ "${SKIP_BUILD:-0}" = 1 ]; then   # restart / rollback from the admin dashboard: same image, fresh env
  docker image inspect "$APP_IMAGE" >/dev/null 2>&1 || { log "no image $APP_IMAGE to restart"; exit 1; }
  log "1/4 build skipped (SKIP_BUILD=1): restarting $APP_IMAGE"
else
  log "1/4 build"
  compose build app
fi
compose up -d redis || log "redis did not start: the app falls back to per-container caches"

log "2/4 start green on :$GREEN_PORT"
compose rm -sf app-green >/dev/null 2>&1 || true
compose up -d --no-build app-green || rollback "green did not start"
wait_ready "$GREEN_PORT" 90 || rollback "green not ready within 90s"
smoke "$GREEN_PORT" || rollback "smoke test failed on green"

log "3/4 replace blue on :$BLUE_PORT (traffic is on green meanwhile)"
drain_and_stop app "$BLUE_PORT"
compose up -d --no-build app
if ! wait_ready "$BLUE_PORT" 90 || ! curl -fsS --max-time 5 "http://127.0.0.1:$BLUE_PORT/api/health" >/dev/null; then
  log "FAILED: new blue not ready; green (same, smoke-tested image) keeps serving on :$GREEN_PORT"
  compose logs --tail 60 app >&2 || true
  exit 1
fi

log "4/4 retire green"
drain_and_stop app-green "$GREEN_PORT"
docker image prune -f >/dev/null 2>&1 || true
log "deploy ok: http://localhost:$BLUE_PORT serves the new version"
