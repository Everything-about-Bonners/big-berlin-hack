"""Answer-language helpers: fixed answer phrases for the 8 UI languages and a cheap language check.

The writer prompt asks Gemini to answer in the user's language; check_segment() spots text that came back in the
wrong language (e.g. English steps in a Ukrainian answer) so the agent can translate just those strings once.
Phrases written by code (deadline labels, the "register first" title, the assumed-city note) come from the tables
below, so cached answers get them in the right language without another model call."""

import re
from datetime import date

LANGUAGES = {"en": "English", "de": "German", "uk": "Ukrainian", "ar": "Arabic", "ru": "Russian", "tr": "Turkish",
             "es": "Spanish", "fr": "French", "pl": "Polish", "it": "Italian", "fa": "Persian", "vi": "Vietnamese"}


def lang(code: str | None) -> str:
    c = (code or "en").strip().lower()[:2]
    return c or "en"


def language_name(code: str | None) -> str:
    c = lang(code)
    return LANGUAGES.get(c, c)


_T: dict[str, dict[str, str]] = {
    "register_first": {
        "en": "If your address is not registered yet: register it first",
        "de": "Falls Ihre Adresse noch nicht angemeldet ist: zuerst anmelden",
        "uk": "Якщо ваша адреса ще не зареєстрована: спочатку зареєструйте її",
        "ru": "Если ваш адрес ещё не зарегистрирован: сначала зарегистрируйте его",
        "ar": "إذا لم يكن عنوانك مسجلاً بعد: سجّله أولاً",
        "tr": "Adresiniz henüz kayıtlı değilse: önce adresinizi kaydettirin",
        "es": "Si tu dirección aún no está registrada: regístrala primero",
        "fr": "Si votre adresse n'est pas encore déclarée : déclarez-la d'abord",
    },
    "assumed_berlin": {
        "en": "I assumed Berlin. Tell me your city for local rules.",
        "de": "Ich bin von Berlin ausgegangen. Nennen Sie mir Ihre Stadt für die örtlichen Regeln.",
        "uk": "Я припустив, що йдеться про Берлін. Вкажіть своє місто, щоб отримати місцеві правила.",
        "ru": "Я исходил из Берлина. Укажите свой город, чтобы получить местные правила.",
        "ar": "افترضتُ أنك في برلين. أخبرني بمدينتك لمعرفة القواعد المحلية.",
        "tr": "Berlin olduğunu varsaydım. Yerel kurallar için şehrinizi yazın.",
        "es": "He supuesto que se trata de Berlín. Dime tu ciudad para ver las normas locales.",
        "fr": "J'ai supposé qu'il s'agit de Berlin. Indiquez votre ville pour les règles locales.",
    },
    "this_month": {"en": "this month", "de": "diesen Monat", "uk": "цього місяця", "ru": "в этом месяце",
                   "ar": "هذا الشهر", "tr": "bu ay", "es": "este mes", "fr": "ce mois-ci"},
    "within_6_months": {"en": "within 6 months", "de": "innerhalb von 6 Monaten", "uk": "протягом 6 місяців",
                        "ru": "в течение 6 месяцев", "ar": "خلال 6 أشهر", "tr": "6 ay içinde",
                        "es": "en un plazo de 6 meses", "fr": "dans les 6 mois"},
    "within_3_months": {"en": "within 3 months", "de": "innerhalb von 3 Monaten", "uk": "протягом 3 місяців",
                        "ru": "в течение 3 месяцев", "ar": "خلال 3 أشهر", "tr": "3 ay içinde",
                        "es": "en un plazo de 3 meses", "fr": "dans les 3 mois"},
    "wohngeld_note": {
        "en": "paid only from the month you apply (not retroactively).",
        "de": "Wird erst ab dem Monat der Antragstellung gezahlt (nicht rückwirkend).",
        "uk": "Виплачується лише з місяця подання заяви (не заднім числом).",
        "ru": "Выплачивается только с месяца подачи заявления (не задним числом).",
        "ar": "يُدفع فقط اعتبارًا من شهر تقديم الطلب (وليس بأثر رجعي).",
        "tr": "Yalnızca başvurduğunuz aydan itibaren ödenir (geriye dönük değil).",
        "es": "Se paga solo desde el mes en que lo solicitas (no con carácter retroactivo).",
        "fr": "Versée uniquement à partir du mois de la demande (pas de manière rétroactive).",
    },
    "kindergeld_note": {
        "en": "paid retroactively only 6 months before the month the application arrives.",
        "de": "Rückwirkend nur für 6 Monate vor dem Monat gezahlt, in dem der Antrag eingeht.",
        "uk": "Заднім числом виплачується лише за 6 місяців до місяця надходження заяви.",
        "ru": "Задним числом выплачивается только за 6 месяцев до месяца поступления заявления.",
        "ar": "يُدفع بأثر رجعي لمدة 6 أشهر فقط قبل شهر وصول الطلب.",
        "tr": "Geriye dönük olarak yalnızca başvurunun ulaştığı aydan önceki 6 ay için ödenir.",
        "es": "Con carácter retroactivo solo se paga por los 6 meses anteriores al mes en que llega la solicitud.",
        "fr": "Versées rétroactivement pour 6 mois au maximum avant le mois de réception de la demande.",
    },
    "elterngeld_note": {
        "en": "paid retroactively at most 3 months before application.",
        "de": "Rückwirkend höchstens für 3 Monate vor der Antragstellung gezahlt.",
        "uk": "Заднім числом виплачується максимум за 3 місяці до подання заяви.",
        "ru": "Задним числом выплачивается максимум за 3 месяца до подачи заявления.",
        "ar": "يُدفع بأثر رجعي لمدة أقصاها 3 أشهر قبل تقديم الطلب.",
        "tr": "Geriye dönük olarak en fazla başvurudan önceki 3 ay için ödenir.",
        "es": "Con carácter retroactivo como máximo por los 3 meses anteriores a la solicitud.",
        "fr": "Versée rétroactivement pour 3 mois au maximum avant la demande.",
    },
    "kinderzuschlag_note": {
        "en": "paid from the month of application, granted for 6 months.",
        "de": "Ab dem Monat der Antragstellung gezahlt, bewilligt für 6 Monate.",
        "uk": "Виплачується з місяця подання заяви, призначається на 6 місяців.",
        "ru": "Выплачивается с месяца подачи заявления, назначается на 6 месяцев.",
        "ar": "يُدفع اعتبارًا من شهر تقديم الطلب ويُمنح لمدة 6 أشهر.",
        "tr": "Başvuru ayından itibaren ödenir, 6 ay için verilir.",
        "es": "Se paga desde el mes de la solicitud y se concede por 6 meses.",
        "fr": "Versé à partir du mois de la demande, accordé pour 6 mois.",
    },
    "ask_office_title": {
        "en": "Ask the responsible office",
        "de": "Bei der zuständigen Stelle nachfragen",
        "uk": "Зверніться до відповідального відомства",
        "ru": "Обратитесь в ответственное ведомство",
        "ar": "اسأل الجهة المختصة",
        "tr": "Yetkili kuruma danışın",
        "es": "Consulta a la oficina competente",
        "fr": "Renseignez-vous auprès du service compétent",
    },
    "ask_office_detail": {
        "en": "The pages we found do not describe every step. The office named on this page (or the 115 service "
              "number) tells you what applies to you.",
        "de": "Die gefundenen Seiten beschreiben nicht jeden Schritt. Die auf dieser Seite genannte Stelle (oder die "
              "Behördennummer 115) sagt Ihnen, was für Sie gilt.",
        "uk": "Знайдені сторінки описують не всі кроки. Відомство, назване на цій сторінці (або служба 115), "
              "підкаже, що стосується саме вас.",
        "ru": "Найденные страницы описывают не все шаги. Ведомство, указанное на этой странице (или служба 115), "
              "подскажет, что относится именно к вам.",
        "ar": "الصفحات التي وجدناها لا تصف كل الخطوات. الجهة المذكورة في هذه الصفحة (أو رقم الخدمة 115) "
              "تخبرك بما ينطبق عليك.",
        "tr": "Bulduğumuz sayfalar her adımı açıklamıyor. Bu sayfada adı geçen kurum (veya 115 hizmet hattı) "
              "sizin için neyin geçerli olduğunu söyler.",
        "es": "Las páginas encontradas no describen todos los pasos. La oficina indicada en esta página (o el "
              "número de servicio 115) te dirá qué se aplica en tu caso.",
        "fr": "Les pages trouvées ne décrivent pas toutes les étapes. Le service indiqué sur cette page (ou le "
              "numéro 115) vous dira ce qui s'applique à vous.",
    },
}

_MONTHS = {
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec",
    "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
    "uk": "січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня",
    "ru": "января февраля марта апреля мая июня июля августа сентября октября ноября декабря",
    "ar": "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر",
    "tr": "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık",
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
}
_BY_DATE = {"en": "by {d} {m}", "de": "bis {d}. {m}", "uk": "до {d} {m}", "ru": "до {d} {m}", "ar": "بحلول {d} {m}",
            "tr": "{d} {m} tarihine kadar", "es": "antes del {d} de {m}", "fr": "avant le {d} {m}"}


def t(key: str, code: str | None) -> str:
    table = _T[key]
    return table.get(lang(code), table["en"])


def by_date(d: date, code: str | None) -> str:
    c = lang(code)
    c = c if c in _BY_DATE else "en"
    return _BY_DATE[c].format(d=d.day, m=_MONTHS[c].split()[d.month - 1])


def is_register_first_title(title: str) -> bool:
    return title.strip() in {v for v in _T["register_first"].values()}


# --- language check -------------------------------------------------------------------------------------------
_SCRIPT = {"uk": r"[Ѐ-ӿ]", "ru": r"[Ѐ-ӿ]", "ar": r"[؀-ۿ]", "fa": r"[؀-ۿ]"}
# Frequent words that are (nearly) unique to one language; shared words like "an", "die", "de", "en" are left out.
_STOP = {
    "en": "the and for your you with from this that are is be will must can after before within by of to have "
          "has not if it or apply register get check book prepare submit wait now soon then when where which "
          "who need needs required their they at as on into until".split(),
    "de": "und der das für ihre ihr sie mit von ist sind werden wird muss müssen können nach vor innerhalb bei "
          "zum zur nicht wenn oder sich dem den des einen einer eine auf beantragen vorbereiten anmelden jetzt "
          "bis ab beim unterlagen".split(),
    "es": "el los las y para tu su con del que por una es son debes puedes después antes plazo solicitar "
          "solicitud preparar ahora cuando como más está".split(),
    "fr": "le les et pour votre vous avec du des est sont doit après avant dans demande demander préparer "
          "maintenant quand où au aux une".split(),
    "tr": "ve için bir ile olarak gibi sonra önce veya değil ise ancak başvuru başvurun hazırlayın şimdi "
          "kadar her olan bu şu içinde gerekli".split(),
}
_STOP_SETS = {k: set(v) for k, v in _STOP.items()}


def _clean(text: str) -> str:
    text = re.sub(r"https?://\S+", " ", text or "")
    text = re.sub(r"\([^)]*\)|«[^»]*»|„[^“”]*[“”]|\"[^\"]*\"", " ", text)   # official German terms in brackets/quotes
    return text


def check_segment(text: str, code: str | None) -> bool:
    """True when text looks like it is written in the language code (or is too short to tell)."""
    c = lang(code)
    if c != "en" and (text or "").strip().lower() in {"now", "soon", "next", "asap", "today", "later", "anytime"}:
        return False
    s = _clean(text)
    letters = [ch for ch in s if ch.isalpha()]
    if len(letters) < 4:
        return True
    if c in _SCRIPT:
        # word-based: German office names (Jobcenter, Bürgergeld, Dortmund) may stay in Latin script
        words = re.findall(r"[^\W\d_]+", s)
        own = sum(1 for w in words if re.search(_SCRIPT[c], w))
        return own >= 1 and own / len(words) >= 0.34
    # Latin-script target: text mostly in Cyrillic/Arabic is wrong.
    if len(re.findall(r"[Ѐ-ӿ؀-ۿ]", s)) / len(letters) > 0.3:
        return False
    if c not in _STOP_SETS:
        return True
    words = re.findall(r"[^\W\d_]+", s.lower())
    counts = {k: sum(w in st for w in words) for k, st in _STOP_SETS.items()}
    own = counts.get(c, 0)
    best_other = max(v for k, v in counts.items() if k != c)
    return own >= best_other or best_other < 1


def wrong_language(texts: list[str], code: str | None) -> list[int]:
    """Indexes of the texts that are not in the language code."""
    return [i for i, x in enumerate(texts) if x and not check_segment(x, code)]
