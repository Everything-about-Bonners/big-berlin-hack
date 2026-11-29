"""Render the two SAMPLE letters for "Snap a letter" (web/samples/). Fictional people and numbers, clearly marked
MUSTER / SAMPLE. Run: .venv/bin/python scripts/make_sample_letters.py  (needs Pillow, a dev dependency)."""

import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "web" / "samples"
FONT_DIR = Path("/usr/share/fonts/truetype")
W, H = 1240, 1754   # A4 at 150 dpi


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    for p in (FONT_DIR / "liberation" / name, FONT_DIR / "dejavu" / "DejaVuSans.ttf"):
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


REG, BOLD = "LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"


def wrap(draw: ImageDraw.ImageDraw, text: str, f, width: int) -> list[str]:
    lines = []
    for para in text.split("\n"):
        words, cur = para.split(" "), ""
        for w in words:
            t = (cur + " " + w).strip()
            if draw.textlength(t, font=f) > width and cur:
                lines.append(cur)
                cur = w
            else:
                cur = t
        lines.append(cur)
    return lines


def letter(sender: list[str], logo: str, recipient: list[str], meta: list[tuple[str, str]], subject: str,
           body: list[tuple[str, str]], footer: str) -> Image.Image:
    img = Image.new("RGB", (W, H), (252, 251, 247))
    d = ImageDraw.Draw(img)
    d.rectangle([90, 80, 106, 190], fill=(30, 60, 120))
    d.text((124, 78), logo, font=font(BOLD, 34), fill=(30, 60, 120))
    y = 124
    for line in sender:
        d.text((124, y), line, font=font(REG, 20), fill=(60, 60, 60))
        y += 26
    d.text((110, 300), sender[0] + " · " + sender[-1], font=font(REG, 15), fill=(110, 110, 110))
    d.line([110, 322, 600, 322], fill=(160, 160, 160), width=1)
    y = 336
    for line in recipient:
        d.text((110, y), line, font=font(REG, 25), fill=(20, 20, 20))
        y += 33
    y = 300
    for k, v in meta:
        d.text((780, y), k, font=font(REG, 17), fill=(100, 100, 100))
        d.text((780, y + 20), v, font=font(BOLD, 21), fill=(20, 20, 20))
        y += 54
    y = max(y, 560) + 30
    for line in wrap(d, subject, font(BOLD, 28), W - 220):
        d.text((110, y), line, font=font(BOLD, 28), fill=(10, 10, 10))
        y += 38
    y += 22
    for kind, text in body:
        f = font(BOLD if kind == "b" else REG, 23)
        for line in wrap(d, text, f, W - 220):
            d.text((110 + (30 if kind == "i" else 0), y), line, font=f, fill=(25, 25, 25))
            y += 32
        y += 14
    d.line([110, H - 130, W - 110, H - 130], fill=(170, 170, 170), width=1)
    for i, line in enumerate(wrap(d, footer, font(REG, 15), W - 220)):
        d.text((110, H - 118 + i * 20), line, font=font(REG, 15), fill=(110, 110, 110))
    # MUSTER / SAMPLE watermark, diagonal, plus a red stamp at the top
    big = Image.new("RGBA", (2 * W, 2 * H), (0, 0, 0, 0))   # drawn large, rotated, then cropped: never clipped
    md = ImageDraw.Draw(big)
    wf = font(BOLD, 130)
    text = "MUSTER / SAMPLE"
    tw = md.textlength(text, font=wf)
    md.text((W - tw / 2, H - 75), text, font=wf, fill=(200, 30, 30, 60))
    big = big.rotate(math.degrees(math.atan2(H, W)), center=(W, H))
    mark = big.crop((W // 2, H // 2, W // 2 + W, H // 2 + H))
    img = Image.alpha_composite(img.convert("RGBA"), mark).convert("RGB")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([780, 90, 1150, 190], radius=10, outline=(200, 30, 30), width=4)
    d.text((800, 100), "MUSTER / SAMPLE", font=font(BOLD, 34), fill=(200, 30, 30))
    d.text((800, 146), "Fiktiv · fictional · demo only", font=font(REG, 20), fill=(200, 30, 30))
    return img


def as_photo(page: Image.Image, seed: int) -> Image.Image:
    """Make the flat page look like a phone photo: slight tilt, table background, soft shadow."""
    rnd = random.Random(seed)
    bg = Image.new("RGB", (W + 160, H + 200), (118, 104, 88))
    noise = Image.effect_noise(bg.size, 18).convert("RGB")
    bg = Image.blend(bg, noise, 0.08)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 120)).filter(ImageFilter.GaussianBlur(6))
    tilt = rnd.uniform(-1.6, 1.6)
    page_r = page.convert("RGBA").rotate(tilt, expand=True, resample=Image.BICUBIC)
    sh_r = shadow.rotate(tilt, expand=True)
    x, y = (bg.width - page_r.width) // 2, (bg.height - page_r.height) // 2
    bg.paste(sh_r, (x + 10, y + 14), sh_r)
    bg.paste(page_r, (x, y), page_r)
    return bg.resize((1200, int(1200 * bg.height / bg.width)), Image.LANCZOS)


def rundfunk() -> Image.Image:
    return letter(
        sender=["ARD ZDF Deutschlandradio", "Beitragsservice", "50656 Köln"],
        logo="Beitragsservice",
        recipient=["Frau", "Mira Beispiel", "Musterstraße 1", "10115 Berlin"],
        meta=[("Datum", "20.11.2026"), ("Beitragsnummer", "123 456 789"), ("Zeitraum", "10/2026 – 12/2026")],
        subject="Zahlungsaufforderung – Rundfunkbeitrag für den Zeitraum 01.10.2026 bis 31.12.2026",
        body=[
            ("p", "Sehr geehrte Frau Beispiel,"),
            ("p", "für Ihre Wohnung in der Musterstraße 1, 10115 Berlin, ist der Rundfunkbeitrag für den oben "
                  "genannten Zeitraum noch offen. Nach unseren Unterlagen ist folgender Betrag fällig:"),
            ("b", "Offener Betrag: 55,08 Euro (3 Monate × 18,36 Euro)"),
            ("p", "Bitte überweisen Sie den Betrag bis zum 12.12.2026 unter Angabe Ihrer Beitragsnummer auf "
                  "folgendes Konto:"),
            ("i", "Empfänger: ARD ZDF Deutschlandradio Beitragsservice"),
            ("i", "IBAN: DE12 3456 7890 1234 5678 90 · BIC: MUSTDEFFXXX"),
            ("p", "Wenn Sie den Betrag bereits bezahlt haben, betrachten Sie dieses Schreiben bitte als "
                  "gegenstandslos. Erfolgt keine Zahlung, müssen wir einen Festsetzungsbescheid erlassen; dabei "
                  "fällt ein Säumniszuschlag von mindestens 8,00 Euro an."),
            ("p", "Sie können sich auch online unter rundfunkbeitrag.de befreien lassen, wenn Sie z. B. Bürgergeld, "
                  "BAföG oder Grundsicherung erhalten."),
            ("p", "Mit freundlichen Grüßen\nIhr Beitragsservice"),
        ],
        footer="MUSTER / SAMPLE – fiktives Demo-Schreiben für BureauCat. Alle Namen, Nummern und Konten sind "
               "erfunden. Kein echtes Schreiben des Beitragsservice.")


def auslaender() -> Image.Image:
    return letter(
        sender=["Landesamt für Einwanderung", "Friedrich-Krause-Ufer 24", "13353 Berlin"],
        logo="Landesamt für Einwanderung",
        recipient=["Herrn", "Omar Musterfeld", "Beispielweg 7", "12043 Berlin"],
        meta=[("Datum", "25.11.2026"), ("Aktenzeichen", "LEA-IV-2026-48213"), ("Sachbearbeitung", "Frau Muster")],
        subject="Terminaufforderung und Bitte um Unterlagen – Verlängerung Ihrer Aufenthaltserlaubnis",
        body=[
            ("p", "Sehr geehrter Herr Musterfeld,"),
            ("p", "Ihr Antrag auf Verlängerung der Aufenthaltserlaubnis ist bei uns eingegangen. Um über den Antrag "
                  "entscheiden zu können, fehlen noch folgende Unterlagen:"),
            ("i", "1. Kopie Ihres gültigen Reisepasses (Reisepass-Nr. C01X00T47)"),
            ("i", "2. Aktueller Arbeitsvertrag und die letzten drei Gehaltsabrechnungen"),
            ("i", "3. Nachweis über Ihre Krankenversicherung"),
            ("i", "4. Aktuelle Meldebescheinigung"),
            ("b", "Bitte reichen Sie die Unterlagen innerhalb von zwei Wochen nach Zugang dieses Schreibens ein "
                  "(per Post oder über das Kontaktformular unter Angabe des Aktenzeichens)."),
            ("p", "Zusätzlich laden wir Sie zur persönlichen Vorsprache am 08.01.2027 um 10:30 Uhr, Raum 214, ein. "
                  "Bringen Sie bitte Ihren Reisepass und ein aktuelles biometrisches Lichtbild mit."),
            ("p", "Werden die Unterlagen nicht fristgerecht vorgelegt, kann über Ihren Antrag nach Aktenlage "
                  "entschieden werden."),
            ("p", "Mit freundlichen Grüßen\nIm Auftrag\nMuster"),
        ],
        footer="MUSTER / SAMPLE – fiktives Demo-Schreiben für BureauCat. Alle Namen, Nummern und Termine sind "
               "erfunden. Kein echtes Schreiben des Landesamts für Einwanderung.")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, page, seed in (("rundfunkbeitrag-zahlungsaufforderung", rundfunk(), 1),
                             ("auslaenderbehoerde-unterlagen", auslaender(), 2)):
        photo = as_photo(page, seed)
        path = OUT / f"{name}.jpg"
        photo.save(path, "JPEG", quality=82, optimize=True, progressive=True)
        thumb = photo.copy()
        thumb.thumbnail((360, 480))
        thumb.save(OUT / f"{name}-thumb.jpg", "JPEG", quality=78, optimize=True)
        print(path, path.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
