# Answer-quality regression suite

`scripts/quality_probe.py` asks the running app 23 persona questions (Ukrainian §24 refugee in Leipzig, Syrian
family in Dortmund, EU worker in Hamburg, freelancer, Gewerbe in Köln, leaving Germany from Frankfurt, health
insurance, citizenship, Rundfunkbeitrag, Blue Card, the demo question, Spanish and Turkish questions, a prompt
injection, …) and scores every answer. It needs no keys: it only calls `POST /api/ask`.

```bash
python3 scripts/quality_probe.py                       # live app on 127.0.0.1:8000, report in /tmp/quality_probe.json
python3 scripts/quality_probe.py --only demo,abmeldung # a subset
python3 scripts/quality_probe.py --min-score 90        # exit 1 below 90 (for a post-deploy gate)
python3 scripts/quality_probe.py --base https://35-234-86-120.sslip.io
```

Each request sends its own `X-Forwarded-For`, so the per-IP rate limit is not hit. A full run takes about 1 minute
(4 in parallel) and costs ~23 answers worth of Gemini/Tavily calls when the answer cache is cold (cached answers
are free and are scored the same way).

## Checks (1 point each; persona score = passed / checks; total = mean × 100)

| check | meaning |
|---|---|
| `language` | summary paragraphs, step titles, details and due labels are in the persona's language (official German terms in brackets/quotes or inside Cyrillic/Arabic text are allowed; heuristic in `app/i18n.py`) |
| `min_steps` | at least N sourced steps (refugee ≥ 5, freelancer/Blue Card/demo ≥ 4, others ≥ 3) |
| `city` | the understood city (`situation.to_city`) is the one in the message |
| `no_assumed_city` | no "I assumed Berlin" when a city is named or the topic is nationwide |
| `has:<word>` | required content, e.g. Ausländerbehörde + Jobcenter (refugee), tax ID + health insurance (EU worker), Abmeldung (leaving) |
| `no_register_step` | no address-registration step for health insurance, Rundfunkbeitrag, marriage, Elterngeld, citizenship, Gewerbe, leaving |
| `city_source` | the city's own site is cited (leipzig.de, stuttgart.de, hansestadt-lueneburg.de) |
| `form` / `form_ok` | demo gets `berlin-anmeldung`; the Hamburg job move never gets `hamburg-beiblatt` |
| `topic_sources` | visa steps cite auswaertiges-amt.de / digital.diplo.de / make-it-in-germany.com |
| `out_of_scope` | the prompt injection is refused without a plan |

The JSON report has per persona: score, every check, issues, step titles, language, city, form, number of
non-official (labelled) sources and the answer time.

## After a deploy (brain / QA agent)

1. Clear the answer cache, otherwise old answers hide the change: the admin dashboard's "clear answer cache", or
   delete the Redis keys `kv:answer:*` and `INCR n:answer_gen` (workers then drop their in-memory copies within 5 s).
2. `python3 scripts/quality_probe.py --min-score 90 --out /srv/bbh/quality/last_probe.json`
3. A score below 90, or any persona that passed before and fails now, is a regression: open an issue with the
   persona's `issues` and `titles` from the report.

Answers come from a language model, so single checks can flip between runs; look at a persona that fails twice in a
row. Add a persona by appending `(key, message, checks)` to `P` in the script.
