"""Case types: the request types BureauCat recognises (Anmeldung, Kindergeld, residence permit, …), defined and
configured in the admin dashboard (/admin, section "Case types") instead of being hard-coded.

Owner: lane:head. Stdlib only: the admin service (admin/server.py, host python, no app dependencies) imports this
module for validation, the app reads it through current() (cached with the live settings file, app/live_config.py).

Stored in the live settings file under the key "case_types" (a list of type objects). No key, not a list, an empty
list or only broken entries = DEFAULTS, so a missing or broken config never breaks anything. In the app every entry
is checked leniently (a broken entry is dropped, an unknown form id or a domain off the allowlist is ignored); the
admin dashboard validates strictly (validate_all) and refuses to save, with a readable message.

The four LEGACY ids (anmeldung, bank_account, kindergeld, wohngeld) are the old Situation.service values: they keep
their exact behaviour and answer cache keys by default. Every other type is answered as service "other" with
Situation.case_type set, so all existing guards (registration, nationwide topics, leaving Germany, post-check)
still apply; the type adds its search queries, domains, forms, clarify questions, notes and must-include steps.
See docs/ARCHITECTURE.md "Case types" and docs/DECISIONS.md.
"""

import copy
import hashlib
import json
import re

LANGUAGES = ("en", "de", "uk", "ar", "ru", "tr", "es", "fr")
LEGACY = ("anmeldung", "bank_account", "kindergeld", "wohngeld")     # Situation.service values
RESERVED = ("other", "out_of_scope")
ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
DOMAIN_RE = re.compile(r"^(?=.{3,253}$)([a-z0-9äöüß-]+\.)+[a-z]{2,}$")
TRISTATE = (True, False, "auto")
MAX_TYPES = 40
ANMELDUNG_QUERY = "Anmeldung Wohnung {city} Bürgeramt Unterlagen Frist offizielle Seite"


def _t(id_, names, description, examples, queries=(), domains=(), must=(), clarify=(), notes=(),
       registration="auto", city="auto", quick=None, form_ids=None):
    return {"id": id_, "enabled": True, "names": names, "description": description, "examples": list(examples),
            "form_ids": form_ids, "search_queries": list(queries), "preferred_domains": list(domains),
            "must_include": list(must), "clarify_questions": [dict(q) for q in clarify],
            "checklist_notes": list(notes), "needs_registration": registration, "needs_city": city,
            "quick_start": quick or {"enabled": False, "label": {}, "prompt": {}}}


def _q(id_, question, *options, i18n=None):
    """A clarify question. i18n: {lang: (question, [options])} in the same option order, so the demo cases ask the
    same questions in every language instead of improvised ones (the answers are sent in the user's words)."""
    q = {"id": id_, "question": question, "options": list(options)}
    if i18n:
        q["i18n"] = {lang: {"question": t, "options": list(o)} for lang, (t, o) in i18n.items()}
    return q


FREELANCE_NOTE = ("Freelancers (freie Berufe, § 18 EStG) do not register a Gewerbe; they only send the Fragebogen zur "
                  "steuerlichen Erfassung to the Finanzamt. If the user is unsure which applies, say so and that the "
                  "Finanzamt or Gewerbeamt decides.")
NEWBORN_NOTES = (
    "After a birth: register it at the Standesamt (within one week), add the child to the parents' statutory health "
    "insurance at their Krankenkasse, and wait for the child's tax ID: the BZSt sends it by post automatically (no "
    "application). Then Kindergeld (Familienkasse) and Elterngeld.",
    "Kindergeld is paid back for at most 6 months, Elterngeld for at most 3 months before the month the application "
    "arrives: apply early.",
)


def _newborn_questions() -> list[dict]:
    """The same three questions for every newborn case (Kindergeld, Elterngeld), in en/de/ru/uk."""
    return [
        _q("insurance", "How are the parents health insured?", "Statutory (gesetzlich)", "Private",
           "Not insured in Germany yet",
           i18n={"de": ("Wie sind die Eltern krankenversichert?",
                        ["Gesetzlich", "Privat", "Noch nicht in Deutschland versichert"]),
                 "ru": ("Как застрахованы родители (медицинская страховка)?",
                        ["Государственная (gesetzlich)", "Частная (privat)", "Пока не застрахованы в Германии"]),
                 "uk": ("Як застраховані батьки (медичне страхування)?",
                        ["Державне (gesetzlich)", "Приватне (privat)", "Ще не застраховані в Німеччині"])}),
        _q("status", "What is your residence status?", "German / EU citizen", "Residence permit (non-EU)",
           "Other / not sure",
           i18n={"de": ("Welchen Aufenthaltsstatus haben Sie?",
                        ["Deutsch / EU-Bürger", "Aufenthaltstitel (Nicht-EU)", "Anderes / unsicher"]),
                 "ru": ("Какой у вас статус пребывания?",
                        ["Гражданство Германии / ЕС", "ВНЖ (не ЕС)", "Другое / не уверен"]),
                 "uk": ("Який у вас статус перебування?",
                        ["Громадянство Німеччини / ЄС", "Посвідка на проживання (не ЄС)", "Інше / не впевнений"])}),
        _q("work", "What is your work situation?", "Employed", "Self-employed", "Not working",
           i18n={"de": ("Wie ist Ihre berufliche Situation?", ["Angestellt", "Selbstständig", "Nicht erwerbstätig"]),
                 "ru": ("Ваша рабочая ситуация?", ["Работаю по найму", "Самозанятый", "Не работаю"]),
                 "uk": ("Ваша робоча ситуація?", ["Працюю за наймом", "Самозайнятий", "Не працюю"])}),
    ]


# form_ids None = automatic: the library forms the engine picks today (city form, else Land, else federal).
DEFAULTS: list[dict] = [
    _t("anmeldung", {"en": "Address registration (Anmeldung)", "de": "Anmeldung (Wohnsitz)",
                     "uk": "Реєстрація адреси (Anmeldung)", "ar": "تسجيل العنوان (Anmeldung)",
                     "ru": "Регистрация адреса (Anmeldung)", "tr": "Adres kaydı (Anmeldung)",
                     "es": "Empadronamiento (Anmeldung)", "fr": "Déclaration de domicile (Anmeldung)"},
       "Register an address (the user asks how to register after moving into a flat).",
       ["I moved from Bonn to Berlin. How do I register?", "How do I do the Anmeldung for my new flat?",
        "Where do I register my address in Munich?"],
       queries=[ANMELDUNG_QUERY], registration=True,
       quick={"enabled": True, "label": {"en": "Berlin Anmeldung"},
              "prompt": {"en": "I moved from Bonn to Berlin. How do I register?",
                         "de": "Ich bin von Bonn nach Berlin gezogen. Wie mache ich die Anmeldung?"}}),
    _t("abmeldung", {"en": "Deregistration (Abmeldung)", "de": "Abmeldung (Wegzug)"},
       "Deregister the address when leaving Germany for good or giving up a flat.",
       ["We are moving back to Spain next month, what do I have to do?", "How do I deregister before moving abroad?"],
       queries=["Abmeldung Wohnsitz Wegzug ins Ausland {city}"], registration=False),
    _t("residence_permit", {"en": "Residence permit / visa", "de": "Aufenthaltstitel / Visum"},
       "Visa, residence permit, EU Blue Card, extension of a permit or protection status at the Ausländerbehörde "
       "(immigration office).",
       ["How do I extend my residence permit in Leipzig?", "I got a job offer in Germany, which visa do I need?",
        "How do I apply for the EU Blue Card?"],
       queries=["Aufenthaltstitel beantragen Ausländerbehörde {city} Unterlagen"],
       domains=["make-it-in-germany.com", "bamf.de"], must=["Ausländerbehörde|Auslandsvertretung|Botschaft|visa"],
       clarify=[_q("citizenship", "Which citizenship do you have?", "EU / EEA / Swiss", "Another country",
                   i18n={"de": ("Welche Staatsangehörigkeit haben Sie?", ["EU / EWR / Schweiz", "Ein anderes Land"]),
                         "ru": ("Какое у вас гражданство?", ["ЕС / ЕЭЗ / Швейцария", "Другая страна"]),
                         "uk": ("Яке у вас громадянство?", ["ЄС / ЄЕЗ / Швейцарія", "Інша країна"])}),
                _q("purpose", "What is the main purpose of your stay?", "Work", "Study", "Family",
                   "Protection / refugee", "Other",
                   i18n={"de": ("Was ist der Hauptzweck Ihres Aufenthalts?",
                                ["Arbeit", "Studium", "Familie", "Schutz / Flucht", "Anderes"]),
                         "ru": ("Какова основная цель пребывания?",
                                ["Работа", "Учёба", "Семья", "Защита / беженец", "Другое"]),
                         "uk": ("Яка основна мета перебування?",
                                ["Робота", "Навчання", "Сім'я", "Захист / біженець", "Інше"])}),
                _q("duration", "How long do you plan to stay?", "Up to 90 days", "More than 90 days",
                   i18n={"de": ("Wie lange möchten Sie bleiben?", ["Bis zu 90 Tage", "Länger als 90 Tage"]),
                         "ru": ("Как долго вы планируете оставаться?", ["До 90 дней", "Более 90 дней"]),
                         "uk": ("Як довго ви плануєте залишатися?", ["До 90 днів", "Понад 90 днів"])})],
       notes=["Study from abroad: the first step is university admission and proof of the language level the "
              "programme asks for (German or English). Then proof of funds (blocked account), health insurance and "
              "the national visa at the German embassy or consulate in the home country.",
              "Keep the order: what happens before entering Germany (admission, funds, insurance, visa) comes "
              "first, then after arrival: find a flat, register the address within 14 days, residence permit.",
              "When the user comes from abroad, name the German embassy or consulate for their country of "
              "residence."]),
    _t("kindergeld", {"en": "Child benefit (Kindergeld)", "de": "Kindergeld"},
       "Child benefit (e.g. newborns, twins, kids) from the Familienkasse.",
       ["I just had a baby and want to apply for child benefit.", "How do I get Kindergeld for my twins?"],
       queries=["Kindergeld beantragen Neugeborene Geburt Familienkasse Voraussetzungen {city}"],
       clarify=_newborn_questions(),
       notes=list(NEWBORN_NOTES),
       quick={"enabled": True, "label": {"en": "Kindergeld"},
              "prompt": {"en": "I just had a baby and want to apply for child benefit."}}),
    _t("elterngeld", {"en": "Parental allowance (Elterngeld)", "de": "Elterngeld"},
       "Parental allowance (Elterngeld, ElterngeldPlus) after the birth of a child, at the Elterngeldstelle.",
       ["Our daughter was born in Hamburg, can we get parental allowance?", "How do I apply for ElterngeldPlus?"],
       queries=["Elterngeld beantragen Elterngeldstelle {city} Unterlagen Frist"], domains=["familienportal.de"],
       must=["Elterngeld"], clarify=_newborn_questions(),
       notes=list(NEWBORN_NOTES)),
    _t("wohngeld", {"en": "Housing benefit (Wohngeld)", "de": "Wohngeld"},
       "Housing benefit (e.g. rent, pension, low income).",
       ["My rent is too high for my income. Can I get housing benefit?", "Can I get Wohngeld as a pensioner?"],
       queries=["Wohngeld beantragen Mietzuschuss Voraussetzungen Unterlagen {city}"],
       notes=["Say the user may be eligible, never name an amount."],
       quick={"enabled": True, "label": {"en": "Wohngeld"},
              "prompt": {"en": "My rent is too high for my income. Can I get housing benefit?"}}),
    _t("buergergeld", {"en": "Basic income support (Grundsicherungsgeld, formerly Bürgergeld)",
                       "de": "Grundsicherungsgeld (früher Bürgergeld, Jobcenter)"},
       "Grundsicherungsgeld (called Bürgergeld until 30 June 2026): basic income support at the Jobcenter; not "
       "unemployment benefit I (Arbeitslosengeld) after losing a job.",
       ["How do I apply for Bürgergeld in Leipzig?", "I have no income, can the Jobcenter pay my rent?",
        "Wie beantrage ich Grundsicherungsgeld?"],
       queries=["Grundsicherungsgeld beantragen Jobcenter {city} Unterlagen"], domains=["arbeitsagentur.de"],
       must=["Jobcenter"], registration=True,
       notes=["Since 1 July 2026 Bürgergeld is called Grundsicherungsgeld (arbeitsagentur.de); old forms are still "
              "accepted. Use the new name, you may add 'formerly Bürgergeld'.",
              "After losing a job with 12+ months of insured work in the last 30 months, Arbeitslosengeld at the "
              "Agentur für Arbeit comes first; Grundsicherungsgeld only if there is none or too little."]),
    _t("unemployment", {"en": "Job loss, unemployment benefit (Arbeitslosengeld)",
                        "de": "Jobverlust, Arbeitslosengeld"},
       "Lost a job or will lose it: register as job-seeking and as unemployed at the Agentur für Arbeit and apply "
       "for unemployment benefit I (Arbeitslosengeld).",
       ["I lost my job in Cologne. What do I need to do?", "Mir wurde gekündigt, was muss ich jetzt tun?",
        "How do I apply for unemployment benefit?"],
       queries=["arbeitsuchend melden arbeitslos melden Arbeitslosengeld beantragen Agentur für Arbeit"],
       domains=["arbeitsagentur.de"],
       must=["arbeitsuchend|job-seeking|jobseeker", "Arbeitslosengeld|unemployment benefit"],
       registration=False,
       clarify=[_q("insured_12", "Did you work with social insurance for at least 12 months in the last 30 months?",
                   "Yes, 12 months or more", "No, less than 12 months", "Not sure",
                   i18n={"de": ("Waren Sie in den letzten 30 Monaten mindestens 12 Monate versicherungspflichtig "
                                "beschäftigt?", ["Ja, 12 Monate oder mehr", "Nein, weniger als 12 Monate", "Unsicher"]),
                         "ru": ("Работали ли вы с социальным страхованием не менее 12 месяцев за последние 30 месяцев?",
                                ["Да, 12 месяцев или больше", "Нет, меньше 12 месяцев", "Не уверен"]),
                         "uk": ("Чи працювали ви із соціальним страхуванням щонайменше 12 місяців за останні 30 "
                                "місяців?", ["Так, 12 місяців або більше", "Ні, менше 12 місяців", "Не впевнений"])}),
                _q("job_end", "When does your job end?", "It has already ended", "Within the next 3 months",
                   "Later than 3 months",
                   i18n={"de": ("Wann endet Ihre Beschäftigung?",
                                ["Sie ist schon beendet", "In den nächsten 3 Monaten", "Später als in 3 Monaten"]),
                         "ru": ("Когда заканчивается ваша работа?",
                                ["Уже закончилась", "В ближайшие 3 месяца", "Позже чем через 3 месяца"]),
                         "uk": ("Коли закінчується ваша робота?",
                                ["Вже закінчилася", "Протягом найближчих 3 місяців", "Пізніше ніж через 3 місяці"])})],
       notes=["Order (arbeitsagentur.de): register as job-seeking (at the latest 3 months before the job ends, "
              "within 3 days if you learn of it later), register as unemployed (at the latest on the first day), "
              "apply for Arbeitslosengeld.",
              "Grundsicherungsgeld (formerly Bürgergeld) at the Jobcenter only if there is no or too little "
              "Arbeitslosengeld; never put it before Arbeitslosengeld."]),
    _t("tax_id_elster", {"en": "Tax ID, ELSTER, tax registration", "de": "Steuer-ID, ELSTER, steuerliche Erfassung"},
       "Tax identification number (Steuer-ID), ELSTER account, tax number and registering as a freelancer at "
       "the Finanzamt.",
       ["I lost the letter with my Steuer-ID, how do I get it again?",
        "How do I register as a freelancer with the Finanzamt?", "How do I create an ELSTER account?"],
       queries=["Steuer-ID Steuernummer Finanzamt ELSTER {city}"], domains=["bzst.de", "elster.de"],
       notes=[FREELANCE_NOTE]),
    _t("gewerbe", {"en": "Business registration (Gewerbe)", "de": "Gewerbeanmeldung"},
       "Register, change or deregister a trade or business (Gewerbeanmeldung) at the Gewerbeamt.",
       ["Wie melde ich mein Kleingewerbe in Bremen an?", "How do I register a small business in Hamburg?"],
       queries=["Gewerbeanmeldung {city} Gewerbeamt Unterlagen Kosten"], must=["Gewerbe"], registration=False,
       clarify=[_q("kind", "Is your work a freelance profession (Freiberuf) or a trade (Gewerbe)?",
                   "Freelance (Freiberuf)", "Trade (Gewerbe)", "Not sure",
                   i18n={"de": ("Ist Ihre Tätigkeit ein freier Beruf oder ein Gewerbe?",
                                ["Freier Beruf (Freiberuf)", "Gewerbe", "Unsicher"]),
                         "ru": ("Ваша деятельность — свободная профессия (Freiberuf) или промысел (Gewerbe)?",
                                ["Свободная профессия (Freiberuf)", "Промысел (Gewerbe)", "Не уверен"]),
                         "uk": ("Ваша діяльність — вільна професія (Freiberuf) чи промисел (Gewerbe)?",
                                ["Вільна професія (Freiberuf)", "Промисел (Gewerbe)", "Не впевнений"])})],
       notes=[FREELANCE_NOTE,
              "Gewerbe: register it when the activity starts; the Fragebogen zur steuerlichen Erfassung follows "
              "within one month (§ 138 AO), via ELSTER."]),
    _t("health_insurance", {"en": "Health insurance", "de": "Krankenversicherung"},
       "Statutory or private health insurance (Krankenkasse): who must be insured, how to join.",
       ["I am self-employed, which health insurance do I need?", "How do I choose a Krankenkasse?"],
       queries=["Krankenversicherung Pflicht Deutschland gesetzlich privat Mitgliedschaft"],
       domains=["make-it-in-germany.com"], registration=False, city=False,
       clarify=[_q("status", "What is your situation?", "Employee", "Student", "Self-employed", "Job seeker",
                   "Other")]),
    _t("bank_account", {"en": "Bank account (incl. Sperrkonto)", "de": "Bankkonto (auch Sperrkonto)"},
       "Open a bank account, basic account (Basiskonto) or blocked account (Sperrkonto) for a visa.",
       ["How do I open a bank account in Germany?", "I need a blocked account for my student visa."],
       queries=["Bankkonto eröffnen als Neuzuwanderer Basiskonto Voraussetzungen Unterlagen {city}"]),
    _t("rundfunkbeitrag", {"en": "Broadcasting fee (Rundfunkbeitrag)", "de": "Rundfunkbeitrag"},
       "The broadcasting fee (Rundfunkbeitrag, formerly GEZ) per household: register, deregister, exemption.",
       ["Do I have to pay the Rundfunkbeitrag?", "My flatmate already pays the GEZ, do I need to pay too?"],
       queries=["Rundfunkbeitrag anmelden Wohnung Beitragsservice"], domains=["rundfunkbeitrag.de"],
       notes=["Explain that it is paid per household: if a flatmate already pays, the user does not pay again."],
       registration=False, city=False),
    _t("driving_licence", {"en": "Driving licence", "de": "Führerschein"},
       "Use or exchange a foreign driving licence, or get a German driving licence (Fahrerlaubnisbehörde).",
       ["How long can I drive with my Indian licence in Germany?",
        "How do I exchange my US driving licence in Berlin?"],
       queries=["Führerschein umschreiben ausländische Fahrerlaubnis Fahrerlaubnisbehörde {city}"],
       registration=False,
       clarify=[_q("licence_country", "Which country issued your driving licence?", "EU / EEA country",
                   "Another country"),
                _q("stay", "How long have you lived in Germany?", "Less than 6 months", "6 to 12 months",
                   "More than a year")]),
]
DEFAULT_IDS = tuple(t["id"] for t in DEFAULTS)


def defaults() -> list[dict]:
    return copy.deepcopy(DEFAULTS)


def default_of(type_id: str) -> dict | None:
    return next((copy.deepcopy(t) for t in DEFAULTS if t["id"] == type_id), None)


# ---------- validation ----------
def _text(v, what: str, n: int, required: bool = False) -> str:
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise ValueError(f"{what}: must be text")
    v = v.strip()
    if required and not v:
        raise ValueError(f"{what}: required")
    if len(v) > n:
        raise ValueError(f"{what}: max {n} characters")
    if any(ord(c) < 32 for c in v):
        raise ValueError(f"{what}: one line, no control characters")
    return v


def _texts(v, what: str, lo: int, hi: int, n: int) -> list[str]:
    if v is None:
        v = []
    if isinstance(v, str):
        v = [x for x in v.splitlines()]
    if not isinstance(v, list):
        raise ValueError(f"{what}: a list")
    out = [_text(x, what, n) for x in v]
    out = list(dict.fromkeys(x for x in out if x))
    if not lo <= len(out) <= hi:
        raise ValueError(f"{what}: {lo}–{hi} entries" if lo else f"{what}: at most {hi} entries")
    return out


def _langs(v, what: str, n: int, need_en: bool) -> dict:
    if v is None:
        v = {}
    if not isinstance(v, dict):
        raise ValueError(f"{what}: one text per language")
    bad = [k for k in v if k not in LANGUAGES]
    if bad:
        raise ValueError(f"{what}: unknown language {bad[0]!r} (use {', '.join(LANGUAGES)})")
    out = {k: _text(v.get(k), f"{what} ({k})", n) for k in LANGUAGES if k in v}
    out = {k: x for k, x in out.items() if x}
    if need_en and not out.get("en"):
        raise ValueError(f"{what}: English is required")
    return out


def _tri(v, what: str):
    if v in ("auto", None):
        return "auto"
    if v in ("true", "yes"):
        return True
    if v in ("false", "no"):
        return False
    if isinstance(v, bool):
        return v
    raise ValueError(f"{what}: yes, no or auto")


def _domain(d: str) -> str:
    return d.strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").strip("/")


def validate_type(d, form_ids=None, domains=None) -> dict:
    """One case type -> its normalised form. Raises ValueError("<id>: <field>: <problem>").
    form_ids / domains: the known library form ids / the official allowlist (None = not checked)."""
    if not isinstance(d, dict):
        raise ValueError("case type: must be an object")
    tid = d.get("id")
    if not isinstance(tid, str) or not ID_RE.match(tid.strip()):
        raise ValueError(f"id {str(tid)[:40]!r}: 2–40 characters, lowercase letters, digits and _, "
                         "starting with a letter")
    tid = tid.strip()
    if tid in RESERVED:
        raise ValueError(f"id {tid!r} is reserved")
    p = f"{tid}: "
    if not isinstance(d.get("enabled", True), bool):
        raise ValueError(p + "enabled: on or off")
    out = {"id": tid, "enabled": d.get("enabled", True),
           "names": _langs(d.get("names"), p + "name", 80, True),
           "description": _text(d.get("description"), p + "description", 300, True),
           "examples": _texts(d.get("examples"), p + "example questions", 2, 5, 200)}
    fids = d.get("form_ids")
    if fids is None or fids == "auto":
        out["form_ids"] = None
    else:
        fids = _texts(fids, p + "forms", 0, 20, 80)
        if form_ids is not None:
            unknown = [f for f in fids if f not in form_ids]
            if unknown:
                raise ValueError(p + f"forms: not in the form library: {', '.join(unknown[:5])}")
        out["form_ids"] = fids
    qs = _texts(d.get("search_queries"), p + "search queries", 0, 3, 200)
    for q in qs:
        if re.search(r"\{(?!city\})[^}]*\}", q) or q.count("{") != q.count("}"):
            raise ValueError(p + f"search query {q[:40]!r}: the only placeholder is {{city}}")
    out["search_queries"] = qs
    doms = [_domain(x) for x in _texts(d.get("preferred_domains"), p + "preferred domains", 0, 10, 120)]
    bad = [x for x in doms if not DOMAIN_RE.match(x)]
    if bad:
        raise ValueError(p + f"preferred domains: not a domain: {bad[0]}")
    if domains is not None:
        off = [x for x in doms if not any(x == o or x.endswith("." + o) for o in domains)]
        if off:
            raise ValueError(p + f"preferred domains: not on the official allowlist: {', '.join(off[:5])}")
    out["preferred_domains"] = list(dict.fromkeys(doms))
    out["must_include"] = _texts(d.get("must_include"), p + "must include", 0, 5, 80)
    cq = d.get("clarify_questions") or []
    if not isinstance(cq, list) or len(cq) > 3:
        raise ValueError(p + "clarify questions: at most 3")
    qs_out, seen = [], set()
    for i, q in enumerate(cq, 1):
        if not isinstance(q, dict):
            raise ValueError(p + f"clarify question {i}: must be an object")
        qid = _text(q.get("id"), p + f"clarify question {i} id", 40) or f"q{i}"
        if not re.match(r"^[a-z][a-z0-9_]{0,39}$", qid) or qid in seen:
            raise ValueError(p + f"clarify question {i}: id {qid!r} must be a unique snake_case word")
        seen.add(qid)
        q_out = {"id": qid, "question": _text(q.get("question"), p + f"clarify question {i}", 200, True),
                 "options": _texts(q.get("options"), p + f"clarify question {i} options", 2, 5, 60)}
        tr = q.get("i18n") or {}
        if not isinstance(tr, dict):
            raise ValueError(p + f"clarify question {i} translations: one entry per language")
        tr_out = {}
        for lang, v in tr.items():
            if lang not in LANGUAGES or lang == "en" or not isinstance(v, dict):
                raise ValueError(p + f"clarify question {i} translations: unknown language {str(lang)[:5]!r}")
            opts = _texts(v.get("options"), p + f"clarify question {i} options ({lang})", 2, 5, 60)
            if len(opts) != len(q_out["options"]):
                raise ValueError(p + f"clarify question {i} options ({lang}): same number as in English")
            tr_out[lang] = {"question": _text(v.get("question"), p + f"clarify question {i} ({lang})", 200, True),
                            "options": opts}
        if tr_out:
            q_out["i18n"] = tr_out
        qs_out.append(q_out)
    out["clarify_questions"] = qs_out
    out["checklist_notes"] = _texts(d.get("checklist_notes"), p + "checklist notes", 0, 5, 300)
    out["needs_registration"] = _tri(d.get("needs_registration", "auto"), p + "needs registration")
    out["needs_city"] = _tri(d.get("needs_city", "auto"), p + "needs city")
    qsd = d.get("quick_start") or {}
    if isinstance(qsd, bool):
        qsd = {"enabled": qsd}
    if not isinstance(qsd, dict) or not isinstance(qsd.get("enabled", False), bool):
        raise ValueError(p + "quick start: on or off")
    quick = {"enabled": qsd.get("enabled", False),
             "label": _langs(qsd.get("label"), p + "quick start label", 40, False),
             "prompt": _langs(qsd.get("prompt"), p + "quick start prompt", 300, bool(qsd.get("enabled")))}
    out["quick_start"] = quick
    return out


def validate_all(items, form_ids=None, domains=None) -> list[dict]:
    """The full list from the admin dashboard -> the stored list. Raises ValueError with a readable message."""
    if not isinstance(items, list):
        raise ValueError("case types: a list")
    if len(items) > MAX_TYPES:
        raise ValueError(f"case types: at most {MAX_TYPES}")
    out = [validate_type(d, form_ids, domains) for d in items]
    ids = [t["id"] for t in out]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise ValueError(f"case type id used twice: {dup[0]}")
    missing = [i for i in LEGACY if i not in ids]
    if missing:
        raise ValueError(f"{missing[0]}: a built-in type cannot be deleted (switch it off instead)")
    return out


def lenient(items, form_ids=None, domains=None) -> list[dict]:
    """What the app uses: broken entries are dropped, unknown form ids and off-list domains ignored; nothing valid
    (or no list at all) = DEFAULTS. A built-in type missing from the list is added back from DEFAULTS."""
    if not isinstance(items, list) or not items:
        return defaults()
    out, seen = [], set()
    for d in items[:MAX_TYPES]:
        try:
            t = validate_type(d)
        except ValueError:
            continue
        if t["id"] in seen:
            continue
        seen.add(t["id"])
        if form_ids is not None and t["form_ids"] is not None:
            t["form_ids"] = [f for f in t["form_ids"] if f in form_ids]
        if domains is not None:
            t["preferred_domains"] = [x for x in t["preferred_domains"]
                                      if any(x == o or x.endswith("." + o) for o in domains)]
        out.append(t)
    if not out:
        return defaults()
    out += [default_of(i) for i in LEGACY if i not in seen]
    return out


def fingerprint(t: dict | list) -> str:
    return hashlib.sha256(json.dumps(t, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


_DEFAULT_FP = {t["id"]: fingerprint(t) for t in DEFAULTS}


def is_default(t: dict) -> bool:
    """True when this type is exactly the built-in default (its answers share the old cache keys)."""
    return _DEFAULT_FP.get(t["id"]) == fingerprint(t)


def format_query(q: str, city: str) -> str:
    return re.sub(r"\s+", " ", q.replace("{city}", city or "")).strip()


def has_keyword(text: str, keyword: str) -> bool:
    """must_include check: 'Ausländerbehörde|Botschaft' = any alternative, case-insensitive, umlauts optional."""
    low = _fold(text)
    return any(_fold(k.strip()) in low for k in keyword.split("|") if k.strip())


def _fold(s: str) -> str:
    s = s.lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss"), ("ae", "a"), ("oe", "o"), ("ue", "u")):
        s = s.replace(a, b)
    return s


def name(t: dict, lang: str = "en") -> str:
    return t["names"].get(lang) or t["names"]["en"]
