#!/usr/bin/env bash
# Run the demo-flow load test at several user levels. Usage:
#   LOCUST=/path/to/locust loadtest/run.sh <label> [host] [levels...]
# Defaults: host http://127.0.0.1:8000 (the live container, each user with its own X-Forwarded-For), levels 10 50 100.
# Through the VM's Caddy (follows blue/green deploys): host https://127.0.0.1 with LOADTEST_SNI_HOST=<public host>
#   and WARMUP_HOST=http://127.0.0.1:8000. Requests from inside the VM are not rate limited (app/guard.py).
# Env: LOADTEST_DURATION (default 75s), LOADTEST_NEW_MAX (new, uncached questions per level, default 3),
#      LOADTEST_NEW_RATE (chance a question is new while budget lasts, default 0.1).
set -euo pipefail
cd "$(dirname "$0")"
label=${1:?label}; host=${2:-http://127.0.0.1:8000}; shift $(( $# >= 2 ? 2 : $# )) || true
levels=${*:-10 50 100}
LOCUST=${LOCUST:-locust}
mkdir -p results
echo "warm-up: asking each pool question once (fills the answer cache)"
python3 - "${WARMUP_HOST:-$host}" <<'PY'
import json, sys, urllib.request, concurrent.futures as cf
sys.path.insert(0, ".")
from questions import POOL
def ask(m):
    req = urllib.request.Request(sys.argv[1] + "/api/ask", data=json.dumps({"message": m}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)["mode"].get("gemini")
with cf.ThreadPoolExecutor(4) as ex:
    print(list(ex.map(ask, POOL)))
PY
prefixes=()
for u in $levels; do
  p="results/${label}_u${u}"
  echo "== $u users"
  $LOCUST -f locustfile.py --headless -u "$u" -r "$(( u / 10 > 1 ? u / 10 : 1 ))" -t "${LOADTEST_DURATION:-75s}" \
    -H "$host" --csv "$p" --only-summary >"$p.log" 2>&1 || true
  prefixes+=("$p")
  sleep 5
done
python3 summarize.py "${prefixes[@]}"
