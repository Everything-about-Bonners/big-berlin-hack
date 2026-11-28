# Partner tech notes

Facts collected 25–27 Nov 2026 from partner sites and the hackathon page. Credits unlock
at venue check-in. **Verify endpoints in the official docs before coding.** Agents: add
every gotcha you hit to the right section.

Hackathon rule: use at least 4 partner technologies. Ask in Discord whether track
partners (Distil Labs, Qontext, Reonic, F13) count; plan 4 from the list below to be safe.

## Google DeepMind (Gemini) — co-host
- Docs: https://ai.google.dev
- Multimodal input (image, video, audio, PDF), long context, function calling, search grounding.
- Live API: real-time two-way audio/video. Concurrency limits apply.
- Free tier in AI Studio. Env: `GEMINI_API_KEY`.

## Gradium — realtime voice (side prize: Best use of voice, €500 + 1M credits)
- Docs: https://gradium.ai (pricing: https://gradium.ai/pricing)
- Streaming STT/TTS, live voice-to-voice translation, voice cloning (~10 s sample),
  voice design from a prompt, on-device TTS, 8 kHz telephony filter.
- Languages: EN, FR, ES, PT, DE.
- Free: 45k credits/month (TTS 1 credit/char, STT 3 credits/sec). Claim 100k on Gradium Discord.
- Env: `GRADIUM_API_KEY`.

## Vonage — comms APIs (side prize: Lock It Down with 2FA)
- Docs: https://developer.vonage.com
- Voice (WebSocket audio streaming into AI), Messages (SMS/WhatsApp/RCS), Verify (2FA), Video.
- Trial: €2 credit. **Trial SMS/calls only reach verified numbers** → needs-human to add numbers.
- Voice webhooks need a public HTTPS URL → needs a deployed backend.
- 2FA challenge needs: trigger → OTP via Vonage → code check → access granted/denied.
- Network APIs (SIM swap, location) need operator approval: skip.
- Verify v2 / Messages want `to` in E.164 **without** `+`/`00` (`vonage._e164` normalises). Verify v2 answers 409 while an earlier request to the same number is still open; we cancel it (`DELETE /v2/verify/{id}`) and retry once.
- Env: `VONAGE_API_KEY`, `VONAGE_API_SECRET`, `VONAGE_APPLICATION_ID`, `VONAGE_PRIVATE_KEY_PATH`.

## Tavily — web search for agents (side prize: Best use of Tavily)
- Docs: https://docs.tavily.com
- Endpoints: Search, Extract, Crawl, Map, Research. MCP server available.
- Free: 1,000 credits/month, no card. Env: `TAVILY_API_KEY`.

## ClickHouse — real-time analytics DB (side prize: $1k credits + €500)
- Docs: https://clickhouse.com/docs
- Column-store OLAP, vector distance functions, MCP server; owns Langfuse (LLM tracing).
- Cloud trial: $300 / 30 days; or run open source locally/in Docker.
- Env: `CLICKHOUSE_HOST`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`.

## Aikido — security scanning (side prize: Most Secure Build, €1,000)
- https://www.aikido.dev — free plan (2 users, 10 repos).
- Connect the GitHub repo, scan, fix findings.
- Submission needs a **screenshot of the security report showing number and categories of issues**.

## Distil Labs — small-model fine-tuning (track "Going Offline", €2,500)
- https://www.distillabs.ai — $200 credits at signup (no card); top-ups on request.
- Flow: task description + a few dozen examples → teacher model makes synthetic data →
  fine-tune ~350M (classification, phone-sized) to ~4B (voice / longer outputs) → download, run locally.
- To enter: use the trained model in the demo AND show it beats the base model on held-out examples.
- Start the first training run early Saturday; build the app while it trains.

## Qontext — context repository (track "Brand as Software")
- https://qontext.ai — company knowledge as versioned files; API, MCP server, CLI.

## Reonic — software for solar/heat-pump installers (track, brief TBA)
- REST API v3 + HMAC-signed webhooks: https://docs.reonic.com/docs/en/dev-documentation

## F13 — text-to-editable-SVG visuals (track, brief TBA)
- https://f13.com — API waitlisted; expect access at the venue.
