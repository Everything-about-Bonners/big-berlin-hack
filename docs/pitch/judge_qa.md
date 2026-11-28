# Judge Q&A Cheat Sheet

## 1. Privacy by Design
* **How do you handle sensitive user data (PII)?**
  * **Strict Data Segregation:** We use a two-step process. General information (like names or cities) is processed by the AI to build the checklist. Highly sensitive data—such as passport numbers or religion—**never touches the LLM**.
  * **Secure Collection:** Sensitive fields are collected on a secure, local case page that is unlocked via **Vonage 2FA SMS**. This ensures privacy is built-in from the ground up.
  * **Partial Updates:** Only non-sensitive keys are mapped by Gemini.

## 2. Answer Accuracy & Hallucination Prevention
* **How do you ensure the AI doesn't give wrong advice?**
  * **Grounded Generation:** Gemini doesn't answer from its raw training data. We use **Tavily** to fetch information exclusively from official pages, and Gemini writes the checklist strictly based on that retrieved text.
  * **Code Overrides AI:** Crucial logic isn't left to the LLM. 
    * If Gemini hallucinated a checklist item without a matching source, our code drops it.
    * Deadlines (like the 14-day limit for Anmeldung) and deterministic rules are computed purely in code, guaranteeing legal accuracy.

## 3. Sources & Transparency
* **Where does the information come from?**
  * **Official First:** Tavily prioritizes government domains strictly defined in our `docs/amtshelfer.md` allowlist (e.g., `service.berlin.de`).
  * **Direct Citations:** Every step on the checklist links directly to its source.
  * **Fallback Transparency:** If we must fall back to the open web because official pages lack the info, the UI clearly labels the source as "not an official site".

## 4. Scaling & Performance 
* **How does BureauCat scale with many users?**
  * **Streaming Architecture:** We use `streamGenerateContent` (SSE) and NDJSON. Users see the first checklist item instantly while the rest streams in. 
  * **Shared Caching:** Identical questions bypass the LLM. We have a 24-hour cache for exact queries and a 6-hour cache for similar situations (city, service, language) stored in SQLite/Redis. 
  * **Optimized Model Selection:** We turn "thinking" off and use `gemini-3.5-flash-lite` for initial request understanding, heavily reducing processing times.
  * **Performance Metrics (Live Load Test):**
    * **First checklist item:** 3.5 s (p50)
    * **Full answer generation:** 5.4 s (p50)
    * **Cached response:** 0.05 s
    * **Zero-downtime Deployments:** Over 9,800 background writes to ClickHouse and Caddy blue/green deploys achieved with 0 failures during our scale tests.
