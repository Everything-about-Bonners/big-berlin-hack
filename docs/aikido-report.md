# Aikido Security Scan Report

Scan executed via Aikido MCP (`@aikidosec/mcp`) local scanner engine on repository `Everything-about-Bonners/big-berlin-hack`.

## Executive Summary

- **Scanner**: Aikido Local Scanner (v1.0.163) via Aikido MCP Integration
- **Scan Scope**: 
  - Open Source Dependencies (`requirements.txt`, `requirements-dev.txt`, `pyproject.toml`)
  - Static Application Security Testing (SAST), IaC, and Secrets across 60+ repository files (`.py`, `.js`, `.html`, `.css`, `.yml`, `.sh`, `Dockerfile`)
- **Posture**:
  - **Total Findings Detected**: 15 findings across 8 distinct categories
  - **Fixed / Triaged**: 15 findings resolved or triaged (All 3 SCA dependencies resolved: Starlette CVEs and FastAPI upgraded in #93, fpdf2 upgraded in #210; 3rd party Actions SHA pinning triaged in #95 / `docs/DECISIONS.md`; DOM XSS in the team inbox tool (since moved out of this repo) resolved in #214/#215; jQuery sinks in web/app.js resolved in #202; all remaining SAST/IaC/Secrets findings resolved in #198, #199, #200, #205, #470)
  - **Tracked in Issues**: 0 active categories tracked in open GitHub issues

---

## 1. Open Source Dependency Findings (SCA)

| Package | Version | Vulnerability | Severity | Remediation | Status / Issue |
|---|---|---|---|---|---|
| `starlette` | `<1.10.0` | 3 CVEs (DoS / multipart parse) | Critical (9.8) | Upgraded to 1.10.0 | **Fixed** (#88, #93) |
| `fastapi` | `<0.165.0` | Upstream Starlette dependency | High | Upgraded to 0.165.0 | **Fixed** (#89, #93) |
| `fpdf2` | `2.8.2` | `AIKIDO-2025-10551` | Medium (6.0) | Upgrade to version 2.8.4 | **Fixed** (#197, #210) |

---

## 2. SAST, Secrets & IaC Findings

### A. CI/CD & Infrastructure Security (lane:head)
1. **GitHub Action actions/checkout persist Git credentials in workflow**
   - **Rule ID**: `AIK_yaml_actions_checkout_persist_credentials`
   - **Severity**: Low (30)
   - **Affected Files**:
     - `.github/workflows/ci.yml:15`
     - `.github/workflows/claude.yml:29`
     - `.github/workflows/needs-human-notify.yml:37`
   - **Risk**: Default `persist-credentials: true` leaves repository `GITHUB_TOKEN` in runner temp/git config, readable by subsequent steps.
   - **Remediation**: Explicitly set `persist-credentials: false` on checkout steps that do not push commits.
   - **Status**: **Fixed** (#198)

2. **3rd Party GitHub Actions should be pinned to commit SHA**
   - **Rule ID**: `AIK_yaml_github-workflow-action-commit-hash`
   - **Severity**: High (70)
   - **Affected Files**: `.github/workflows/claude.yml:35` (`anthropics/claude-code-action@v1`)
   - **Risk**: Supply chain attack risk if an action tag is compromised.
   - **Remediation**: Pinned commit SHAs documented in `docs/DECISIONS.md`.
   - **Status**: **Triaged & Documented** (#90, #95)

3. **Using unsafe GitHub Actions trigger may allow privilege escalation via CI/CD**
   - **Rule ID**: `AIK_yaml_github-workflow-pull-request-target`
   - **Severity**: High (70)
   - **Affected Files**:
     - `.github/workflows/needs-human-notify.yml:13` (`pull_request_target`)
     - `.github/workflows/needs-human-notify.yml:18` (`workflow_run`)
   - **Risk**: Elevated triggers can risk secret exposure if untrusted PR code is executed.
   - **Remediation**: Restrict checkout strictly to base repository ref without evaluating PR untrusted scripts.
   - **Status**: **Fixed** (#199)

### B. Backend & Operations Security (lane:core / lane:head)
4. **Potential file inclusion attack via reading file (LFI)**
   - **Rule ID**: `AIK_py_LFI`
   - **Severity**: Medium (50)
   - **Affected Files**:
     - `ops/dispatcher/dispatcher.py:909` (team tooling, moved out of this repo)
     - `ops/dispatcher/dispatcher.py:912`
     - `admin/server.py:100`
     - `admin/server.py:114`
   - **Risk**: Unsanitized paths passed into `open()` could allow local file inclusion.
   - **Remediation**: Sanitize paths and restrict reads to allowed subdirectories.
   - **Status**: **Fixed** (#200 for dispatcher; #470 for admin/server)

5. **Potential user input in HTTP request may allow SSRF attack**
   - **Rule ID**: `AIK_python_B310`
   - **Severity**: High (60)
   - **Affected Files**:
     - `admin/server.py:133`
   - **Risk**: User-controllable URL could lead to SSRF.
   - **Remediation**: Allowlist requests only to known safe base URLs.
   - **Status**: **Fixed** (#470)

### C. Web Frontend & Admin UI Security (lane:experience / lane:head)
6. **Using document write methods can lead to XSS attacks in ops/inbox** (team tooling, moved out of this repo)
   - **Rule ID**: `AIK_html_insecure-document-method`
   - **Severity**: High (80)
   - **Affected Files**:
     - `ops/inbox/index.html:130`
     - `ops/inbox/index.html:143`
   - **Risk**: Using `innerHTML` / `outerHTML` for dynamic template interpolation without complete escaping.
   - **Remediation**: Ensure all interpolated data uses `esc()` or safe DOM construction.
   - **Status**: **Fixed** (#201, #214, #215)

7. **DOM Cross-Site Scripting (XSS) via jQuery Execution Sinks**
   - **Rule ID**: `AIK_jquery-insecure-method`
   - **Severity**: High (65)
   - **Affected Files**:
     - `web/app.js:366` (`hist.append(qEl, aEl)`)
     - `web/app.js:380` (`list.append(node)`)
   - **Risk**: Dynamic elements passed into jQuery `.append()` sink without explicit sanitization.
   - **Remediation**: Use native `textContent` or DOMPurify before appending nodes.
   - **Status**: **Fixed** (#202)

### D. Secrets & Configuration (lane:proof)
8. **Identified Discord Client ID in documentation**
   - **Rule ID**: `discord-client-id`
   - **Severity**: Low (27)
   - **Affected File**: `docs/owners.json:23`
   - **Risk**: Exposed client application identifier.
   - **Remediation**: Review if Discord bot application ID should be moved to env configuration.
   - **Status**: **Fixed** (#205)

9. **Detected Generic API Key in tests**
   - **Rule ID**: `generic-api-key` and `generic-api-key-sensitive`
   - **Severity**: Low (27)
   - **Affected Files**:
     - `tests/test_admin.py:165`
     - `tests/test_admin.py:179`
   - **Risk**: Hardcoded keys could potentially expose access.
   - **Remediation**: Redact or use dummy values for generic API keys.
   - **Status**: **Fixed** (#470)

---

## 3. How to Run Scans

The Aikido scan can be reproduced locally via the MCP tool or CLI runner:

```bash
# Using Aikido MCP runner
node scripts/run_aikido_scan.mjs
```

---

## 4. Workflow for Closing AI Code Analysis Findings

**The Issue**: GitHub issues (#480-#494) that were closed manually were re-opened or re-flagged by subsequent Aikido scans.

**Root Cause**: The status sync between Aikido and GitHub is one-way from Aikido to the issue tracker. Aikido performs static code analysis; if a vulnerability remains in the codebase, the next scan will detect it again, regardless of whether the linked GitHub ticket was closed. Closing a GitHub issue does not inform Aikido's engine to suppress the finding.

**Resolution Workflow**:
To permanently suppress a false positive or won't-fix finding, you **must** use the `aikido_ignore_issue` MCP tool (or the Aikido UI) to mark the issue as ignored.
1. When a finding is detected by Aikido, determine if it should be fixed or ignored.
2. If it is a false positive or an accepted risk, call the `aikido_ignore_issue` MCP tool with the `issue_id` and a `reason`.
3. Only after Aikido registers the finding as ignored will it stop reporting the issue and allow the GitHub ticket to remain closed. (Aikido will automatically close the linked GitHub issue once the finding is ignored or resolved in its platform).
