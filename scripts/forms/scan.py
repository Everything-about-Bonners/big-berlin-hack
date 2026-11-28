"""Extract every AcroForm field of an official PDF to fields.json (build tool, not shipped).

Usage: python scripts/forms/scan.py app/forms/library/<city>/<slug>/form.pdf [...]
Writes fields.json next to each form.pdf: name, type, page, rect, tooltip, max_len, options, export values,
plus `near` = printed text closest to the widget (left of / above it), to review mappings against the paper form.
Flat PDFs (no fields) get `text_boxes` instead: every printed line with its position, for overlay placement.
"""

import json
import os
import sys
from pathlib import Path

import pdfplumber
from pypdf import PdfReader


def _type(field) -> str:
    ft = field.get("/FT")
    flags = int(field.get("/Ff", 0))
    if ft == "/Btn":
        if flags & (1 << 16):
            return "button"
        return "radio" if flags & (1 << 15) else "checkbox"
    if ft == "/Ch":
        return "combo" if flags & (1 << 17) else "list"
    if ft == "/Sig":
        return "signature"
    return "text"


def _full_name(obj) -> str:
    parts = []
    while obj is not None:
        if "/T" in obj:
            parts.append(str(obj["/T"]))
        obj = obj.get("/Parent")
        obj = obj.get_object() if obj is not None else None
    return ".".join(reversed(parts))


def _inherited(obj, key):
    while obj is not None:
        if key in obj:
            return obj[key]
        obj = obj.get("/Parent")
        obj = obj.get_object() if obj is not None else None
    return None


def _lines(page) -> list[dict]:
    words = page.extract_words(keep_blank_chars=True, use_text_flow=False, x_tolerance=1.5)
    h = float(page.height)
    return [{"text": w["text"], "x0": round(w["x0"], 1), "x1": round(w["x1"], 1),
             "top": round(w["top"], 1), "y_pdf": round(h - w["bottom"], 1)} for w in words]


def _near(lines: list[dict], rect: list[float], page_h: float) -> str:
    x0, y0, x1, y1 = rect
    top = page_h - y1   # widget top in pdfplumber coordinates
    best = []
    for ln in lines:
        dy = top - ln["top"]
        # label above the widget (within 30pt) and horizontally overlapping, or left of it on the same row
        above = 0 <= dy <= 30 and ln["x0"] < x1 and ln["x1"] > x0 - 5
        left = abs(ln["top"] - top) <= 8 and ln["x1"] <= x0 + 2 and x0 - ln["x1"] < 200
        if above or left:
            best.append((abs(dy) + (0 if above else 5), ln["text"]))
    return " | ".join(t for _, t in sorted(best)[:3])


def scan(pdf_path: Path) -> dict:
    reader = PdfReader(str(pdf_path))
    encrypted = reader.is_encrypted
    if encrypted:
        reader.decrypt("")
    out = {"file": pdf_path.name, "pages": len(reader.pages), "encrypted": encrypted, "fields": []}
    with pdfplumber.open(str(pdf_path), password="") as plumb:
        page_lines = [_lines(p) for p in plumb.pages]
        heights = [float(p.height) for p in plumb.pages]
    by_name: dict[str, dict] = {}
    for pno, page in enumerate(reader.pages):
        for annot in page.get("/Annots") or []:
            w = annot.get_object()
            if w.get("/Subtype") != "/Widget":
                continue
            name = _full_name(w)
            field = w if "/T" in w else w["/Parent"].get_object()
            ftype = _type({"/FT": _inherited(w, "/FT"), "/Ff": _inherited(w, "/Ff") or 0})
            rect = [round(float(v), 1) for v in w["/Rect"]]
            ap = w.get("/AP", {}).get("/N")
            exports = ([str(k) for k in ap.get_object().keys() if k != "/Off"]
                       if ap is not None and ftype in ("checkbox", "radio") else [])
            entry = by_name.setdefault(name, {
                "name": name, "type": ftype, "page": pno, "rect": rect,
                "tooltip": str(field.get("/TU", "")) or None,
                "max_len": int(_inherited(w, "/MaxLen")) if _inherited(w, "/MaxLen") else None,
                "options": [str(o[1] if isinstance(o, list) else o) for o in (field.get("/Opt") or [])] or None,
                "export_values": [], "widgets": [],
                "near": _near(page_lines[pno], rect, heights[pno]),
            })
            entry["export_values"] += [e for e in exports if e not in entry["export_values"]]
            entry["widgets"].append({"page": pno, "rect": rect, "export": exports[0] if exports else None})
    out["fields"] = sorted(by_name.values(), key=lambda f: (f["page"], -f["rect"][3], f["rect"][0]))
    for f in out["fields"]:
        if len(f["widgets"]) == 1:
            del f["widgets"]
    if not out["fields"]:
        out["text_boxes"] = [{"page": i, **ln} for i, lines in enumerate(page_lines) for ln in lines]
    return out


ROOT = Path(__file__).resolve().parent.parent.parent


def main(paths: list[str]) -> None:
    for path_str in paths:
        p = Path(path_str)
        real_path = os.path.realpath(str(p))
        root_path = os.path.realpath(str(ROOT / "app/forms/library"))
        if not real_path.startswith(root_path + os.sep) and real_path != root_path:
            raise ValueError(f"Invalid path: {p} must be within app/forms/library")
        data = scan(p)
        target_path = p.parent / "fields.json"
        real_target = os.path.realpath(str(target_path))
        if not real_target.startswith(root_path + os.sep):
            raise ValueError("Invalid path")
        target_path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", "utf-8")
        print(f"{p}: {len(data['fields'])} fields, {data['pages']} pages, encrypted={data['encrypted']}")


if __name__ == "__main__":
    main(sys.argv[1:])
