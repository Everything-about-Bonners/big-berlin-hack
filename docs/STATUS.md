# Status

One line per merged PR: what now works end to end. Newest on top.
The demo owner reads this every hour to decide what goes into the demo.

- 15:05 #34 CI secret scanning: gitleaks config + workflow ready (`.gitleaks.toml`, staged at `ops/ci/secrets.yml`); main passes with 0 leaks. Not active in CI until the bot token gets `workflow` scope.
- 14:30 #3 Kickoff skeleton: FastAPI + static UI on :8000. The whole demo slice (ask → sourced checklist → form → PDF preview → stub SMS code → secure fields) runs end to end on stubs; no partner API is live yet.
<!-- - 13:40 #14 Vonage Verify flow sends + checks OTP (tested by human on real phone) -->
