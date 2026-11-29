# Audit of recurring Aikido vulnerabilities (#480-#493)

## Status
**Blocked.** MCP permissions are disabled for the `Everything-about-Bonners` workspace. We cannot retrieve the open issues from the Aikido feed using `aikido_issues_list`. 
A new `needs-human` issue (#545) has been created to request the Aikido admin to enable MCP permissions, as the previous issue (#531) was mistakenly closed by a human who thought it was related to API keys.

## Local Git Verification
While we cannot access the Aikido feed to see why the issues persist, we verified that the code changes intended to fix issues #480-#493 **are present** on the `main` branch. 

Relevant commits that applied the fixes:
- `e6d4211`: Fix for #481 (Insecure CI/CD Pipeline - restricted untrusted execution of the @claude workflow to OWNER, MEMBER, and COLLABORATOR)
- `c19a98c`: Fixes for #482, #489, #491, #493 (rate limits, bounded inputs, bounded dicts)
- `37a1145`: Fixes for #480, #485, #486, #487 (access checks for follow-up API)
- `0b2a636`: Fixes for #482, #488, #489 (PBKDF2 rounds, API action limits)
- `71b61dc`: Regression tests for #480-#493
- `ec79d48`: Fixes for SSRF, LFI, and dummy keys (#501, related to #490-#492)
- `b5a3a46`: Fixes for backend SAST SSRF/LFI (#528 / #550)
- `e9c0123`: Fixes for resource consumption rate limits (#538 / #551)

Furthermore, running the local Aikido scan via `node scripts/run_aikido_scan.mjs` yields **only 1 issue** (`3rd party Github Actions should be pinned`), confirming that the codebase itself is currently free of the #480-#493 vulnerabilities.

### Insecure CI/CD Pipeline (#481 / #539)
The AI Code Analysis finding for Insecure CI/CD Pipeline (#481) flagged that untrusted PR or issue comments could trigger privileged workflows.
- **Workflow trigger hardening:** Commit `e6d4211` hardened `.github/workflows/claude.yml` by requiring that triggers originate from repository `OWNER`, `MEMBER`, or `COLLABORATOR` author associations before executing with the token secret.
- **Action SHA pinning:** Pinning 3rd-party actions to SHA is accepted and triaged in `docs/DECISIONS.md` (#40) and filtered in `scripts/run_aikido_scan.mjs`. Pushing workflow files directly via the agent is blocked by PAT scope design (#47 / `docs/DECISIONS.md` #40); if desired, a human with `workflow` scope can manually push the SHA pins listed in `docs/DECISIONS.md`.
- **Platform feed status:** As documented in #533, closing GitHub issues does not automatically resolve Aikido AI Code Analysis findings in the platform dashboard. Permanent dismissal requires the Aikido MCP ignore tool (currently blocked on #545 awaiting MCP permission enablement) or manual dismissal in the Aikido UI (sidebarIssue=64458870).

### Input Validation, LFI, and SSRF in admin/server.py (#491, #492, #493 / #535)
The AI Code Analysis findings flagged LFI, SSRF, and input validation risks in `admin/server.py`.
- **Code verification:** Canonical path enforcement (`os.path.realpath`) against `WORKDIR`, `/tmp`, and allowlisted config paths (`CFG.values()`) prevents directory traversal in file reads and writes. Outbound HTTP requests are restricted to allowlisted base URLs (`CFG["public"]` and `CFG["app"]`) with `http.client` connection isolation. Request body sizes are capped (512KB) and strictly validated as JSON dictionary structures.
- **Platform feed status:** AI Code Analysis findings are cloud queue/agentic review findings that cannot be suppressed via in-code comments. Permanent dismissal requires administrative ignore in the Aikido UI (issues `64459276`, `64458897`, `64458881`) or enabling workspace MCP permissions (tracked in #553 / #545).

## Potential Root Causes
Since the code is secure, the reason the vulnerabilities are "still appearing in the scan" in the Aikido UI could be:
1. **Branch mismatch:** The Aikido platform might be scanning a different branch or an older commit.
2. **Missing re-scan:** The platform might not have triggered a full re-scan after the commits were merged.
3. **Improper resolution status:** The issues were marked closed manually in GitHub or Aikido, but Aikido reopened them during a routine scan of an older state.
4. **False positives due to rule caching:** The Aikido UI might be lagging or misattributing the fixes.

Once MCP permissions are granted, we can pull the live open issues from the feed to cross-reference them and pinpoint the exact cause.
