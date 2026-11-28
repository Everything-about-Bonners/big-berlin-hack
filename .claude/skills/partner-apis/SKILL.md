---
name: partner-apis
description: Facts, credits, env var names and gotchas for the hackathon partner APIs (Gemini, Gradium, Vonage, Tavily, ClickHouse, Aikido, Distil Labs, Qontext, Reonic, F13). Use before writing code that calls any of them.
---
Read `docs/partners/README.md`. It holds the shared, tool-agnostic notes for every partner.

- Check the official docs linked there before relying on an endpoint shape.
- When you learn a new gotcha (auth quirk, rate limit, blocked domain), add it to that file in your PR.
- Env var names must match `.env.example`.
