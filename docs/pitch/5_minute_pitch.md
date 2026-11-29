# 5-Minute Pitch Script: BureauCat

**Speaker:** [Presenter Name]
**Role:** Pitching to the main jury (optimizing for creativity, technical complexity, and partner tech)

---

## 1. Problem (0:00 - 0:30)

**[Slide: 186,222 moves, 14 days, €1,000 fine]**
"Last year, **186,222 people** moved to Berlin. We know exactly how many because the Amt für Statistik Berlin-Brandenburg counted them in their 2025 report.* Every one of those 186,222 people faced the exact same challenge: you have exactly **14 days** to register your new address, or you risk a fine of up to **€1,000**.

Appointments are actually available—Berlin serves 100% of requests within 14 days now. The real problem isn't waiting; it's **understanding and completeness**. Newcomers face a maze of German bureaucratic language, multiple portals, and the constant fear of forgetting a mandatory document like the landlord confirmation.

Ukraine has Diia.AI. Germany has hundreds of disconnected portals. We built the bridge. Meet **BureauCat**: German bureaucracy made easy."

*(Source: https://www.statistik-berlin-brandenburg.de/106-2025)*

## 2. One Sentence In (0:30 - 0:45)

**[Screen: Live App Demo]**
"BureauCat is an AI agent for German bureaucracy. It works from public official pages and your own words.

Watch this. I am going to act as Olena, who just moved. I type exactly one sentence into the app:
*'I moved from Bonn to Berlin. How do I register?'*

I then click the 'I agree' checkbox on the agreement screen and continue."

## 3. Sourced Checklist (0:45 - 1:45)

**[Screen: Checklist appears on screen]**
"In seconds, BureauCat gives me a **personal, sourced checklist**.

Notice three things:
1. It calculates my exact deadline: 'Register by December 4th.'
2. It catches the common traps: It explicitly tells me to get the *Wohnungsgeberbestätigung*—the landlord confirmation—not just my rental contract.
3. **Every single claim is cited.**

This isn't an LLM hallucinating advice. **Tavily** searches and extracts only from official sources like *service.berlin.de*. **Gemini** writes the checklist strictly from those retrieved pages.

Let's click this link right here. *[Click link live]* It goes straight to the official Berlin portal, complete with an 'as of' timestamp. Total transparency."

## 4. Form (1:45 - 2:30)

**[Screen: Form interface]**
"But a checklist is only half the battle. We also need to fill out the form.

I can enter Olena's details here. *[Use the seeded demo case to fill details in one click]*

Notice what we **don't** ask for: passport number and religion. By design, those sensitive details never touch the AI. Privacy is built in."

## 5. WOW Moment: The PDF (2:30 - 3:15)

**[Screen: Pre-filled PDF opens]**
"And here is the magic.

*[Pre-filled Berlin Anmeldung PDF opens]*

From one sentence and some basic details, we generate the official Berlin Anmeldung PDF, filled in.
The colors show exactly what was filled by the AI, what is waiting for secure input, and where Olena needs to physically sign.

We don't submit anything on her behalf—she stays in control. The booking link and her next steps are sitting right next to the form."

## 6. Lock It Down (3:15 - 4:00)

**[Screen: 2FA challenge and case page]**
"Now, what about those sensitive fields we left blank? We lock them down.

I create an account with a username, password, and phone number. *[Fill out account form]*
**Vonage** sends a real-time SMS code. *[Show code on stage / presenter's phone]*

This unlocks my personal, secure case page. This is where I enter my passport number—it stays locally secured and never goes to Gemini.

And because we know deadlines matter, Vonage has already scheduled an automatic SMS reminder: *'3 days left to register.'*"

## 7. Under the Hood (4:00 - 4:45)

**[Slide: Architecture Diagram](./slide_architecture.md)**
"How does this pipeline work?

- **Gemini** powers the reasoning: understanding the situation in any language and safely mapping details to form fields.
- **Tavily** keeps us grounded by extracting only from official sources.
- **Vonage** handles the 2FA security and SMS reminders.
- **ClickHouse** is our robust case store—managing the state, secure fields, and the reminder queue that drives Vonage.
- And **Aikido** scanned our repo for security issues. It found 39 findings across 9 categories (including 24 new AI Pentest findings on our autonomous agents, SCA dependencies, GitHub Actions credentials, unpinned Actions, CI triggers, LFI, and XSS); we fixed 3 critical supply chain vulnerabilities (Starlette, FastAPI, Actions SHA pins), triaged the AI Pentest operational risks for the demo, and resolved all remaining findings. Full audit: `docs/aikido-report.md`.

Five partner technologies doing real, structural work."

## 8. Close (4:45 - 5:00)

**[Slide: BureauCat Logo & Next Steps]**
"We turned a stressful, high-stakes process into a one-sentence interaction.

Today, it's the Berlin Anmeldung. Tomorrow, we use the exact same pipeline for Kindergeld and Wohngeld.

BureauCat: One sentence in. Sourced checklist and completed form out.

Thank you."
