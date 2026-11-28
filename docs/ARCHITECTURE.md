# Architecture (fill in Saturday before splitting work)

Goal of this file: let 3–5 humans and their agents build in parallel without
merge conflicts. Define module boundaries and the contracts between them FIRST,
commit stubs that satisfy the contracts, then build behind them.

## Modules and owners
| Module | Path | Human owner | Usual agent tool | Notes |
|---|---|---|---|---|
| frontend |  |  |  |  |
| backend/api |  |  |  |  |
| voice/telephony |  |  |  |  |
| ml/model |  |  |  |  |
| data/analytics |  |  |  |  |

## Contracts
<!-- HTTP endpoints, event payloads, function signatures between modules.
     Changing anything here = separate PR reviewed by both module owners. -->

### Example
`POST /api/events`
```json
{ "type": "string", "ts": "ISO-8601", "payload": {} }
```

## Deployment
- Public URL (needed for webhooks):
- How to deploy:
- Who can deploy:

## Environment variables
See `.env.example`. Real values live only in each tool's secret store and the deploy target.
