"""Deterministic corrections to the written checklist, for mistakes found in live testing (docs/QUALITY.md style).
Owner: lane:core. Runs after Gemini + postcheck in agent._answer, before the answer is cached, so cached answers
carry them too. Each rule is small, only fires on clear signals, and every step it adds cites an official page that
was checked by hand (see VERIFIED); it never invents a deadline.

- rename: Bürgergeld is called Grundsicherungsgeld since 1 July 2026 (arbeitsagentur.de).
- job loss: Arbeitslosengeld (Agentur für Arbeit) before the Jobcenter's Grundsicherungsgeld.
- moving from abroad: steps before entering Germany first, then after arrival (phase); a "find a flat" step before
  registering the address (the registration needs the landlord's confirmation).
- freelance vs trade: when a freelancer gets a Gewerbe step, a decision step first (§ 18 EStG; the Finanzamt decides).
- newborn: add the child to the parents' health insurance (§ 10 SGB V); the child's tax ID arrives by post (BZSt).
"""

import re

from app import timeline
from app.models import ChecklistItem, Situation, Source

CHECKED = "2026-11-29"      # the day the sources below were read
VERIFIED = {
    "grundsicherung": Source(title="Grundsicherungsgeld löst Bürgergeld ab – Bundesagentur für Arbeit",
                             url="https://www.arbeitsagentur.de/grundsicherung-loest-buergergeld-ab", as_of=CHECKED),
    "estg18": Source(title="§ 18 EStG – Einkünfte aus selbständiger Arbeit (freie Berufe)",
                     url="https://www.gesetze-im-internet.de/estg/__18.html", as_of=CHECKED),
    "ao138": Source(title="§ 138 AO – Anzeigen über die Erwerbstätigkeit",
                    url="https://www.gesetze-im-internet.de/ao_1977/__138.html", as_of=CHECKED),
    "sgb5_10": Source(title="§ 10 SGB V – Familienversicherung",
                      url="https://www.gesetze-im-internet.de/sgb_5/__10.html", as_of=CHECKED),
    "bzst_idnr": Source(title="Steuerliche Identifikationsnummer – FAQ (BZSt)",
                        url="https://www.bzst.de/DE/Privatpersonen/SteuerlicheIdentifikationsnummer/FAQ/faq_node.html",
                        as_of=CHECKED),
}

_TEXT = {
    "formerly": {"en": "formerly", "de": "früher", "ru": "ранее", "uk": "раніше", "tr": "eski adıyla",
                 "es": "antes", "fr": "anciennement", "ar": "سابقًا"},
    "housing_title": {"en": "Find a flat and get the landlord confirmation",
                      "de": "Wohnung finden und Wohnungsgeberbestätigung holen",
                      "ru": "Найти жильё и получить подтверждение арендодателя",
                      "uk": "Знайти житло й отримати підтвердження орендодавця"},
    "housing_detail": {"en": "You need an address in Germany to register it, and the landlord (Wohnungsgeber) "
                             "confirms your move-in in writing (Wohnungsgeberbestätigung). Registration is due within "
                             "14 days after moving in.",
                       "de": "Für die Anmeldung brauchen Sie eine Wohnung; der Wohnungsgeber bestätigt den Einzug "
                             "schriftlich (Wohnungsgeberbestätigung). Anmelden müssen Sie sich innerhalb von 14 Tagen "
                             "nach dem Einzug.",
                       "ru": "Для регистрации нужен адрес в Германии, а арендодатель (Wohnungsgeber) письменно "
                             "подтверждает въезд (Wohnungsgeberbestätigung). Зарегистрироваться нужно в течение "
                             "14 дней после въезда в жильё.",
                       "uk": "Для реєстрації потрібна адреса в Німеччині, а орендодавець (Wohnungsgeber) письмово "
                             "підтверджує заселення (Wohnungsgeberbestätigung). Зареєструватися треба протягом "
                             "14 днів після заселення."},
    "after_arrival": {"en": "after arrival", "de": "nach der Ankunft", "ru": "после приезда", "uk": "після приїзду"},
    "decide_title": {"en": "Check: freelance profession (Freiberuf) or trade (Gewerbe)?",
                     "de": "Klären: freier Beruf oder Gewerbe?",
                     "ru": "Выяснить: свободная профессия (Freiberuf) или промысел (Gewerbe)?",
                     "uk": "З'ясувати: вільна професія (Freiberuf) чи промисел (Gewerbe)?"},
    "decide_detail": {"en": "Freelance professions (§ 18 EStG, e.g. engineers, journalists, artists, teachers) do not "
                            "register a Gewerbe: they only tell the Finanzamt, with the Fragebogen zur steuerlichen "
                            "Erfassung within one month (§ 138 AO). Other self-employed work is a Gewerbe. The "
                            "Finanzamt or Gewerbeamt decides, not you: if unsure, ask them before registering.",
                      "de": "Freie Berufe (§ 18 EStG, z. B. Ingenieure, Journalisten, Künstler, Lehrende) melden kein "
                            "Gewerbe an: sie teilen die Tätigkeit nur dem Finanzamt mit, mit dem Fragebogen zur "
                            "steuerlichen Erfassung innerhalb eines Monats (§ 138 AO). Andere selbstständige "
                            "Tätigkeiten sind ein Gewerbe. Das entscheiden Finanzamt oder Gewerbeamt: fragen Sie im "
                            "Zweifel vor der Anmeldung nach.",
                      "ru": "Свободные профессии (§ 18 EStG: инженеры, журналисты, художники, преподаватели и т. п.) "
                            "не регистрируют Gewerbe: они только сообщают в Finanzamt через Fragebogen zur "
                            "steuerlichen Erfassung в течение месяца (§ 138 AO). Остальная самостоятельная работа — "
                            "Gewerbe. Решает Finanzamt или Gewerbeamt: если сомневаетесь, спросите до регистрации.",
                      "uk": "Вільні професії (§ 18 EStG: інженери, журналісти, митці, викладачі тощо) не реєструють "
                            "Gewerbe: вони лише повідомляють Finanzamt через Fragebogen zur steuerlichen Erfassung "
                            "протягом місяця (§ 138 AO). Інша самостійна робота — це Gewerbe. Вирішує Finanzamt або "
                            "Gewerbeamt: якщо сумніваєтесь, запитайте до реєстрації."},
    "now": {"en": "now", "de": "jetzt", "ru": "сейчас", "uk": "зараз"},
    "insure_title": {"en": "Add your baby to your health insurance",
                     "de": "Baby bei der Krankenkasse anmelden",
                     "ru": "Включить ребёнка в медицинскую страховку",
                     "uk": "Додати дитину до медичного страхування"},
    "insure_detail": {"en": "With statutory insurance, tell your Krankenkasse about the birth (usually with the birth "
                            "certificate) so your child is family-insured (§ 10 SGB V). With private insurance, ask "
                            "your insurer.",
                      "de": "Gesetzlich versichert: Melden Sie die Geburt Ihrer Krankenkasse (meist mit der "
                            "Geburtsurkunde), dann ist Ihr Kind familienversichert (§ 10 SGB V). Privat versichert: "
                            "fragen Sie Ihre Versicherung.",
                      "ru": "При государственной страховке сообщите о рождении в свою Krankenkasse (обычно со "
                            "свидетельством о рождении), тогда ребёнок застрахован в семейной страховке (§ 10 SGB V). "
                            "При частной страховке спросите свою страховую.",
                      "uk": "За державного страхування повідомте про народження свою Krankenkasse (зазвичай зі "
                            "свідоцтвом про народження), тоді дитина застрахована в сімейному страхуванні "
                            "(§ 10 SGB V). За приватного страхування запитайте свою страхову."},
    "taxid_title": {"en": "Wait for your child's tax ID letter",
                    "de": "Auf den Brief mit der Steuer-ID Ihres Kindes warten",
                    "ru": "Дождаться письма с налоговым номером ребёнка (Steuer-ID)",
                    "uk": "Дочекатися листа з податковим номером дитини (Steuer-ID)"},
    "taxid_detail": {"en": "You do not apply for it: the BZSt sends your child's tax ID by post once the birth is "
                           "registered. You need it for Kindergeld. If it does not arrive, ask the registration "
                           "office.",
                     "de": "Sie müssen nichts beantragen: Das BZSt schickt die Steuer-ID Ihres Kindes per Post, sobald "
                           "die Geburt gemeldet ist. Sie brauchen sie für das Kindergeld. Kommt sie nicht, fragen Sie "
                           "die Meldebehörde.",
                     "ru": "Заявление не нужно: BZSt присылает Steuer-ID ребёнка по почте после регистрации рождения. "
                           "Он нужен для Kindergeld. Если письмо не пришло, обратитесь в ведомство регистрации.",
                     "uk": "Заява не потрібна: BZSt надсилає Steuer-ID дитини поштою після реєстрації народження. "
                           "Він потрібен для Kindergeld. Якщо лист не прийшов, зверніться до відомства реєстрації."},
    "by_post": {"en": "comes by post", "de": "kommt per Post", "ru": "придёт по почте", "uk": "прийде поштою"},
}


def _t(key: str, lang: str | None) -> str:
    table = _TEXT[key]
    return table.get((lang or "en")[:2], table["en"])


def _text(i: ChecklistItem) -> str:
    return f"{i.id} {i.title} {i.detail}"


def _with_source(i: ChecklistItem, src: Source) -> list[Source]:
    return i.sources if any(s.url == src.url for s in i.sources) else [*i.sources, src]


# ---------------------------------------------------------------- rename Bürgergeld
_BUERGERGELD = re.compile(r"B(ü|ue)rgergeld", re.I)


def rename_buergergeld(items: list[ChecklistItem], lang: str | None) -> list[ChecklistItem]:
    out = []
    for i in items:
        if not _BUERGERGELD.search(f"{i.title} {i.detail}") or re.search(r"grundsicherungsgeld", _text(i), re.I):
            out.append(i)
            continue
        new = f"Grundsicherungsgeld ({_t('formerly', lang)} Bürgergeld)"   # the old name once, where first seen
        title = _BUERGERGELD.sub(new, i.title, count=1)
        if title != i.title:
            detail = _BUERGERGELD.sub("Grundsicherungsgeld", i.detail)
        else:
            m = _BUERGERGELD.search(i.detail)
            detail = i.detail[:m.start()] + new + _BUERGERGELD.sub("Grundsicherungsgeld", i.detail[m.end():])
        out.append(i.model_copy(update={"title": title, "detail": detail,
                                        "sources": _with_source(i, VERIFIED["grundsicherung"])}))
    return out


# ---------------------------------------------------------------- job loss order
_ALG = re.compile(r"arbeitslosengeld(?!\s*(ii|2))|unemployment benefit(?!\s*(ii|2))|\balg\s*(i|1)\b", re.I)
_JOBCENTER = re.compile(r"jobcenter|grundsicherung|b(ü|ue)rgergeld", re.I)


def order_job_loss(items: list[ChecklistItem]) -> list[ChecklistItem]:
    alg = next((k for k, i in enumerate(items) if _ALG.search(f"{i.id} {i.title}")
                and not _JOBCENTER.search(i.title)), None)
    jc = next((k for k, i in enumerate(items) if _JOBCENTER.search(f"{i.id} {i.title}")
               and not _ALG.search(i.title)), None)
    if alg is None or jc is None or jc > alg:
        return items
    a, j = items[alg], items[jc]
    j = j.model_copy(update={"depends_on": list(dict.fromkeys([*j.depends_on, a.id]))})
    a = a.model_copy(update={"depends_on": [d for d in a.depends_on if d != j.id]})
    rest = [x for k, x in enumerate(items) if k not in (alg, jc)]
    pos = next((k for k, x in enumerate(rest) if x.id in a.depends_on), -1)   # keep ALG after what it needs
    out = rest[:]
    out.insert(max(pos + 1, min(jc, len(out))), a)
    out.insert(out.index(a) + 1, j)
    return out


# ---------------------------------------------------------------- moving from abroad
_BEFORE_LABEL = re.compile(r"before (the |your )?(departure|travel\w*|entry|entering|arrival|visa\w*|"
                           r"you (arrive|enter|travel|leave))|"
                           r"vor (der |dem )?(einreise|abreise|ankunft|visum\w*)|до (въезда|отъезда|приезда|подачи)|"
                           r"перед (въездом|отъездом|поездкой)|до в'їзду|перед в'їздом", re.I)
_AFTER_LABEL = re.compile(r"after (your |the )?(arrival|arriving|entry|entering|moving)|"
                          r"nach (der |dem )?(einreise|ankunft|einzug)|после (въезда|приезда|заселения)|"
                          r"після (в'їзду|приїзду)|within 14 days", re.I)
# Offices and steps that only exist once you live in Germany
_IN_GERMANY = re.compile(r"ausl(ä|ae)nderbeh(ö|oe)rde|immigration office|residence permit|aufenthalts(erlaubnis|titel)|"
                         r"anmeld|register\w* (your )?(address|residence)|b(ü|ue)rgeramt|meldebeh|housing|flat|wohnung|"
                         r"вид на жительство|ВНЖ|регистрац|посвідк|реєстрац", re.I)
_FIRST_FROM_ABROAD = re.compile(r"admission|zulassung|university|hochschul|universit|"
                                r"language (proof|proficiency|level|certificate)|sprach(nachweis|zertifikat|niveau)|"
                                r"proof of funds|blocked account|sperrkonto|finanzierungsnachweis|"
                                r"зачислен|университет|языков|блокир|зарахуван|мовн", re.I)
_HOUSING = re.compile(r"\b(flat|apartment|accommodation|housing|wohnung\s+(finden|suchen)|unterkunft|"
                      r"жиль|квартир|житл)", re.I)


def is_before_entry(i: ChecklistItem) -> bool:
    """Done before entering Germany? Decided by the title and the date label only (a detail often mentions the visa
    of an after-arrival step): an explicit "after arrival" label or an office in Germany wins, then "before travel /
    visa" labels, then visa / entry steps and what comes first from abroad (admission, language proof, funds)."""
    label = i.due_label or ""
    if _AFTER_LABEL.search(label) or _IN_GERMANY.search(i.title):
        return False
    if _BEFORE_LABEL.search(label):
        return True
    return timeline.kind({"id": i.id, "title": i.title}) == "before" or bool(_FIRST_FROM_ABROAD.search(i.title))


def from_abroad(items: list[ChecklistItem], situation: Situation, is_register) -> list[ChecklistItem]:
    """Before-entry steps first (stable), the rest after; a "find a flat" step before registering the address."""
    before = [i for i in items if is_before_entry(i)]
    if not before or len(before) == len(items):
        return items
    after = [i for i in items if not is_before_entry(i)]
    # After-arrival steps come after the before-entry ones on the map too (the divider sits between them):
    # a step with no prerequisite of its own waits for the last before-entry steps.
    sinks = [b.id for b in before if not any(b.id in o.depends_on for o in before)]
    after = [i if i.depends_on else i.model_copy(update={"depends_on": sinks}) for i in after]
    reg = next((i for i in after if is_register(i)), None)
    if reg and not any(_HOUSING.search(i.title) for i in items):
        lang = situation.language
        housing = ChecklistItem(id="housing", title=_t("housing_title", lang), detail=_t("housing_detail", lang),
                                due_label=_t("after_arrival", lang), sources=reg.sources[:1],
                                depends_on=sinks)
        k = after.index(reg)
        after[k] = reg.model_copy(update={"depends_on": list(dict.fromkeys([*reg.depends_on, "housing"]))})
        after.insert(k, housing)
    return [i.model_copy(update={"phase": "before_entry"}) for i in before] + \
        [i.model_copy(update={"phase": "after_entry"}) for i in after]


# ---------------------------------------------------------------- freelance vs trade
_FREELANCE = re.compile(r"freiberuf|freelanc|free-lanc|selbstst(ä|ae)ndig|self-employ|фриланс|самозанят|"
                        r"свободн\w* професс|вільн\w* професі", re.I)
_GEWERBE_STEP = re.compile(r"gewerbe(an|ab)?meld|gewerbe\s+(an|ab)?melden|register (a |your )?(trade|business)|"
                           r"\bgewa ?1\b", re.I)


def freelance_or_trade(items: list[ChecklistItem], goal: str, lang: str | None) -> list[ChecklistItem]:
    gew = [i for i in items if _GEWERBE_STEP.search(f"{i.id} {i.title} {' '.join(i.documents)}")]
    if not gew or not _FREELANCE.search(goal) or any(i.id == "freelance_or_trade" for i in items):
        return items
    step = ChecklistItem(id="freelance_or_trade", title=_t("decide_title", lang), detail=_t("decide_detail", lang),
                         due_label=_t("now", lang), sources=[VERIFIED["estg18"], VERIFIED["ao138"]])
    gids = {i.id for i in gew}
    rest = [i.model_copy(update={"depends_on": list(dict.fromkeys([step.id, *i.depends_on]))}) if i.id in gids else i
            for i in items]
    return [step, *rest]


# ---------------------------------------------------------------- newborn
_BIRTH = re.compile(r"\b(baby|newborn|new-born|born|birth|geboren|geburt|neugeboren)|родил|ребён|ребен|новорожд|"
                    r"народ(ив|ж)|немовл", re.I)
_INSURANCE = re.compile(r"krankenkasse|krankenversicher|health insur|familienversicher|страхов|страхуван", re.I)
_TAXID = re.compile(r"steuer-?id|tax id|identifikationsnummer|идентификационн\w* номер|ідентифікаційн", re.I)
_BIRTH_CERT = re.compile(r"geburtsurkunde|birth certificate|свидетельств\w* о рождении|свідоцтв\w* про народження|"
                         r"standesamt", re.I)


def newborn(items: list[ChecklistItem], goal: str, lang: str | None) -> list[ChecklistItem]:
    if not _BIRTH.search(goal):
        return items
    out = []
    for i in items:
        if _TAXID.search(i.title) and not re.search(r"kindergeld|elterngeld", i.title, re.I):
            i = i.model_copy(update={"title": _t("taxid_title", lang), "detail": _t("taxid_detail", lang),
                                     "due_label": _t("by_post", lang), "documents": [], "document_notes": [],
                                     "sources": _with_source(i, VERIFIED["bzst_idnr"])})
        out.append(i)
    if any(_INSURANCE.search(f"{i.title} {i.detail}") for i in out):
        return out
    cert = next((i for i in out if _BIRTH_CERT.search(f"{i.id} {i.title}")), None)
    step = ChecklistItem(id="child_insurance", title=_t("insure_title", lang), detail=_t("insure_detail", lang),
                         due_label=_t("now", lang), sources=[VERIFIED["sgb5_10"]],
                         depends_on=[cert.id] if cert else [])
    k = out.index(cert) + 1 if cert else 0
    return [*out[:k], step, *out[k:]]


# ---------------------------------------------------------------- all rules
def apply(items: list[ChecklistItem], situation: Situation, goal: str, abroad: bool,
          is_register) -> list[ChecklistItem]:
    """abroad: the person is moving to Germany from another country (agent.origin_type != "de", not leaving)."""
    lang = situation.language
    items = rename_buergergeld(items, lang)
    items = order_job_loss(items)
    if abroad:
        items = from_abroad(items, situation, is_register)
    items = freelance_or_trade(items, goal, lang)
    items = newborn(items, goal, lang)
    return items
