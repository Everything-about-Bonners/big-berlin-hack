"""Render form pages as PNG with every field box and its index in fields.json drawn on top (review aid).

Usage: python scripts/forms/render_review.py app/forms/library/<city>/<slug> OUT_DIR [--filled file.pdf]
With --filled, renders that (filled) PDF instead of the blank original, to eyeball a fill result.
"""

import json
import sys
from pathlib import Path

import pypdfium2 as pdfium
from PIL import ImageDraw

SCALE = 2.0


def main(form_dir: str, out_dir: str, filled: str | None = None) -> None:
    form = Path(form_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fields = json.loads((form / "fields.json").read_text("utf-8"))["fields"]
    pdf = pdfium.PdfDocument(filled or str(form / "form.pdf"), password="")
    if filled:
        pdf.init_forms()
    for pno in range(len(pdf)):
        page = pdf[pno]
        h = page.get_height()
        img = page.render(scale=SCALE, may_draw_forms=True).to_pil().convert("RGB")
        if not filled:
            d = ImageDraw.Draw(img)
            for i, f in enumerate(fields):
                for w in f.get("widgets") or [{"page": f["page"], "rect": f["rect"]}]:
                    if w["page"] != pno:
                        continue
                    x0, y0, x1, y1 = w["rect"]
                    box = [x0 * SCALE, (h - y1) * SCALE, x1 * SCALE, (h - y0) * SCALE]
                    d.rectangle(box, outline=(220, 0, 0) if f["type"] == "text" else (0, 0, 220), width=2)
                    d.text((box[0] + 2, box[1] + 1), str(i), fill=(220, 0, 0))
        img.save(out / f"{form.parent.name}-{form.name}-p{pno}.png")
        print(out / f"{form.parent.name}-{form.name}-p{pno}.png")


if __name__ == "__main__":
    args = sys.argv[1:]
    filled = args[args.index("--filled") + 1] if "--filled" in args else None
    main(args[0], args[1], filled)
