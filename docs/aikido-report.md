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

3. **Insecure CI/CD Pipeline (@claude workflow execution on untrusted events)**
   - **Rule ID**: `AI Code Analysis: Insecure CI/CD Pipeline` (#481 / #539)
   - **Severity**: High
   - **Affected File**: `.github/workflows/claude.yml`
   - **Risk**: Untrusted PR or issue comments triggering the `@claude` workflow with access to the `CLAUDE_CODE_OAUTH_TOKEN` secret.
   - **Remediation**: Restrict `@claude` workflow trigger condition to `OWNER`, `MEMBER`, and `COLLABORATOR` associations.
   - **Status**: **Fixed on main** (`e6d4211`). Platform suppression in Aikido feed blocked on MCP permissions (#545).

*All other historical SAST, Secrets, and IaC findings (including LFI, SSRF, DOM XSS, exposed credentials, and privileged CI triggers) have been successfully resolved and no longer appear in the scan.*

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
