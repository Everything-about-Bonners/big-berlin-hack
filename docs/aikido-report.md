# Aikido Security Scan Report

Scan executed via Aikido MCP (`@aikidosec/mcp`) local scanner engine on repository `Everything-about-Bonners/big-berlin-hack`.

## Executive Summary

- **Scanner**: Aikido Local Scanner (v1.0.163) via Aikido MCP Integration
- **Scan Scope**: 
  - Open Source Dependencies (`requirements.txt`, `requirements-dev.txt`, `pyproject.toml`)
  - Static Application Security Testing (SAST), IaC, and Secrets across 60 repository files (`.py`, `.js`, `.html`, `.css`, `.yml`, `.sh`, `Dockerfile`)
- **Posture**:
  - **Total Findings Detected**: 15 findings across 8 distinct categories
  - **Fixed / Triaged**: 3 findings resolved (Starlette CVEs fixed in #93, FastAPI upgraded in #93, Actions SHA pinning accepted in #95 / `docs/DECISIONS.md`)
  - **Tracked in Issues**: Tracked via GitHub issues (#197, #198, #199, #200, #201, #202, #205)

---

## 1. Open Source Dependency Findings (SCA)

| Package | Version | Vulnerability | Severity | Remediation | Status / Issue |
|---|---|---|---|---|---|
| `starlette` | `<1.10.0` | 3 CVEs (DoS / multipart parse) | Critical (9.8) | Upgraded to 1.10.0 | **Fixed** (#88, #93) |
| `fastapi` | `<0.165.0` | Upstream Starlette dependency | High | Upgraded to 0.165.0 | **Fixed** (#89, #93) |
| `fpdf2` | `2.8.2` | `AIKIDO-2025-10551` | Medium (6.0) | Upgrade to version 2.8.4 | **Open** (#197) |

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
   - **Tracked Issue**: #198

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
   - **Tracked Issue**: #199

### B. Backend & Operations Security (lane:core / lane:head)
4. **Potential file inclusion attack via reading file (LFI)**
   - **Rule ID**: `AIK_py_LFI`
   - **Severity**: Medium (50)
   - **Affected Files**:
     - `fixtures/stretch_metric.py:13`
     - `ops/dispatcher/dispatcher.py:292`
     - `ops/dispatcher/dispatcher.py:312`
   - **Risk**: Unsanitized paths passed into `open()` could allow local file inclusion.
   - **Remediation**: Sanitize paths and restrict reads to allowed subdirectories.
   - **Tracked Issue**: #200

### C. Web Frontend & Admin UI Security (lane:experience / lane:head)
5. **Using document write methods can lead to XSS attacks in ops/inbox**
   - **Rule ID**: `AIK_html_insecure-document-method`
   - **Severity**: High (80)
   - **Affected Files**:
     - `ops/inbox/index.html:130`
     - `ops/inbox/index.html:143`
   - **Risk**: Using `innerHTML` / `outerHTML` for dynamic template interpolation without complete escaping.
   - **Remediation**: Ensure all interpolated data uses `esc()` or safe DOM construction.
   - **Tracked Issue**: #201

6. **DOM Cross-Site Scripting (XSS) via jQuery Execution Sinks**
   - **Rule ID**: `AIK_jquery-insecure-method`
   - **Severity**: High (65)
   - **Affected Files**:
     - `web/app.js:366` (`hist.append(qEl, aEl)`)
     - `web/app.js:380` (`list.append(node)`)
   - **Risk**: Dynamic elements passed into jQuery `.append()` sink without explicit sanitization.
   - **Remediation**: Use native `textContent` or DOMPurify before appending nodes.
   - **Tracked Issue**: #202

### D. Secrets & Configuration (lane:proof)
7. **Identified Discord Client ID in documentation**
   - **Rule ID**: `discord-client-id`
   - **Severity**: Low (27)
   - **Affected File**: `docs/owners.json:23`
   - **Risk**: Exposed client application identifier.
   - **Remediation**: Review if Discord bot application ID should be moved to env configuration.
   - **Tracked Issue**: #205

---

## 3. How to Run Scans

The Aikido scan can be reproduced locally via the MCP tool or CLI runner:

```bash
# Using Aikido MCP runner
node scripts/run_aikido_scan.mjs
```
