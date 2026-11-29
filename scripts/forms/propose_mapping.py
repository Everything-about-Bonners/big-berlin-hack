"""Ask Gemini ONCE (offline, structured output) to propose canonical -> PDF field rules for one form.

Usage: GEMINI_API_KEY=... python scripts/forms/propose_mapping.py app/forms/library/<city>/<slug> [--images DIR]
Writes mapping.proposed.json next to the form (git-ignored). A human/agent then REVIEWS every rule against the
field rects, tooltips and the rendered page (scripts/forms/render_review.py) and writes the final mapping.json.
Never commit a proposal unreviewed. Only field metadata and blank-form images are sent: no user data.
"""

import base64
import json
import os
import sys
from pathlib import Path

import httpx

MODEL = os.environ.get("GEMINI_MAPPING_MODEL", "gemini-3.8-flash")
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
ROOT = Path(__file__).resolve().parents[2]

SCHEMA = {
    "type": "object",
    "properties": {"rules": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "pdf": {"type": "string", "description": "exact PDF field name"},
            "value": {"type": "string", "description": "template for text/combo fields, e.g. '{new_postcode} {new_city}'"},
            "when_key": {"type": "string", "description": "canonical key that decides a checkbox/radio"},
            "when_values": {"type": "array", "items": {"type": "string"}},
            "export": {"type": "string", "description": "radio export value to select, e.g. /Haupt"},
            "confidence": {"type": "number"},
            "reason": {"type": "string"},
        },
        "required": ["pdf", "confidence", "reason"],
    }}},
    "required": ["rules"],
}

PROMPT = """You map the fields of an official German PDF form to our canonical data model.
Canonical keys (person keys are addressed as persons.N.key, N = 0 for the first person, 1 for the second):
{vocab}
Computed lists: household.N.key (the OTHER members of the applicant's household in form row order: person 2,
then the children; keys family_name, first_names, birth_name, birth_date, birth_place, citizenship, sex,
marital_status, relation_de, income_monthly), children.N.key / child.key (child_N_* keys), household_count.
Transforms (pipe after the key): date (DD.MM.YYYY), day, month, year, sex_de, sex_code (W/M/D/X), marital_de,
marital_code (LD/VH/LP/GS/VW), doc_code (PA/RP), dwelling_de, upper, char:N (N-th character, for one-box-per-digit
fields), nospace (IBAN without spaces, use with char:N), digits, slice:A:B, street_only / house_no (split "street"
when the form has a separate house-number box), employment_de, income_de (type of income from employment_status),
eur (amount without the currency sign).
Rules:
- Text/combo field: give `value` as a template, e.g. "{{new_street}}, {{new_addition}}" or "{{persons.0.birth_date|date}}".
- Checkbox: give when_key + when_values (canonical values that tick it). Radio: also give `export`.
- NEVER map sensitive keys (religion, id_number) or signature/date-of-signature fields, official-use fields,
  'Gemeindekennzahl', buttons. Omit fields you cannot map. confidence 0..1.
Form: {title}. The page images show each field box with its index in the field list.
Fields (index, name, type, page, rect [x0,y0,x1,y1] in PDF points, tooltip, nearby printed text, max_len, options, export values):
{fields}"""


def main(form_dir: str, images: str | None) -> None:
    form = Path(form_dir)
    real_path = os.path.realpath(str(form))
    root_path = os.path.realpath(str(ROOT / "app/forms/library"))
    if not real_path.startswith(root_path + os.sep) and real_path != root_path:
        raise ValueError("Invalid path: form_dir must be within app/forms/library")
    key = os.environ.get("GEMINI_API_KEY") or sys.exit("GEMINI_API_KEY is not set")
    fields = json.loads((form / "fields.json").read_text("utf-8"))["fields"]
    vocab = json.loads((ROOT / "app/forms/schemas/fields.json").read_text("utf-8"))
    lines = [f'{i}\t{f["name"]}\t{f["type"]}\tp{f["page"]}\t{f["rect"]}\t{f["tooltip"] or ""}\t{f["near"][:60]}'
             f'\t{f["max_len"] or ""}\t{f["options"] or ""}\t{f["export_values"] or ""}'
             for i, f in enumerate(fields) if f["type"] not in ("button", "signature")]
    vocab_txt = "\n".join(f'- {f["key"]}: {f["label"]} ({f["label_de"]})'
                          + (f' options={f["options"]}' if f.get("options") else "")
                          + (" SENSITIVE" if f.get("sensitive") else "") for f in vocab["fields"])
    meta = json.loads((form / "meta.json").read_text("utf-8")) if (form / "meta.json").exists() else {}
    parts = [{"text": PROMPT.format(vocab=vocab_txt, title=meta.get("title_de", form.name), fields="\n".join(lines))}]
    for png in sorted(Path(images).glob(f"{form.parent.name}-{form.name}-p*.png")) if images else []:
        parts.append({"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png.read_bytes()).decode()}})
    payload = {"contents": [{"role": "user", "parts": parts}],
               "generationConfig": {"responseMimeType": "application/json", "responseSchema": SCHEMA,
                                    "temperature": 0}}
    resp = httpx.post(URL, json=payload, headers={"x-goog-api-key": key}, timeout=300)
    resp.raise_for_status()
    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    rules = json.loads(text)["rules"]
    target_path = form / "mapping.proposed.json"
    real_target = os.path.realpath(str(target_path))
    if not real_target.startswith(root_path + os.sep):
        raise ValueError("Invalid path")
    target_path.write_text(json.dumps({"model": MODEL, "rules": rules}, ensure_ascii=False,
                                                           indent=1) + "\n", "utf-8")
    print(f"{form}: {len(rules)} proposed rules -> mapping.proposed.json")


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[a.index("--images") + 1] if "--images" in a else None)
