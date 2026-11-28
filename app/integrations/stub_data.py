"""Canned data used ONLY when an integration runs in stub mode. Every response carries mode="stub (...)".
Facts here were checked by hand on the as_of date; live mode replaces them with Tavily results."""

AS_OF = "2026-11-28"

OFFICIAL_PAGES = [
    {
        "title": "Anmeldung einer Wohnung – Service Berlin",
        "url": "https://service.berlin.de/dienstleistung/120686/",
        "content": (
            "Wer eine Wohnung bezieht, muss sich innerhalb von zwei Wochen nach dem Einzug bei der "
            "Meldebehörde anmelden. Erforderlich: Personalausweis oder Reisepass, Anmeldeformular, "
            "Wohnungsgeberbestätigung (Einzugsbestätigung des Vermieters). Persönliche Vorsprache oder "
            "elektronische Anmeldung mit Online-Ausweis."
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
]
