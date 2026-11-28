# Sunday Rehearsal Checklist

Use this checklist for the final preparation before the presentation. Ensure all hardware, URLs, and seeded cases are tested.

## 1. Hardware & Environment Setup
- [ ] Connect the presentation laptop to the projector/display.
- [ ] Verify mirror/extended display settings so the audience sees only the intended browser window.
- [ ] Ensure the presenter's phone is fully charged and connected to the venue WiFi (or has a stable cellular connection) for SMS 2FA.
- [ ] Test the microphone and speaker setup (for the Gradium stretch goal).
- [ ] Open a fresh Incognito/Private window to ensure no leftover cookies or state.

## 2. URL & System Checks
- [ ] Check demo URL is accessible: `https://35-234-86-120.sslip.io`
- [ ] Check the dashboard is accessible: `https://35-234-86-120.sslip.io/brain`
- [ ] Verify that `/api/health` reports all integrations are live.
- [ ] Confirm `AMTSHELFER_ALLOW_STUBS=1` fallback is ready in case the live APIs fail during the demo (as per the fallback plan).

## 3. Seeded Demo Cases Test

### Case 1: Olena Berlin (Primary Pitch Demo)
- **Persona:** Olena, moved from Bonn to Berlin.
- **Input:** *"I moved from Bonn to Berlin. How do I register?"*
- [ ] Verify the sourced checklist appears with the correct deadline (14 days from move-in).
- [ ] Check that each checklist item links to `service.berlin.de` with an "as of" date.
- [ ] Click one link live to show it works.
- [ ] Verify the pre-filled Berlin Anmeldung PDF is generated with Olena's details.
- [ ] **Lock it down:** Create an account (username, password, phone number), receive the Vonage SMS, and unlock the case page.
- [ ] Show the scheduled reminder SMS.

### Case 2: Twins Hamburg
- **Persona:** Family having twins in Hamburg.
- **Input/Scenario:** Test the Kindergeld flow for twins in Hamburg.
- [ ] Verify the checklist pulls from `hamburg.de` and links to the correct official pages.
- [ ] Ensure the system selects the correct form (e.g., Hamburg Beiblatt or `kg1` federal form).
- [ ] Check the generated PDF for correctly filled fields.

### Case 3: Munich Bank
- **Persona:** Resident in Munich needing Wohngeld.
- **Input/Scenario:** Test the Wohngeld flow and bank details entry for a Munich resident.
- [ ] Verify the checklist correctly pulls from `stadt.muenchen.de` or federal sources.
- [ ] Check that the Wohngeld form (`wohngeld`) is generated.
- [ ] Verify that sensitive fields (like bank details/IBAN) are rejected in the chat and only accepted via the secure case link.

## 4. Final Pitch Run-Through
- [ ] Run through the full **5-minute pitch** script with timing.
- [ ] Run through the **2-minute video** recording script.
- [ ] Have the **Aikido security report** handy to demonstrate the "Most Secure Build" challenge.
- [ ] Confirm the team is ready and roles are clear for the live demo.
