"""app/plan_rules.py: deterministic fixes for the live-test issues (student from abroad, newborn, job loss,
freelance vs Gewerbe, Bürgergeld -> Grundsicherungsgeld). The fixtures are trimmed copies of real live answers."""

from app import agent, plan_rules
from app.models import ChecklistItem, Situation, Source

SRC = [Source(title="Official page", url="https://www.example.berlin.de/x", as_of="2026-11-29")]


def item(id_, title, detail="", due_label="", depends_on=(), documents=()):
    return ChecklistItem(id=id_, title=title, detail=detail, due_label=due_label, sources=SRC,
                         depends_on=list(depends_on), documents=list(documents))


def ids(items):
    return [i.id for i in items]


# ---------------------------------------------------------------- case A: student from Chile
STUDENT = [
    item("documents", "Prepare study admission and proof of funds",
         "Obtain your admission confirmation and open a blocked account.", "now"),
    item("visa", "Apply for a student visa at the German diplomatic mission (Auslandsvertretung)", "", "now",
         ["documents"]),
    item("insurance", "Arrange health insurance cover", "", "before departure"),
    item("register", "Register your residential address (Anmeldung)", "", "within 14 days"),
    item("residence_permit", "Apply for your student residence permit at the Ausländerbehörde", "", "after arrival",
         ["register", "insurance"]),
]


def test_student_from_abroad_gets_phases_and_a_housing_step():
    sit = Situation(service="other", from_country="Chile", language="en")
    out = agent.link_steps(plan_rules.apply(STUDENT, sit, "I want to go to Germany", True, agent.is_register_item))
    assert ids(out) == ["documents", "visa", "insurance", "housing", "register", "residence_permit"]
    assert [i.phase for i in out] == ["before_entry"] * 3 + ["after_entry"] * 3
    housing = out[3]
    assert "landlord" in housing.title.lower() and housing.sources == STUDENT[3].sources
    assert "housing" in out[4].depends_on


def test_housing_step_speaks_the_users_language_and_is_not_doubled():
    sit = Situation(service="other", from_country="Chile", language="ru")
    out = plan_rules.apply(STUDENT, sit, "Хочу учиться в Германии", True, agent.is_register_item)
    assert next(i for i in out if i.id == "housing").title.startswith("Найти жильё")
    again = plan_rules.apply(out, sit, "Хочу учиться в Германии", True, agent.is_register_item)
    assert ids(again).count("housing") == 1


def test_no_phases_inside_germany():
    sit = Situation(service="anmeldung", from_city="Bonn", to_city="Berlin")
    out = plan_rules.apply(STUDENT, sit, "I moved from Bonn to Berlin", False, agent.is_register_item)
    assert all(i.phase is None for i in out) and "housing" not in ids(out)


# ---------------------------------------------------------------- case C: job loss
def test_job_loss_puts_unemployment_benefit_before_the_jobcenter_and_renames():
    items = [
        item("jobseeking", "Register as job-seeking (Arbeitsuchendmeldung)", "", "within 3 days"),
        item("buergergeld", "Apply for Bürgergeld at Jobcenter Köln", "Use the Bürgergeld main form.", "now",
             ["jobseeking"]),
        item("alg1", "Apply for Arbeitslosengeld (unemployment benefit I)", "", "now", ["jobseeking"]),
    ]
    out = agent.link_steps(plan_rules.apply(items, Situation(service="other", language="en"),
                                            "I lost my job in Cologne", False, agent.is_register_item))
    assert ids(out) == ["jobseeking", "alg1", "buergergeld"]
    jc = out[2]
    assert jc.title == "Apply for Grundsicherungsgeld (formerly Bürgergeld) at Jobcenter Köln"
    assert jc.detail == "Use the Grundsicherungsgeld main form."
    assert "alg1" in jc.depends_on
    assert any("arbeitsagentur.de" in s.url for s in jc.sources)


def test_correct_job_loss_order_is_left_alone():
    items = [item("jobseeking", "Register as job-seeking"), item("alg1", "Apply for Arbeitslosengeld I"),
             item("health", "Notify health insurance")]
    assert ids(plan_rules.order_job_loss(items)) == ["jobseeking", "alg1", "health"]


def test_rename_in_german_and_russian():
    de = plan_rules.rename_buergergeld([item("x", "Bürgergeld beantragen")], "de")[0]
    ru = plan_rules.rename_buergergeld([item("x", "Bürgergeld", "Подать заявление на Bürgergeld.")], "ru")[0]
    assert de.title == "Grundsicherungsgeld (früher Bürgergeld) beantragen"
    assert ru.title.startswith("Grundsicherungsgeld (ранее Bürgergeld)") and "Bürgergeld" not in ru.detail
    kept = plan_rules.rename_buergergeld([item("x", "Grundsicherungsgeld (früher Bürgergeld)")], "de")[0]
    assert kept.title == "Grundsicherungsgeld (früher Bürgergeld)"


# ---------------------------------------------------------------- case D: freelance web designer
FREELANCE = [
    item("gewerbeanmeldung", "Gewerbe anmelden (falls Tätigkeit gewerblich ist)", "", "jetzt",
         documents=["Gewerbeanzeige (GewA 1)"]),
    item("elster_prep", "Zugang bei Mein ELSTER einrichten"),
    item("steuerliche_erfassung", "Fragebogen zur steuerlichen Erfassung ausfüllen", "", "", ["elster_prep"]),
]


def test_unsure_freelancer_gets_a_decision_step_first():
    goal = "Ich bin freiberuflicher Webdesigner in Hamburg und will mich selbstständig machen."
    out = plan_rules.apply(FREELANCE, Situation(service="other", language="de"), goal, False, agent.is_register_item)
    assert ids(out)[0] == "freelance_or_trade"
    assert out[0].title == "Klären: freier Beruf oder Gewerbe?"
    assert {s.url for s in out[0].sources} >= {"https://www.gesetze-im-internet.de/estg/__18.html"}
    assert "freelance_or_trade" in next(i for i in out if i.id == "gewerbeanmeldung").depends_on


def test_no_decision_step_for_a_plain_trade():
    out = plan_rules.apply(FREELANCE, Situation(service="other", language="de"), "Ich eröffne einen Kiosk",
                           False, agent.is_register_item)
    assert "freelance_or_trade" not in ids(out)


# ---------------------------------------------------------------- case B: newborn in Bonn (Russian)
NEWBORN = [
    item("birth_certificate", "Получение свидетельства о рождении (Geburtsurkunde)", "", "сейчас"),
    item("tax_id", "Получение Steuer-ID ребёнка", "Подайте заявление на Steuer-ID.", "сейчас",
         ["birth_certificate"], ["Заявление на Steuer-ID"]),
    item("kindergeld_apply", "Подача заявления на Kindergeld в Familienkasse", "", "сейчас", ["birth_certificate"]),
]


def test_newborn_gets_health_insurance_and_a_tax_id_letter():
    goal = "У меня родился ребёнок в Бонне. Какие деньги и документы мне положены?"
    out = plan_rules.apply(NEWBORN, Situation(service="other", language="ru"), goal, False, agent.is_register_item)
    assert ids(out) == ["birth_certificate", "child_insurance", "tax_id", "kindergeld_apply"]
    ins = out[1]
    assert ins.title == "Включить ребёнка в медицинскую страховку" and ins.depends_on == ["birth_certificate"]
    assert ins.sources[0].url.endswith("sgb_5/__10.html")
    tax = out[2]
    assert tax.title.startswith("Дождаться письма") and tax.documents == [] and "bzst.de" in tax.sources[-1].url


def test_no_insurance_step_without_a_birth_or_when_present():
    sit = Situation(service="other", language="en")
    assert ids(plan_rules.newborn(NEWBORN, "How do I get Kindergeld for my 5-year-old?", "en")) == ids(NEWBORN)
    with_ins = [*NEWBORN, item("kk", "Notify your Krankenkasse")]
    assert "child_insurance" not in ids(plan_rules.apply(with_ins, sit, "our baby was born", False,
                                                         agent.is_register_item))


def test_every_added_step_cites_an_official_page():
    from app.domains import official_domains
    off = set(official_domains())
    for src in plan_rules.VERIFIED.values():
        host = src.url.split("/")[2].removeprefix("www.")
        assert any(host == d or host.endswith("." + d) for d in off), host


# ---------------------------------------------------------------- stable questions + city question (#2, #13)
def _understood(monkeypatch, **kw):
    from app.integrations import gemini
    monkeypatch.setattr(gemini, "understand", lambda *a, **k: Situation(**kw))


def test_case_type_questions_are_stable_and_translated(monkeypatch):
    from app.integrations import gemini
    _understood(monkeypatch, service="other", case_type="unemployment", language="ru")
    monkeypatch.setattr(gemini, "clarify", lambda *a, **k: (("improvised", "Random?", ("a", "b")),))
    for _ in range(2):    # the same questions every time, not Gemini's improvised ones
        qs, t, _sit = agent.clarify_questions("Что делать при потере работы в Кёльне?", "ru")
        assert t["id"] == "unemployment"
        assert [q[0] for q in qs] == ["insured_12", "job_end"]
        assert qs[0][1].startswith("Работали ли вы") and qs[1][2][0] == "Уже закончилась"
    qs, _, _ = agent.clarify_questions("I lost my job in Cologne", "en")
    assert qs[0][2] == ("Yes, 12 months or more", "No, less than 12 months", "Not sure")


def test_untranslated_language_falls_back_to_the_localised_generic_questions(monkeypatch):
    from app.integrations import gemini
    _understood(monkeypatch, service="other", case_type="unemployment", language="tr")
    monkeypatch.setattr(gemini, "clarify", lambda *a, **k: (("generic", "Genel?", ("a", "b")),))
    qs, _, _ = agent.clarify_questions("İşimi kaybettim", "tr")
    assert [q[0] for q in qs] == ["generic"]


def test_coming_from_abroad_asks_for_the_city_and_dont_know_gives_a_nationwide_plan(client, monkeypatch):
    _understood(monkeypatch, service="other", from_country="Chile", topic="study in Germany", language="en")
    r = client.post("/api/ask", json={"message": "I want to study in Germany", "clarify": True}).json()
    assert r["clarification"] == "destination_city" and r["checklist"] == []
    r = client.post("/api/ask", json={"message": "I want to study in Germany", "clarify": True,
                                      "city_unknown": True}).json()
    assert r["clarification"] is None
    assert r["situation"]["to_city"] is None and r["situation"]["city_assumed"] is False
    assert "Berlin" not in r["answer"]


def test_live_student_answer_gets_the_right_phases():
    """The live run of 29 Nov 2026 after P0: the permit step's detail mentions the visa, admission came last."""
    live = [
        item("blocked-account", "Set up proof of funds (Blocked Account)", "", "before visa application"),
        item("insurance", "Arrange health insurance coverage", "", "before visa application"),
        item("visa", "Apply for a student visa at the German diplomatic mission", "", "before travel"),
        item("residence-permit", "Apply for a residence permit for study purposes at the Ausländerbehörde",
             "Bring your passport with the national visa you entered with.", "after arrival"),
        item("admission", "Secure university admission and language proficiency proof", "", "now"),
        item("register", "Register your address at the local registration office", "", "within 14 days"),
    ]
    sit = Situation(service="other", from_country="Chile", language="en")
    out = agent.link_steps(plan_rules.apply(live, sit, "I want to go to Germany", True, agent.is_register_item))
    phases = {i.id: i.phase for i in out}
    assert phases["admission"] == phases["visa"] == phases["insurance"] == "before_entry"
    assert phases["residence-permit"] == phases["register"] == phases["housing"] == "after_entry"
    assert [i.phase for i in out] == sorted((i.phase for i in out), key=lambda p: p != "before_entry")


# ---------------------------------------------------------------- #16: do not ask what the goal already says
def _qids(monkeypatch, goal, lang="en", **sit):
    from app.integrations import gemini
    _understood(monkeypatch, service="other", language=lang, **sit)
    monkeypatch.setattr(gemini, "clarify", lambda *a, **k: ())
    return [q[0] for q in agent.clarify_questions(goal, lang)[0]]


def test_goal_with_all_facts_gets_no_questions(monkeypatch):     # the live reproduction of 29 Nov 2026
    goal = "I am a Chilean citizen and want to study in Munich for two years."
    assert _qids(monkeypatch, goal, case_type="residence_permit", from_country="Chile") == []
    goal = "I lost my job in Cologne last week after 3 years at the company."
    assert _qids(monkeypatch, goal, case_type="unemployment") == []


def test_only_the_missing_questions_are_asked(monkeypatch):
    study = _qids(monkeypatch, "I want to study in Germany", case_type="residence_permit")
    assert study == ["citizenship", "duration"]
    assert _qids(monkeypatch, "I lost my job in Cologne", case_type="unemployment") == ["insured_12"]
    later = _qids(monkeypatch, "My job ends next month, what now?", case_type="unemployment")
    assert later == ["insured_12", "job_end"]
    assert _qids(monkeypatch, "У меня родился ребёнок, я работаю по найму, страховка gesetzlich", "ru",
                 case_type="kindergeld") == ["status"]


def test_unsure_freelancer_is_still_asked(monkeypatch):
    sure = "Ich bin Freiberufler (Übersetzer) in Hamburg und will mich anmelden."
    unsure = "Ich bin Webdesigner, Freiberuf oder Gewerbe? Unsicher."
    assert _qids(monkeypatch, sure, "de", case_type="gewerbe") == []
    assert _qids(monkeypatch, unsure, "de", case_type="gewerbe") == ["kind"]


def test_answers_in_about_me_do_not_hide_questions_twice(monkeypatch):
    # only the goal counts; the UI never asks again once answers were given (gemini.CLARIFY_MARKER)
    goal = "I want to study\n\nAbout me:\nHow long? 2 years".split("\n\n")[0]
    assert agent.answered_by_goal("duration", goal, None) is False
