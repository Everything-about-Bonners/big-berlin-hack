# Official sources and form library — Amtshelfer

Researched 28 Nov 2026. Rule for the agent: **link only to government domains** (allowlist at the bottom).
Never cite third-party copies (buergergeld.org, kindergeld.org, wohngeld.org, university mirrors, form-filler sites).

Legend:
- **PDF** = paper form exists → download, map fields, pre-fill.
- **ONLINE** = official path is online only (BundID / ELSTER) → give link + step-by-step, no PDF.
- Download every PDF manually in a browser, check `Stand` (version date) inside the PDF, run `scan_forms.py`.

---

## 0. Cross-service portals (always useful as links)

| What | URL | Notes |
|---|---|---|
| Bundesportal (search any service, filter by postcode) | https://verwaltung.bund.de | Federal + state + local services, "Amt für alles" |
| BundID (citizen login) | https://id.bund.de/de | Needed for most online applications; eID gives highest trust level |
| ServicePortal Berlin | https://service.berlin.de | Life situations, forms, appointments |
| Familienportal (federal family benefits, finds the responsible Elterngeld office) | https://familienportal.de | BMFSFJ |
| FIM portal (official machine-readable service descriptions, PDF export) | https://fimportal.de | e.g. Wohnsitz Anmeldung = Leistungsschlüssel 99115005104000 |
| Laws (BMG, EStG, BEEG…) | https://www.gesetze-im-internet.de | For citing deadlines |

---

## 1. Anmeldung (residence registration) — deadline **14 days after move-in**

Source for deadline: Berlin and Köln service pages (below). Online with BundID in many cities; PDF needed when going in person with a representative or when the city wants a filled Meldeschein.

| City | Official page | PDF(s) |
|---|---|---|
| Berlin | https://service.berlin.de/dienstleistung/120686/ | Anmeldung: https://www.berlin.de/formularverzeichnis/?formular=/labo/zentrale-einwohnerangelegenheiten/_assets/anmeldung_bei_der_meldebehoerde.pdf · Beiblatt (several flats): https://www.berlin.de/formularverzeichnis/?formular=/labo/zentrale-einwohnerangelegenheiten/_assets/mdb-f402610-beiblatt_zur_anmeldung_blanko.pdf · Wohnungsgeberbestätigung: https://www.berlin.de/formularverzeichnis/?formular=/labo/zentrale-einwohnerangelegenheiten/_assets/mdb-f402544-20161102_wohnungsgeberbestaetigung.pdf |
| München | https://stadt.muenchen.de/service/info/wohnsitzanmeldung/1063475/ | Form links on the page (Anmeldung, Wohnungsgeberbestätigung, several flats). City forms hub: https://www.muenchen.de/leben/service/formulare |
| Hamburg | https://www.hamburg.de/service/info/111202484/ | Beiblatt (several flats): https://fhh1.hamburg.de/Dibis/form/pdf/Formular_Beiblatt_zur_Anmeldung_bei_mehreren_Wohnungen_ab_01.11.2015-barrierefrei_PDF_235_KB_2_Seiten.pdf |
| Köln | https://www.stadt-koeln.de/service/produkte/00415/index.html | Anmeldeformular + Vollmacht under "Downloads und Infos"; Wohnungsgeberbescheinigung: https://www.stadt-koeln.de/service/produkte/20120/index.html |
| Frankfurt | (city service page) | Anmeldung PDF: https://frankfurt.de/-/media/a002ce7fc85545689b40028fd9378728.ashx |
| Dortmund | — | Meldeschein: https://www.dortmund.de/dortmund/projekte/rathaus/verwaltung/amt-fuer-migration/downloads/freizuegigkeitsangelegenheiten/meldeschein.pdf · Wohnungsgeberbestätigung: https://www.dortmund.de/dortmund/projekte/rathaus/verwaltung/amt-fuer-migration/downloads/freizuegigkeitsangelegenheiten/wohnungsgeberbestaetigung.pdf |
| Karlsruhe | — | Meldeschein: https://web1.karlsruhe.de/service/Formulare/ordnungsamt/Wohnsitz_anmelden-Meldeschein.pdf (Stand Mai 2026) · Abmeldung: https://web1.karlsruhe.de/service/Formulare/ordnungsamt/Wohnsitz_Abmeldung.pdf |
| Bonn | https://www.bonn.de/vv/produkte/Anmeldung-nach-dem-Meldegesetz.php | Wohnungsgeberbestätigung: https://www.bonn.de/medien-global/amt-33/Wohnungsgeberbestaetigung.pdf (Stand 06.26). Anmeldung in person by appointment |

Facts worth showing the user:
- No need to deregister at the old German address; it happens automatically (München page).
- Move-in date cannot be in the future (Köln, München).
- Landlord must give the **Wohnungsgeberbestätigung** (§ 19 BMG); without it no registration.

---

## 2. Kindergeld — paid retroactively only **6 months** before the month the application arrives (stated in KG1)

| What | URL | Mode |
|---|---|---|
| Familienkasse downloads (all forms, many languages) | https://www.arbeitsagentur.de/familie-und-kinder/downloads-familie-und-kinder | PDF |
| KG1 Antrag | https://arbeitsagentur.de/datei/kg1-antrag-kindergeld_ba036550.pdf | PDF |
| Anlage Kind (one per child) | https://www.arbeitsagentur.de/datei/kg1-anlagekind_ba013117.pdf | PDF |
| Online application | https://www.arbeitsagentur.de/familie-und-kinder/kindergeld | ONLINE (BundID) |

## 3. Kinderzuschlag (KiZ) — paid from the month of application, granted for 6 months

| What | URL | Mode |
|---|---|---|
| Info + online application | https://www.arbeitsagentur.de/familie-und-kinder/kinderzuschlag-verstehen/kinderzuschlag-anspruch-hoehe-dauer | ONLINE (BundID, no signature needed) |
| Filling notes KiZ 1-H | https://www.arbeitsagentur.de/datei/kiz1-hinweise_ba045000.pdf | info |
| Short application (unchanged situation) | https://arbeitsagentur.de/datei/kiz1-k_ba034985.pdf | PDF |
| Main KiZ application | via the Familienkasse downloads page above | PDF |

## 4. Elterngeld — paid retroactively at most **3 months** before application; forms are per Land

Start at https://familienportal.de (finds the responsible office). Federal unified form ("Bundeseinheitlicher Antrag"), distributed by each Land:

| Land | PDF / page |
|---|---|
| NRW (Bonn) | https://www.bonn.de/medien-global/amt-51/Antragsformular-BEEG-NRW-Stand-April-2024.pdf · online: familienportal.nrw |
| Baden-Württemberg (L-Bank) | https://www.l-bank.de/download/version/b469c9f9-27c1-4f60-a819-677d2565b02f/20260811_antrag_elterngeld_07.26_01-05-2025.pdf (births from 01.05.2025) |
| Niedersachsen | https://www.ms.niedersachsen.de/download/190608/Antrag_auf_Elterngeld.pdf |
| Brandenburg | https://brandenburg.de/media_fast/4/Einheitlicher_Elterngeldantrag_04_2024_DS-barrierefrei.pdf |
| Schleswig-Holstein (fillable PDFs) | https://www.schleswig-holstein.de/DE/landesregierung/ministerien-behoerden/LASG/Aufgaben/KinderUndEltern/kinderElternDownload_node |
| Berlin (Pankow) | https://berlin.de/jugendamt-pankow/_assets/fachdienst-2/dokumente/240612-bundeseinheitlicher-antrag-fuer-geburten-ab-dem-01042024_1.pdf |

Check the birth-date range printed on each form (versions for births from 04/2024 and 04–05/2025 exist).

## 5. Wohngeld — usually granted from the 1st of the month of application; forms are per Land/city

| Where | URL | Mode |
|---|---|---|
| Berlin Formularcenter (Mietzuschuss, Lastenzuschuss, Merkblatt) | https://www.berlin.de/sen/sbw/service/formularcenter/bereich-wohnen/ | PDF (Stand 01.2023) |
| Münster (NRW) | https://www.stadt-muenster.de/wohnungsamt/der-wohngeldantrag.html | PDF + online |
| Mecklenburg-Vorpommern | https://www.regierung-mv.de/Landesregierung/im/Bau/wohnen/wohngeld/wohngeldformulare/ | PDF |
| Sachsen Lastenzuschuss | https://fs.egov.sachsen.de/formserv/getform/Wohngeldantrag_LZ_14177150_Wohngeld_PDF/000-001/Wohngeldantrag_LZ.pdf | PDF |
| Karlsruhe | https://web1.karlsruhe.de/service/Buergerdienste/leistung.php?id=6012865 | PDF + online |

Also needed: **Vermieterbescheinigung** (landlord form from the Wohngeld office).

## 6. Grundsicherungsgeld (formerly Bürgergeld) — replaced Bürgergeld from **01.07.2026**; paid from the 1st of the month of application

| What | URL | Mode |
|---|---|---|
| Forms download centre | https://www.arbeitsagentur.de/arbeitslos-arbeit-finden/downloads-arbeitslos-arbeit-finden | PDF (old "Bürgergeld" forms still valid) |
| Online application | https://www.arbeitsagentur.de/grundsicherung/grundsicherungsgeld-beantragen | ONLINE (jobcenter.digital) |

## 7. Gewerbeanmeldung (GewA 1)

Form is nationally standardised but each municipality publishes its own copy; many are fillable.

| Example | URL |
|---|---|
| Bremen | https://www.buergerservice.bremen.de/sixcms/media.php/5/GEWA1.pdf |
| Dresden | https://www.dresden.de/media/pdf/ordnungsamt/3251_Gewerbe_Anmeldung.pdf |
| Bielefeld | https://bielefeld.de/sites/default/files/datei/2022/320.22_Gewerbe_Gewerbeanmeldung_GewA1_.pdf |
| NRW online | Wirtschafts-Service-Portal.NRW (ONLINE) |

## 8. Tax

| What | URL | Mode |
|---|---|---|
| Fragebogen zur steuerlichen Erfassung (self-employed) | https://www.elster.de/eportal/formulare-leistungen/alleformulare | ONLINE only via ELSTER — no PDF |
| Steuer-ID lost / re-send (BZSt) | https://www.bzst.de/DE/Privatpersonen/SteuerlicheIdentifikationsnummer/steuerlicheidentifikationsnummer_node.html | ONLINE form; ID sent by post only |
| Steuer-ID overview (Bundesportal) | https://verwaltung.bund.de/leistungsverzeichnis/DE/leistung/99102044101000/herausgeber/LeiKa-102730390/region/000000000000 | info |

## 9. Rundfunkbeitrag (broadcast fee) — new flat must be registered

The fee is paid per household (Wohnung), not per person. If a flatmate already pays for the residence, you do not need to pay separately.

| What | URL | Mode |
|---|---|---|
| Neuanmeldung Wohnung | https://service.rundfunkbeitrag.de/e175/e180/Buergerinnen_und_Buerger_Neuanmeldung_Wohnung_0103.pdf | PDF (or online) |
| Change (e.g. move) | https://www.rundfunkbeitrag.de/e175/e5237/Buergerinnen_und_Buerger_Kontoaenderung_0104.pdf | PDF |
| Exemption for second flat | https://www.rundfunkbeitrag.de/e175/e5814/Antrag_auf_Befreiung_von_der_Rundfunkbeitragspflicht_fuer_eine_Nebenwohnung_0121.pdf | PDF |
| Exemption/reduction (social reasons) | https://www.rundfunkbeitrag.de/buergerinnen_und_buerger/formulare/befreiung_oder_ermaessigung_beantragen/index_ger.html | ONLINE → printed PDF; not retroactive |

## 10. Residence permit (Berlin example)

| What | URL | Mode |
|---|---|---|
| Landesamt für Einwanderung | https://www.berlin.de/einwanderung/ | mostly ONLINE now |
| Antrag Aufenthaltstitel (DE/EN/FR/IT) | https://www.berlin.de/formularverzeichnis/?formular=/labo/zuwanderung/_assets/lea-agen1-antrag_engl_frz_ital-112021.pdf | PDF |
| Same in ES/PT/RU | https://www.berlin.de/formularverzeichnis/?formular=/labo/zuwanderung/_assets/lea-agen3-antrag_span_port_russ-112021.pdf | PDF |
| Health insurance leaflet | https://www.berlin.de/einwanderung/_assets/merkblatt_zur_krankenversicherung.pdf | info |

## 11. BAföG

| What | URL | Mode |
|---|---|---|
| All official forms (Formblatt 1–9) | https://www.bafög.de/bafoeg/de/antrag-stellen/alle-antragsformulare/alle-antragsformulare_node.html | PDF |
| Online | https://www.bafoeg-digital.de | ONLINE |

---

## Recommended hackathon set (download these first)

1. Berlin Anmeldung + Berlin Wohnungsgeberbestätigung (section 1)
2. KG1 + Anlage Kind (section 2)
3. Berlin Wohngeld Mietzuschussantrag (section 5)
4. Optional: Rundfunkbeitrag Neuanmeldung (section 9) — short, likely fillable, good "after moving" add-on
5. Optional: one GewA 1 (section 7) for a "freelancer" persona

## Domain allowlist for the agent

```
bafin.de, bundesbank.de, auswaertiges-amt.de,
verwaltung.bund.de, id.bund.de, fimportal.de, gesetze-im-internet.de,
arbeitsagentur.de, familienportal.de, bmfsfj.de, bzst.de, elster.de,
rundfunkbeitrag.de, bafög.de, bafoeg-digital.de,
service.berlin.de, berlin.de, stadt.muenchen.de, muenchen.de, hamburg.de, fhh1.hamburg.de,
stadt-koeln.de, frankfurt.de, bonn.de, dortmund.de, karlsruhe.de, stadt-muenster.de,
l-bank.de, ms.niedersachsen.de, brandenburg.de, schleswig-holstein.de, regierung-mv.de,
fs.egov.sachsen.de, dresden.de, buergerservice.bremen.de, bielefeld.de, serviceportal.gemeinsamonline.de,
wohnsitzanmeldung.gov.de, wohnsitzanmeldung.de, service-bw.de,
make-it-in-germany.com, bamf.de, daad.de, study-in-germany.de, digital.diplo.de, anerkennung-in-deutschland.de
```
Rule: answer links must match this list (or another `*.bund.de` / city / Land domain added after review). Anything else → drop it.

## Caveats

- URLs and dates are from a web search on 28 Nov 2026; files were not downloaded or field-checked from here.
- Berlin `formularverzeichnis/?formular=…` links are viewer wrappers around the PDF; save the actual file when you open it.
- Grundsicherungsgeld replaced Bürgergeld on 01.07.2026; forms may still say "Bürgergeld".
- Elterngeld and Wohngeld forms differ by Land and by birth date / version — store `land` and `stand` in `index.json`.
