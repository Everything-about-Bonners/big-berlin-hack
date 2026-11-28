#!/usr/bin/env bash
# Smoke check of the PUBLIC URL (through Caddy): GET /api/health.
# Usage: scripts/smoke.sh [--require-live] [BASE_URL]
#   default BASE_URL: https://35-234-86-120.sslip.io
#   --require-live: also fail unless every integration is "live" (demo readiness).
# Exits 0 when healthy, non-zero otherwise. Used by .github/workflows/uptime.yml.
set -euo pipefail

require_live=0
base_url="https://35-234-86-120.sslip.io"
for arg in "$@"; do
  case "$arg" in
    --require-live) require_live=1 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    -*) echo "smoke: unknown option $arg" >&2; exit 2 ;;
    *) base_url="$arg" ;;
  esac
done
base_url="${base_url%/}"
url="$base_url/api/health"

echo "smoke: GET $url"
if ! body=$(curl -fsS --max-time 10 "$url"); then
  echo "FAIL: request to $url failed (down, TLS/DNS error, non-2xx or timeout)" >&2
  exit 1
fi

REQUIRE_LIVE="$require_live" python3 -c '
import json, os, sys

require_live = os.environ["REQUIRE_LIVE"] == "1"
expected = {"gemini", "tavily", "vonage", "clickhouse"}
try:
    data = json.loads(sys.stdin.read())
except ValueError as e:
    print(f"FAIL: response is not JSON ({e})")
    sys.exit(1)
if not isinstance(data, dict):
    print("FAIL: response is not a JSON object")
    sys.exit(1)

ok = True
status = data.get("status")
print(f"status: {status}")
if status != "ok":
    print(f"FAIL: status is {status!r}, expected \"ok\"")
    ok = False

integ = data.get("integrations")
if not isinstance(integ, dict):
    print("FAIL: integrations missing or not an object")
    sys.exit(1)
for name in sorted(integ):
    print(f"  {name}: {integ[name]}")
keys = set(integ)
if keys != expected:
    missing, extra = sorted(expected - keys), sorted(keys - expected)
    print(f"FAIL: integrations keys mismatch (missing={missing}, unexpected={extra})")
    ok = False

if require_live:
    not_live = sorted(k for k in expected if integ.get(k) != "live")
    if not_live:
        print("FAIL: not live: " + ", ".join(not_live))
        ok = False

print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
' <<<"$body"
