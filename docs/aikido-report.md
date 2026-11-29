# Aikido Security Scan Report

Scan executed via Aikido MCP (`@aikidosec/mcp`) local scanner engine on repository `Everything-about-Bonners/big-berlin-hack`.

## Executive Summary

- **Scanner**: Aikido Local Scanner (v1.0.163) via Aikido MCP Integration
- **Scan Scope**: 
  - Open Source Dependencies (`requirements.txt`, `requirements-dev.txt`, `pyproject.toml`)
  - Static Application Security Testing (SAST), IaC, and Secrets across repository files (`.py`, `.js`, `.html`, `.css`, `.yml`, `.sh`, `Dockerfile`)
- **Posture**:
  - **Total Findings Detected**: 1 finding across 1 active category.
  - **Fixed / Triaged**: 1 finding triaged (3rd party Actions SHA pinning triaged in `docs/DECISIONS.md`). All other historical findings (14+ findings including SCA dependencies, LFI, SSRF, XSS, and hardcoded secrets) have been fully resolved.
  - **Tracked in Issues**: 0 active categories tracked in open GitHub issues.

---

## 1. Open Source Dependency Findings (SCA)

*No active findings.* All dependencies are up to date and secure.

---

## 2. SAST, Secrets & IaC Findings

### A. CI/CD & Infrastructure Security (lane:head)
1. **3rd Party GitHub Actions should be pinned to commit SHA**
   - **Rule ID**: `AIK_yaml_github-workflow-action-commit-hash`
   - **Severity**: High (70)
   - **Affected Files**: `.github/workflows/claude.yml:39` (`anthropics/claude-code-action@v1`)
   - **Risk**: Supply chain attack risk if an action tag is compromised.
   - **Remediation**: Pinned commit SHAs documented in `docs/DECISIONS.md`. This finding is explicitly triaged and accepted by the CI scanner.
   - **Status**: **Triaged & Documented** (#90, #95)

*All other historical SAST, Secrets, and IaC findings (including LFI, SSRF, DOM XSS, exposed credentials, and privileged CI triggers) have been successfully resolved and no longer appear in the scan.*

---

## 3. How to Run Scans

The Aikido scan can be reproduced locally via the MCP tool or CLI runner:

```bash
# Using Aikido MCP runner
node scripts/run_aikido_scan.mjs
```
