"""Render page 1 (or meta.json thumbnail_page) of each blank official form to thumb.png (shown next to the download in the UI).

Usage: python scripts/forms/thumbnail.py app/forms/library/*/*/
Build-time only (pypdfium2 comes with pdfplumber in requirements-dev.txt); the app just serves the PNG.
"""

import json
import sys
from pathlib import Path

import pypdfium2 as pdfium

WIDTH = 240


def main(dirs: list[str]) -> None:
    for d in map(Path, dirs):
        meta = json.loads((d / "meta.json").read_text("utf-8"))
        page = pdfium.PdfDocument(str(d / "form.pdf"), password="")[meta.get("thumbnail_page", 0)]
        img = page.render(scale=WIDTH / page.get_width()).to_pil().convert("L")
        img.save(d / "thumb.png", optimize=True)
        print(d / "thumb.png", (d / "thumb.png").stat().st_size)


if __name__ == "__main__":
    main(sys.argv[1:])
