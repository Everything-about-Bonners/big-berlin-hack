# Status

One line per merged PR: what now works end to end. Newest on top.
The demo owner reads this every hour to decide what goes into the demo.

- 14:40 #33 `scripts/smoke.sh` checks the public URL `/api/health` (`--require-live` for demo readiness); uptime workflow (staged in `.github/workflows-pending/`, not active until the token gets workflow scope) runs it every 15 min and opens "Public URL down" on failure.
- 14:30 #3 Kickoff skeleton: FastAPI + static UI on :8000. The whole demo slice (ask → sourced checklist → form → PDF preview → stub SMS code → secure fields) runs end to end on stubs; no partner API is live yet.
<!-- - 13:40 #14 Vonage Verify flow sends + checks OTP (tested by human on real phone) -->
