"""Reads the table out of an elevator's bid picture (Heritage Cooperative format:
a header with location + time, then Corn / Soybeans / Wheat sections with columns
Delivery | Bid | Basis | Fut Chg).

Uses Tesseract OCR, which is installed in the Docker image."""
from __future__ import annotations

import os
import re
import shutil
from datetime import datetime

from PIL import Image, ImageOps

SECTIONS = {"corn": "corn", "soybeans": "soybeans", "soybean": "soybeans",
            "wheat": "wheat srw", "wheat srw": "wheat srw"}
WIN_PATH = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def _tess():
    import pytesseract
    if not shutil.which("tesseract") and os.path.exists(WIN_PATH):
        pytesseract.pytesseract.tesseract_cmd = WIN_PATH
    return pytesseract


def ocr_available() -> bool:
    try:
        _tess().get_tesseract_version()
        return True
    except Exception:
        return False


def _prepare(img: Image.Image) -> Image.Image:
    """Crop the dark side bars, enlarge, and turn green/red numbers black."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    gray = ImageOps.grayscale(img)
    w, h = gray.size
    px = gray.load()
    step = max(1, h // 200)
    bright = [sum(px[x, y] for y in range(0, h, step)) / len(range(0, h, step)) for x in range(w)]
    keep = [x for x in range(w) if bright[x] > 170]
    if keep and (keep[-1] - keep[0]) > w * 0.4:
        gray = gray.crop((keep[0], 0, keep[-1] + 1, h))
    gray = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)
    return gray.point(lambda v: 0 if v < 200 else 255)


def _num(tokens):
    s = "".join(tokens).replace(",", ".").replace("O", "0").replace("o", "0")
    s = re.sub(r"[^0-9.+\-]", "", s)
    if not s or s in "-+." or "-" == s.strip("."):
        return None
    try:
        return float(s)
    except ValueError:
        m = re.search(r"[+-]?\d*\.\d+", s)
        return float(m.group()) if m else None


def read_bid_picture(file) -> dict:
    """Returns {'location_text', 'time', 'rows': [{crop, delivery, bid, basis}], 'raw'}."""
    pt = _tess()
    img = _prepare(Image.open(file))
    data = pt.image_to_data(img, config="--psm 6", output_type=pt.Output.DICT)
    raw = pt.image_to_string(img, config="--psm 6")

    # group words into lines
    lines = {}
    for i, word in enumerate(data["text"]):
        if not word.strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append((data["left"][i], data["top"][i], word))
    lines = sorted((sorted(ws) for ws in lines.values()), key=lambda ws: min(w[1] for w in ws))

    # column edges from the first "Delivery Bid Basis Fut" header line
    cols = None
    for ws in lines:
        words = [w[2].lower() for w in ws]
        if "bid" in words and "basis" in words:
            pos = {w[2].lower(): w[0] for w in ws}
            cols = (pos["bid"] - 25, pos["basis"] - 25, pos.get("fut", pos["basis"] + 200) - 25)
            break
    out = {"location_text": "", "time": None, "rows": [], "raw": raw}
    m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2})\s*(AM|PM)", raw)
    if m:
        out["time"] = datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%m/%d/%Y %I:%M %p")
    m = re.search(r"^(.*?)\s+Cash Bids", raw, re.M | re.I)
    out["location_text"] = m[1].strip() if m else raw.splitlines()[0] if raw else ""
    if cols is None:
        return out

    crop = None
    for ws in lines:
        text = " ".join(w[2] for w in ws).strip()
        low = text.lower()
        if low in SECTIONS or low.split(" ")[0] in ("corn", "soybeans", "wheat"):
            if not re.search(r"\d", low):
                crop = SECTIONS.get(low, SECTIONS.get(low.split(" ")[0]))
                continue
        if "delivery" in low and "bid" in low:
            continue
        deliv = [w[2] for w in ws if w[0] < cols[0]]
        bid = [w[2] for w in ws if cols[0] <= w[0] < cols[1]]
        basis = [w[2] for w in ws if cols[1] <= w[0] < cols[2]]
        bid_v = _num(bid)
        if bid_v is None:
            # a wrapped delivery label ("27" under "FEB/MARCH"): join it to the row above
            if deliv and out["rows"] and not re.search(r"\d{2}", re.sub(r"\D", "", out["rows"][-1]["delivery"]) or ""):
                out["rows"][-1]["delivery"] += " " + " ".join(deliv)
            continue
        if crop is None:
            continue
        # Heritage prints a dash for an even basis (0 over), so a lone dash is 0, not missing
        dash = bool(basis) and re.fullmatch(r"[-\u2013\u2014_~=]+", "".join(basis))
        out["rows"].append({"crop": crop, "delivery": " ".join(deliv), "bid": bid_v,
                            "basis": 0.0 if dash else _num(basis)})
    return out
