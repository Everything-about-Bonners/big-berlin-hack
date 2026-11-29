#!/usr/bin/env bash
# End-to-end smoke test of the demo flow: ask -> form schema -> form post -> pdf -> verify.
# Usage: scripts/smoke.sh <base-url>
# The verify step runs only when /api/health reports vonage in stub mode, or when
# SMOKE_VERIFY_PHONE is set (live mode sends a real SMS to that number).
set -euo pipefail

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 <base-url>"
    exit 1
fi

BASE_URL="${1%/}" # remove trailing slash
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FIXTURE_FILE="$DIR/../fixtures/demo_case.json"

if [ ! -f "$FIXTURE_FILE" ]; then
    echo "Error: Fixture file not found at $FIXTURE_FILE"
    exit 1
fi

# Ensure jq is available
if ! command -v jq >/dev/null 2>&1; then
    echo "Error: jq is required but not installed."
    exit 1
fi

TEMP_DIR=$(mktemp -d)
trap 'rm -rf "$TEMP_DIR"' EXIT

ASK_PAYLOAD_FILE="$TEMP_DIR/ask.json"
jq '{message: .message, move_in_date: .move_in_date}' "$FIXTURE_FILE" > "$ASK_PAYLOAD_FILE"

FORM_FIELDS_PAYLOAD_FILE="$TEMP_DIR/form.json"
jq '{fields: .fields}' "$FIXTURE_FILE" > "$FORM_FIELDS_PAYLOAD_FILE"

echo "Running smoke tests against ${BASE_URL}..."
echo "---"

pass_count=0
fail_count=0
current_out_file=""

run_step() {
    local step_name="$1"
    local method="$2"
    local url="$3"
    local data_file="${4:-}"
    
    echo -n "Step: $step_name ... "
    
    current_out_file="$TEMP_DIR/out_$pass_count.json"
    local status_code
    
    # Timeouts so a stuck upstream (Gemini, Tavily) turns into "fail (got 000)" instead of a hang.
    local curl_cmd=(curl -s --connect-timeout 5 --max-time 30 -o "$current_out_file" -w "%{http_code}" -X "$method" "$url")
    if [ -n "$data_file" ]; then
        curl_cmd+=(-H "Content-Type: application/json" -d "@$data_file")
    fi
    
    status_code=$("${curl_cmd[@]}" || true)
    status_code="${status_code:-000}"
    
    if [ "$status_code" = "200" ]; then
        echo "pass"
        pass_count=$((pass_count + 1))
        return 0
    else
        echo "fail (expected 200, got $status_code)"
        cat "$current_out_file" 2>/dev/null || true
        echo
        fail_count=$((fail_count + 1))
        return 1
    fi
}

# 1. GET /api/health
run_step "GET /api/health" "GET" "${BASE_URL}/api/health" || exit 1
vonage_mode=$(jq -r '.integrations.vonage // "unknown"' "$current_out_file" 2>/dev/null || echo "unknown")

# 2. POST /api/ask
run_step "POST /api/ask" "POST" "${BASE_URL}/api/ask" "$ASK_PAYLOAD_FILE" || exit 1
case_id=$(jq -r '.case_id' "$current_out_file")
form_id=$(jq -r '.form_id' "$current_out_file")

if [ -z "$case_id" ] || [ "$case_id" = "null" ]; then
    echo "Failed to extract case_id from /api/ask response"
    exit 1
fi
if [ -z "$form_id" ] || [ "$form_id" = "null" ]; then
    echo "Failed to extract form_id from /api/ask response"
    exit 1
fi

# 3. GET /api/forms/{form_id}
run_step "GET /api/forms/${form_id}" "GET" "${BASE_URL}/api/forms/${form_id}" || exit 1

# 4. POST /api/cases/{case_id}/form
run_step "POST /api/cases/${case_id}/form" "POST" "${BASE_URL}/api/cases/${case_id}/form" "$FORM_FIELDS_PAYLOAD_FILE" || exit 1

# 5. GET /api/cases/{case_id}/pdf
run_step "GET /api/cases/${case_id}/pdf" "GET" "${BASE_URL}/api/cases/${case_id}/pdf" || exit 1

# 6. POST /api/verify/start
# Only hit Verify when it cannot send a real SMS: in stub mode, or with an explicit
# SMOKE_VERIFY_PHONE (a number the operator owns). Never use a hard-coded number in live mode.
skip_count=0
verify_phone=""
if [[ "$vonage_mode" == stub* ]]; then
    verify_phone="+49000000000" # placeholder, stub mode never sends anything
elif [ -n "${SMOKE_VERIFY_PHONE:-}" ]; then
    verify_phone="$SMOKE_VERIFY_PHONE"
fi

if [ -n "$verify_phone" ]; then
    VERIFY_PAYLOAD_FILE="$TEMP_DIR/verify.json"
    jq -n --arg case_id "$case_id" --arg phone "$verify_phone" --arg username "smoketest_user" --arg password "smoketest_pass" '{case_id: $case_id, phone: $phone, username: $username, password: $password}' > "$VERIFY_PAYLOAD_FILE"
    run_step "POST /api/verify/start" "POST" "${BASE_URL}/api/verify/start" "$VERIFY_PAYLOAD_FILE" || exit 1
else
    echo "Step: POST /api/verify/start ... skip (vonage ${vonage_mode} — real SMS; set SMOKE_VERIFY_PHONE to run it)"
    skip_count=$((skip_count + 1))
fi

echo "---"
echo "Smoke test completed: $pass_count passed, $fail_count failed, $skip_count skipped"

if [ "$fail_count" -gt 0 ]; then
    exit 1
fi
exit 0
