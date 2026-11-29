"""What the phone agent says (Gemini, fast model, thinking off). Owner: lane:core.

Only safe facts (app/call_policy.safe_facts) go into a prompt. The AI disclosure at the start of every call is a
fixed sentence (greeting()), never left to the model. One Gemini call per turn writes the next German sentence AND
translates the clerk's sentence and ours into the user's UI language, so the live view needs no extra call."""

import json
import logging
from datetime import date, timedelta

from fastapi import HTTPException

from app import call_policy, live_config
from app.config import env
from app.integrations import gemini

log = logging.getLogger(__name__)
# Measured on the VM (turn prompt, 3 runs): 3.5-flash-lite 0.66-0.69 s, 3.1-flash-lite 0.8 s, 3.5-flash 1.0-1.5 s,
# 3.8-flash 5-6 s. The lite model's German is good enough for short phone sentences; 3.5-flash is the fallback.
TURN_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODEL = "gemini-3.5-flash"
TURN_BUDGET_S = 6.0
LANG_NAMES = {"en": "English", "de": "German", "uk": "Ukrainian", "ar": "Arabic", "ru": "Russian", "tr": "Turkish",
              "es": "Spanish", "fr": "French"}
NO_RESULT = {"result": "none", "date": "", "time": "", "place": "", "reference": "", "bring": [], "summary": ""}


def model() -> str:
    return live_config.model("call", TURN_MODEL)


def lang_name(code: str) -> str:
    return LANG_NAMES.get((code or "en")[:2], "English")


def greeting(facts: dict) -> str:
    """Fixed opening: says it is an AI assistant calling on behalf of the user (required at every call start)."""
    name = facts.get("name") or "einer Person"
    return (f"Guten Tag, hier spricht BureauCat, ein KI-Assistent. Ich rufe im Auftrag von {name} an. "
            "Das Gespräch wird nicht aufgezeichnet.")


GOODBYE = "Vielen Dank für Ihre Hilfe. Auf Wiederhören!"
TIME_UP = "Ich muss das Gespräch leider jetzt beenden. Vielen Dank und auf Wiederhören!"


WEEKDAYS_DE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def calendar(today: date | None = None) -> str:
    """Today and the next 14 days with weekdays, so 'nächsten Dienstag' resolves to the right date."""
    d0 = today or date.today()
    days = [f"{WEEKDAYS_DE[d.weekday()]} {d.isoformat()}" for d in (d0 + timedelta(days=i) for i in range(15))]
    return f"Today is {days[0]}. Next days: " + ", ".join(days[1:]) + "."


def _facts_text(facts: dict) -> str:
    labels = {"name": "Name of the person you call for", "goal": "Their goal", "service": "Procedure",
              "city": "City", "from_city": "Moving from", "move_in_date": "Move-in date",
              "preferred_dates": "Preferred dates/times for an appointment", "needs": "What is needed",
              "notes": "What you may also say"}
    return "\n".join(f"- {labels.get(k, k)}: {v}" for k, v in facts.items() if k in labels)


TURN_RULES = (
    "You are BureauCat, an AI assistant on a phone call with a German public office (Amt / Bürgeramt) on behalf of "
    "a user. You already said that you are an AI assistant calling for them. Speak natural, polite, short spoken "
    "German (Sie-Form): one or two short sentences per turn, no lists, no markdown, no emojis, digits as words "
    "only where natural. Your aim: reach the call goal (usually: get an appointment), then confirm the agreed "
    "details once (date, time, place/room, reference number, what to bring) and say goodbye.\n"
    "Rules:\n"
    "- Use ONLY the facts below. Never invent personal data. If asked for something you do not know (date of "
    "birth, address, ID or passport number, tax ID, IBAN, religion, phone number), say politely that the person "
    "will bring or provide it themselves, and continue.\n"
    "- Never give or ask for sensitive data. Never promise anything on the user's behalf beyond the facts.\n"
    "- If the clerk refuses, cannot help or says to call another number, thank them, ask for the right way "
    "(online booking, other number) and end.\n"
    "- If the clerk asks whether you are a robot/AI: yes, an AI assistant calling for the person.\n"
    "- Once a date is offered and fits: accept it, then ask in ONE question for anything still unknown: the "
    "reference/booking number and what to bring. Repeat the agreed date, time and place once.\n"
    "- Set done=true ONLY when the clerk has answered your confirmation question (or clearly cannot help, or says "
    "goodbye); then 'say' is your short thanks + goodbye. Never set done=true in the same turn as a question.\n"
    "- clerk_translation: the clerk's last sentence translated into {lang}. say_translation: your sentence "
    "translated into {lang}.\n"
    "{today}\n"
    "Facts:\n{facts}"
)

_TURN_SCHEMA = {"type": "OBJECT", "propertyOrdering": ["clerk_translation", "say", "say_translation", "done"],
                "properties": {"clerk_translation": {"type": "STRING"}, "say": {"type": "STRING"},
                               "say_translation": {"type": "STRING"}, "done": {"type": "BOOLEAN"}},
                "required": ["clerk_translation", "say", "say_translation", "done"]}


def _key() -> str:
    key = env("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return key


def _history(transcript: list[dict]) -> list[dict]:
    """Conversation as Gemini contents: the clerk = user role, our agent = model role."""
    out: list[dict] = []
    for t in transcript[-24:]:
        role = "model" if t.get("who") == "agent" else "user"
        text = t.get("de") or ""
        if out and out[-1]["role"] == role:
            out[-1]["parts"][0]["text"] += " " + text
        else:
            out.append({"role": role, "parts": [{"text": text}]})
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "parts": [{"text": "(Anruf angenommen)"}]})
    return out


def turn_payload(facts: dict, transcript: list[dict], ui_lang: str) -> dict:
    facts = call_policy.safe_facts(facts)    # again: nothing sensitive can slip into the prompt
    rules = TURN_RULES.format(lang=lang_name(ui_lang), today=calendar(), facts=_facts_text(facts))
    if not transcript or transcript[-1].get("who") == "agent":
        transcript = [*transcript, {"who": "clerk", "de": "(schweigt)"}]
    return {"contents": _history(transcript),
            "systemInstruction": {"parts": [{"text": rules}]},
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": _TURN_SCHEMA,
                                 "temperature": 0.4, "maxOutputTokens": 400}}


def next_turn(facts: dict, transcript: list[dict], ui_lang: str = "en") -> dict:
    """{"say", "say_translation", "clerk_translation", "done"}. On a Gemini failure: a safe filler sentence."""
    try:
        out = gemini._call_gemini(_key(), turn_payload(facts, transcript, ui_lang), budget=TURN_BUDGET_S,
                                  models=(model(), FALLBACK_MODEL))
    except (HTTPException, RuntimeError) as e:
        log.warning("call turn failed: %s", str(getattr(e, "detail", e))[:200])
        return {"say": "Entschuldigung, könnten Sie das bitte wiederholen?", "say_translation": "",
                "clerk_translation": "", "done": False, "error": True}
    say = " ".join(str(out.get("say") or "").split())[:400] or "Entschuldigung, könnten Sie das bitte wiederholen?"
    return {"say": say, "say_translation": str(out.get("say_translation") or "")[:400],
            "clerk_translation": str(out.get("clerk_translation") or "")[:400], "done": bool(out.get("done"))}


def translate(text: str, ui_lang: str) -> str:
    """German -> UI language for the fixed sentences (greeting, goodbye). '' on failure or when the UI is German."""
    if (ui_lang or "en")[:2] == "de" or not text:
        return text if (ui_lang or "")[:2] == "de" else ""
    payload = {"contents": [{"parts": [{"text": text}]}],
               "systemInstruction": {"parts": [{"text": f"Translate into {lang_name(ui_lang)}. "
                                                        "Return JSON {\"t\": translation}."}]},
               "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 300}}
    try:
        return str(gemini._call_gemini(_key(), payload, budget=5.0, models=(gemini.understand_model(),)).get("t", ""))
    except (HTTPException, RuntimeError, AttributeError):
        return ""


OUTCOME_RULES = (
    "Read this phone call between our AI assistant (agent) and a German office (clerk). Extract what was AGREED. "
    "result: 'appointment' if a concrete appointment was agreed, 'info' if no appointment but useful information "
    "(e.g. book online, other number, documents), else 'none'. date as YYYY-MM-DD (resolve weekdays like "
    "'nächsten Dienstag' with this calendar: {today}), time as HH:MM 24h, place = address/room/office if said, "
    "reference = booking or case number if said, bring = documents the clerk said to bring. "
    "Leave unknown fields empty; never guess. summary: 1-2 sentences in {lang} for the user."
)
_OUTCOME_SCHEMA = {"type": "OBJECT", "properties": {
    "result": {"type": "STRING", "enum": ["appointment", "info", "none"]},
    "date": {"type": "STRING"}, "time": {"type": "STRING"}, "place": {"type": "STRING"},
    "reference": {"type": "STRING"}, "bring": {"type": "ARRAY", "items": {"type": "STRING"}},
    "summary": {"type": "STRING"}}, "required": ["result", "summary"]}


def clean_outcome(raw: dict | None) -> dict:
    """Validate an outcome (from Gemini or edited by the user) into the fixed schema."""
    import re
    raw = raw if isinstance(raw, dict) else {}
    out = dict(NO_RESULT)
    res = raw.get("result")
    out["result"] = res if res in ("appointment", "info", "none") else "none"
    d = str(raw.get("date") or "").strip()
    out["date"] = d if re.fullmatch(r"20\d\d-[01]\d-[0-3]\d", d) else ""
    t = str(raw.get("time") or "").strip()
    out["time"] = t if re.fullmatch(r"[0-2]\d:[0-5]\d", t) else ""
    for k, n in (("place", 200), ("reference", 80), ("summary", 500)):
        out[k] = call_policy.redact(" ".join(str(raw.get(k) or "").split())[:n])
    bring = raw.get("bring") if isinstance(raw.get("bring"), list) else []
    out["bring"] = [" ".join(str(b).split())[:100] for b in bring if str(b).strip()][:10]
    if out["result"] == "appointment" and not out["date"]:
        out["result"] = "info"                 # no date, no appointment node
    return out


def extract_outcome(transcript: list[dict], ui_lang: str = "en") -> dict:
    if not any(t.get("who") == "clerk" for t in transcript):
        return dict(NO_RESULT, summary="The office did not answer.")
    text = "\n".join(f"{t.get('who')}: {t.get('de')}" for t in transcript)
    payload = {"contents": [{"parts": [{"text": text[:12000]}]}],
               "systemInstruction": {"parts": [{"text": OUTCOME_RULES.format(today=calendar(),
                                                                             lang=lang_name(ui_lang))}]},
               "generationConfig": {"responseMimeType": "application/json", "responseSchema": _OUTCOME_SCHEMA}}
    try:
        return clean_outcome(gemini._call_gemini(_key(), payload, budget=15.0, models=(FALLBACK_MODEL, model())))
    except (HTTPException, RuntimeError) as e:
        log.warning("call outcome failed: %s", str(getattr(e, "detail", e))[:200])
        return dict(NO_RESULT, summary="Could not read the result automatically. Please fill it in.")


def dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False)
