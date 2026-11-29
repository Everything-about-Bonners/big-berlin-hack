# Audit of recurring Aikido vulnerabilities (#480-#493)

## Status
**Blocked.** MCP permissions are disabled for the `Everything-about-Bonners` workspace. We cannot retrieve the open issues from the Aikido feed using `aikido_issues_list`. 
A new `needs-human` issue (#545) has been created to request the Aikido admin to enable MCP permissions, as the previous issue (#531) was mistakenly closed by a human who thought it was related to API keys.

## Local Git Verification
While we cannot access the Aikido feed to see why the issues persist, we verified that the code changes intended to fix issues #480-#493 **are present** on the `main` branch. 

Relevant commits that applied the fixes:
- `c19a98c`: Fixes for #482, #489, #491, #493 (rate limits, bounded inputs, bounded dicts)
- `37a1145`: Fixes for #480, #485, #486, #487 (access checks for follow-up API)
- `0b2a636`: Fixes for #482, #488, #489 (PBKDF2 rounds, API action limits)
- `71b61dc`: Regression tests for #480-#493
- `ec79d48`: Fixes for SSRF, LFI, and dummy keys (#501, related to #490-#492)

Furthermore, running the local Aikido scan via `node scripts/run_aikido_scan.mjs` yields **only 1 issue** (`3rd party Github Actions should be pinned`), confirming that the codebase itself is currently free of the #480-#493 vulnerabilities.

## Potential Root Causes
Since the code is secure, the reason the vulnerabilities are "still appearing in the scan" in the Aikido UI could be:
1. **Branch mismatch:** The Aikido platform might be scanning a different branch or an older commit.
2. **Missing re-scan:** The platform might not have triggered a full re-scan after the commits were merged.
3. **Improper resolution status:** The issues were marked closed manually in GitHub or Aikido, but Aikido reopened them during a routine scan of an older state.
4. **False positives due to rule caching:** The Aikido UI might be lagging or misattributing the fixes.

Once MCP permissions are granted, we can pull the live open issues from the feed to cross-reference them and pinpoint the exact cause.
