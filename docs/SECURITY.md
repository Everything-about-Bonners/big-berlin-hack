# Security Posture: BureauCat

This document summarizes the security practices and architecture of the BureauCat project, aiming for the "Most Secure Build" side prize.

## Zero High/Critical Findings Goal
Our objective is to maintain a zero-tolerance policy for high and critical vulnerabilities. This is continuously verified via Aikido security scans, which check our dependencies, infrastructure as code, and source code.

## HTTP Security Headers
The application enforces strict security headers to protect users:
- **Strict-Transport-Security (HSTS):** Enforces HTTPS connections.
- **X-Content-Type-Options:** Set to `nosniff` to prevent MIME type sniffing.
- **Content-Security-Policy (CSP):** `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'` prevents unauthorized code execution and XSS.
- **Referrer-Policy:** `strict-origin-when-cross-origin` protects sensitive URL parameters.

### Role of Caddy and FastAPI
These headers are primarily configured at the edge by **Caddy** (`/etc/caddy/Caddyfile` on the VM), which acts as the reverse proxy for the FastAPI application. Caddy manages TLS termination, sets these security headers, and handles HTTP to HTTPS redirects. 
As an additional layer of defense in depth, the **FastAPI application** (`app/main.py`) also includes a middleware that explicitly sets these security headers on all responses, ensuring they are present even if Caddy's configuration changes or when the application is run directly during testing or local development.

## Data Protection and Privacy
- **Sensitive Fields:** Fields marked as `sensitive: true` (e.g., `id_number`, `religion`) are rejected by the form generation endpoints and are never written into the generated PDFs. They are only accepted via secure endpoints requiring 2FA tokens and are never passed to external LLM providers (e.g., Gemini).
- **Phone Numbers:** Used exclusively for Vonage 2FA and SMS reminders, and are never logged or exposed in API errors.
- **Token Security:** Case tokens are HMAC-signed and required for any operations accessing sensitive form data or PDFs after a phone number is bound to the case.
