# Needs human

Fallback list for agents that cannot open issues or add labels (see AGENTS.md §4).
Preferred: an issue with the `needs-human` label. Changes to this file on `main`
are also posted to Discord.

<!--
## [open] Test Vonage OTP on a real phone (#14)
- Why agent can't: sandbox has no phone; trial account only sends to verified numbers
- Steps: 1) add your number in Vonage dashboard → Test numbers 2) open /login 3) ...
- Expected: SMS with 6-digit code within 10 s, login succeeds
- Blocks: PR #21
-->

## [open] Verify live Gemini API prompt mapping for new services and city extraction (#110)
- Why agent can't: Gemini prompt changes require a human to verify the output matches expectations against the live API, as tests currently only cover the stub behavior.
- Steps: Run the app with `AMTSHELFER_ALLOW_STUBS=0` (or ensure Gemini API key is set and live), then send questions like "I have a new baby, how do I get kindergeld?", "I need help with rent", and "I moved from Munich to Berlin, how do I register?". Check if the correct service (`kindergeld`, `wohngeld`, `anmeldung`) and city are extracted.
- Expected: The live Gemini API should correctly extract the service and city for these queries as the updated `gemini.understand` specifies.
- Blocks: PR #110
