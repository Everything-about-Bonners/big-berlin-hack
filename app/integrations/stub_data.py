"""Official Berlin Bürgeramt pages used as citations and fallback stub."""

AS_OF = "2026-11-28"

OFFICIAL_PAGES = [
    {
        "title": "Anmeldung einer Wohnung – Dienstleistungen – Service Berlin",
        "url": "https://service.berlin.de/dienstleistung/120686/",
        "content": (
            "Sie sind nach Berlin gezogen? Dann müssen Sie sich innerhalb von 14 Tagen anmelden. "
            "Erforderliche Unterlagen: Personalausweis oder Reisepass, Einzugsbestätigung des Wohnungsgebers "
            "(Vermieterbescheinigung) sowie das ausgefüllte Anmeldeformular. Die Anmeldung ist gebührenfrei."
        ),
    },
    {
        "title": "Termin buchen – Service Berlin",
        "url": "https://service.berlin.de/terminvereinbarung/",
        "content": "Termine für Bürgerämter online buchen oder telefonisch über 115.",
    },
    {
        "title": "Bundesmeldegesetz § 17 Anmeldung, Abmeldung",
        "url": "https://www.gesetze-im-internet.de/bmg/__17.html",
        "content": (
            "Wer eine Wohnung bezieht, hat sich innerhalb von zwei Wochen nach dem Einzug bei der "
            "Meldebehörde anzumelden."
        ),
    },
    {
        "title": "Antrag auf Kindergeld (KG1) – Familienkasse",
        "url": "https://arbeitsagentur.de/datei/kg1-antrag-kindergeld_ba036550.pdf",
        "content": (
            "Offizieller Antrag auf Kindergeld (KG1). Kindergeld wird rückwirkend nur für 6 Monate "
            "vor dem Monat gezahlt, in dem der Antrag eingeht."
        ),
    },
    {
        "title": "Wohngeld Formularcenter – Bereich Wohnen",
        "url": "https://www.berlin.de/sen/sbw/service/formularcenter/bereich-wohnen/",
        "content": "Formularcenter für den Wohngeldantrag (Mietzuschuss, Lastenzuschuss) in Berlin.",
    },
    {
        "title": "Neuanmeldung einer Wohnung – Rundfunkbeitrag",
        "url": "https://service.rundfunkbeitrag.de/e175/e180/Buergerinnen_und_Buerger_Neuanmeldung_Wohnung_0103.pdf",
        "content": "Formular zur Neuanmeldung einer Wohnung beim Beitragsservice von ARD, ZDF und Deutschlandradio.",
    },
    {
        "title": "Gewerbeanmeldung (GewA 1) – Bremen",
        "url": "https://www.buergerservice.bremen.de/sixcms/media.php/5/GEWA1.pdf",
        "content": "Formular zur Gewerbeanmeldung (GewA 1) nach § 14 GewO oder § 55c GewO für die Stadt Bremen.",
    },
    {
        "title": "Basiskonto - BaFin",
        "url": "https://www.bafin.de/DE/Verbraucher/Bank/Produkte/Basiskonto/basiskonto_node.html",
        "content": (
            "Jeder Verbraucher, der sich rechtmäßig in der EU aufhält, hat das Recht auf ein Basiskonto. "
            "Hierfür wird in der Regel ein amtlicher Ausweis benötigt. Oftmals verlangen Banken zusätzlich "
            "die Meldebescheinigung vom Bürgeramt."
        ),
    },
    {
        "title": "Sperrkonto (Blocked Account) - Auswärtiges Amt",
        "url": "https://www.auswaertiges-amt.de/de/sperrkonto/375486",
        "content": (
            "Ein Sperrkonto (Blocked Account) dient internationalen Studierenden als Nachweis der "
            "finanziellen Mittel (Finanzierungsnachweis) für das Visum. Ein reguläres Basiskonto "
            "reicht hierfür nicht aus."
        ),
    },
]


# "Do it directly" (GET /api/actions): hand-checked on 2026-11-29 against the live pages. Every URL is a link on
# (or is) its source page; the phone and hours strings are copied exactly from the source page.
ACTIONS_AS_OF = "2026-11-29"
_B120686 = ("Anmeldung einer Wohnung – Dienstleistungen – Service Berlin", "https://service.berlin.de/dienstleistung/120686/")
_BTERMIN = ("Termin buchen – Service Berlin", "https://service.berlin.de/terminvereinbarung/")
BERLIN_ACTIONS = {
    "anmeldung": [
        {"kind": "online_service", "label": "Register online (Online-Anmeldung, needs BundID and eID)",
         "value": "https://serviceportal.gemeinsamonline.de/Onlinedienste/Service/Entry/EWA", "step": "register",
         "source": _B120686},
        {"kind": "account", "label": "Create or log in to your BundID account",
         "value": "https://service.berlin.de/nutzerkonten/bundid/", "step": "account", "source": _B120686},
        {"kind": "booking", "label": "Book a Bürgeramt appointment",
         "value": "https://service.berlin.de/terminvereinbarung/", "step": "appointment", "source": _BTERMIN},
        {"kind": "phone", "label": "Bürgertelefon 115", "value": "(030) 115", "step": "appointment",
         "source": _B120686},
        {"kind": "hours", "label": "Bürgertelefon 115 hours", "value": "Montag - Freitag, 08:00 - 18:00 Uhr",
         "step": "appointment", "source": _B120686},
    ],
}
