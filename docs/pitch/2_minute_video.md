# 2-Minute Video Script: Amtshelfer

**Style:** Fast-paced, screen-share focused with voiceover. Emphasizes the "Wow" moment and partner tech integration.

---

**[0:00 - 0:15] The Problem**
*Visual: Quick stat graphic: "186,222 moved to Berlin in 2024. 14 days to register. €1,000 fine."*
**Voiceover:** "Last year, 186,222 people moved to Berlin. Each has 14 days to register or face a €1,000 fine. The problem isn't getting an appointment—Berlin serves those fast. The problem is navigating the maze of German forms and knowing exactly what documents you need to bring. Meet Amtshelfer."

**[0:15 - 0:35] One Sentence & Checklist**
*Visual: Screen capture typing "I moved from Bonn to Berlin. How do I register?" into the app.*
**Voiceover:** "Amtshelfer is an AI agent. I type just one sentence about my move."
*Visual: Personal checklist appears instantly. Cursor hovers over the deadline and the 'Wohnungsgeberbestätigung' item, then clicks a source link to service.berlin.de.*
**Voiceover:** "Instantly, I get a personal checklist calculating my exact deadline and warning me to bring a landlord confirmation. Every step links to its official source: **Tavily** searches only official pages, and **Gemini** writes the checklist from what they say."

**[0:35 - 1:05] The WOW Moment: The PDF**
*Visual: Quick fill of basic details (name, old address). Click 'Generate'.*
**Voiceover:** "But what about the German form? We add a few basic details..."
*Visual: The pre-filled Berlin Anmeldung PDF opens. Highlight the colored fields.*
**Voiceover:** "...and here's the magic. A pre-filled Berlin Anmeldung that follows the official form's fields. *[TODO: if the official-PDF stretch goal lands, say "the official Berlin Anmeldung PDF, filled in".]* It’s ready for you to sign. We don't submit it for you, but we give you the booking links and the completed paperwork in seconds."

**[1:05 - 1:30] Lock It Down**
*Visual: Typing phone number, phone screen shows Vonage SMS code. Entering code on the site.*
**Voiceover:** "Notice we didn't ask for a passport number or religion. Privacy is built-in. We lock sensitive fields down using **Vonage** 2FA. The SMS code unlocks a secure local case page where you enter those details—they never touch the AI. And Vonage schedules an automatic SMS reminder so you never miss that 14-day deadline."

**[1:30 - 2:00] Under the Hood & Close**
*Visual: Fast architectural diagram: Gemini, Tavily, Vonage, ClickHouse, Aikido.*
**Voiceover:** "Behind the scenes, five partner technologies do real work. **Gemini** understands the situation, **Tavily** finds the official pages, **Vonage** handles security and reminders, and **ClickHouse** robustly stores the case state. And **Aikido** scanned the repo for security issues. *[TODO: confirm after the Aikido scan, then add the real numbers: "N findings, M fixed." If it has not run, drop Aikido here and from the visual, and say "four".]*
Amtshelfer: One sentence in. A sourced checklist and a pre-filled form out."
