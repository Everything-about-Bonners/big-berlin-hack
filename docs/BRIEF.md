# Brief: BureauCat

## One sentence
BureauCat is an AI agent for German bureaucracy: describe your situation in one sentence, get a
**sourced personal checklist** with deadlines and a **pre-filled official form** to review. You sign
and submit it yourself; the agent never submits anything.

Inspired by Ukraine's Diia.AI, but for Germany, where there are no state registers to plug into.
BureauCat works from public official pages and the user's own words.

## User and problem
- **Who exactly:** people who just moved to or within Berlin, especially newcomers from abroad who
  don't read German bureaucratic language. Demo persona: Olena (invented), who moved from Bonn to Berlin.
- **How often / how bad:** **186,222 people moved to Berlin in 2024** (Amt für Statistik
  Berlin-Brandenburg, press release 18.07.2025, https://www.statistik-berlin-brandenburg.de/106-2025).
  Every one of them must register within **14 days** of moving in
  (https://service.berlin.de/dienstleistung/120686/). Registering late is an offence with a fine of up
  to **€1,000** (§ 54 BMG). Berlin's online Anmeldung needs BundID plus an eID card, and it does **not**
  work with the electronic residence permit (eAT), so many non-EU newcomers still have to deal with
  the paper form.
- **What they do today:** they google, read service.berlin.de in German, ask friends or expat
  forums, and fill in a German PDF by hand. They often forget the landlord confirmation
  (Wohnungsgeberbestätigung), which is mandatory; a rental contract does not replace it.
- *Note for the pitch:* don't pitch appointment scarcity. Berlin reports that 100% of appointment
  requests were served within 14 days in March 2026
  (https://www.berlin.de/rbmskzl/aktuelles/pressemitteilungen/2026/pressemitteilung.1671216.php).
  Pitch understanding, completeness and the deadline instead.

## Track
- **Track entered:** our own custom challenge (no track brief).
- **Scoring we optimise for (main jury):** creativity, technical complexity, and effective use of
  partner tech (at least 4). No published weights, so we treat the three as equal.
  - Creativity: Diia.AI for Germany, and every claim carries a source and an "as of" date.
  - Complexity: an agent pipeline (understand, search, cite, map to form), privacy by design, SMS 2FA.
  - Partner tech: each partner does a job the demo can't work without.
- **Side challenges we also enter:**
  - Tavily (best use).
  - Vonage "Lock It Down with 2FA" (Verify code unlocks the case page).
  - ClickHouse (case store and reminders).
  - Aikido "Most Secure Build".
  - Stretch: Gradium voice.

## Partner tech (min. 4, each doing real work)
| Partner | What it does in our product | Owner |
|---|---|---|
| **Gemini** (Google DeepMind) | Turns the free-text message (any language) into a structured situation. Writes the checklist only from the retrieved official pages, citing each claim. Maps conversation details to form fields. | lane:core |
| **Tavily** | Searches and extracts **official** sources only (service.berlin.de, gesetze-im-internet.de, ...). Every checklist item links to the page it came from, with an "as of" date. | lane:core |
| **Vonage** | Verify: a one-time SMS code is used for 2FA during user account creation and login. Messages: reminder SMS ("3 days left to register"). | lane:core |
| **ClickHouse** | Case store (situation, checklist, form state, secure fields) and the reminder queue that drives the SMS. Also gives an anonymised funnel dashboard for the pitch. | lane:core |
| **Aikido** | Security scan of the repo; we fix the findings and show the report (number and categories). | lane:proof |
| *Gradium* (stretch) | Voice in and out: speak the situation, hear the checklist. | lane:experience |

## Demo script (5 minutes on stage, 2-minute video)
1. **(0:00) Problem, 30 s.** 186k people moved to Berlin last year. Each has 14 days, a German
   form and a fine of up to €1,000. Ukraine has Diia.AI. Germany has 100+ portals. BureauCat: German bureaucracy made easy.
2. **(0:30) One sentence in.** Open the deployed app with `?reset_terms=1` in the URL (or click the "Berlin Anmeldung" preset). Type *"I moved from Bonn to Berlin. How do I register?"* into the deployed app. Click the "I agree" checkbox on the agreement interstitial screen and continue.
3. **(0:45) Sourced checklist.** It appears with:
   - the deadline ("by 4 Dec", computed from the move-in date),
   - "ask your landlord for the Wohnungsgeberbestätigung",
   - "book an appointment",
   - "bring your passport".
   
   **Each item links to service.berlin.de with an "as of" date.** Click one link live.
4. **(1:45) Form.** Olena's details are entered manually; the seeded demo case can fill them in one click.
   Passport number and religion are *not* asked: "these never go to the AI".
5. **(2:30) WOW: the pre-filled Berlin Anmeldung PDF opens.** It is a demo copy that uses the
   official form's field structure, filled with Olena's details. Stretch goal: fill the official PDF itself. The summary shows how many fields are filled, which wait for the secure link and which need her
   signature. The appointment link and next steps sit next to it.
6. **(3:15) Lock it down.** Create an account using a username, password, and phone number, get the real Vonage SMS code on stage for 2FA, and access the account dashboard. Enter the passport number there; it never touches Gemini. Show the reminder SMS
   that is scheduled.
7. **(4:00) Under the hood, 45 s.** Architecture slide: Gemini, Tavily, Vonage, ClickHouse and the
   Aikido report. The agent never submits; the user signs.
8. **(4:45) Close.** Next services: Kindergeld (KG 1) and Wohngeld, same pipeline.

**Wow moment:** one sentence in, then a sourced personal checklist and a pre-filled official Berlin
registration form out, live in under a minute.

**Fallback if the live part fails:**
- `AMTSHELFER_ALLOW_STUBS=1` serves cached official pages and canned answers, with a visible
  "stub" badge.
- The seeded demo case in `fixtures/demo_case.json`.
- A pre-recorded screen capture of steps 2–6, plus a screenshot of the SMS on the presenter's phone.

## Out of scope (say no to these)
- Submitting anything to any authority, or BundID/eID integration.
- Any service work (Kindergeld, Wohngeld, other cities, per #106) that outranks a `demo-path` issue or changes the Anmeldung answer to the step 2 demo sentence. Berlin stays the demo city. See DECISIONS.md "#123".
- Calculating benefit amounts or giving legal advice ("you probably need to…" plus a link to the authority).
- Sending sensitive numbers (passport/ID number, tax ID, IBAN, religion) to any LLM.
- Native mobile apps. (The phone-call voice agent is no longer out of scope: "Call the Amt for me", 29 Nov 2026, under
  the hard safety rules in DECISIONS.md "Call the Amt".) Other cities are allowed only as #106 work under the rule above.
