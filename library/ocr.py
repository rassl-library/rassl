"""Offline reading of cover photos.

1. zxing reads the ISBN barcode. The check digit makes this practically error free.
2. RapidOCR finds every line of text and reads Latin script.
3. Lines it is unsure of are Sinhala or Tamil more often than not, so Tesseract reads those one by one.
"""
import logging
import os
import shutil
import threading
import unicodedata
from pathlib import Path

import cv2
import numpy as np

from . import db
from .extract import isbn13, script

_engine, _lock = None, threading.Lock()


def engine():
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr import RapidOCR
            logging.getLogger("RapidOCR").setLevel(logging.WARNING)
            # Keep low scores: they mark lines that need Tesseract.
            _engine = RapidOCR(params={"Global.text_score": 0.0, "Global.log_level": "warning"})
        return _engine


def tesseract_langs():
    """Sinhala/Tamil packs available to Tesseract, or [] when it is not installed."""
    import pytesseract
    exe = shutil.which("tesseract")
    for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA", "") + r"\Programs"):
        p = Path(base or ".") / "Tesseract-OCR" / "tesseract.exe"
        exe = exe or (str(p) if p.exists() else None)
    if not exe:
        return []
    pytesseract.pytesseract.tesseract_cmd = exe
    local = db.DATA / "tessdata"
    if any(local.glob("*.traineddata")):
        os.environ["TESSDATA_PREFIX"] = str(local)
    try:
        return [l for l in ("sin", "tam") if l in pytesseract.get_languages()]
    except Exception:
        return []


def load(path):
    # imdecode, because cv2.imread cannot open non-English paths on Windows
    return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)


def save_jpeg(path, img, longest, quality=85):
    s = longest / max(img.shape[:2])
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    buf.tofile(str(path))


def barcode_isbn(img):
    import zxingcpp
    for code in zxingcpp.read_barcodes(img):
        got = isbn13(code.text[:13])
        if got:
            return got
    return None


def _tesseract(crop, langs):
    import pytesseract
    best = ("", 0.0)
    for lang, second in [(l, False) for l in langs] + [(l, True) for l in langs]:
        if second and best[1] >= .7:
            break
        # Tesseract reads Tamil and Sinhala best at about 48 pixels high. When unsure, look again larger and
        # in pure black on white, which helps with pale lettering on a coloured band.
        grey = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        f = (72 if second else 48) / grey.shape[0]
        grey = cv2.resize(grey, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC if f > 1 else cv2.INTER_AREA)
        if second:
            grey = cv2.threshold(grey, 0, 255, cv2.THRESH_OTSU)[1]
            grey = 255 - grey if np.median(grey) < 128 else grey
        try:
            d = pytesseract.image_to_data(grey, lang=lang, config="--psm 7", output_type=pytesseract.Output.DICT, timeout=20)
        except (RuntimeError, pytesseract.TesseractError):
            continue
        words = [(w, float(c)) for w, c in zip(d["text"], d["conf"]) if w.strip()]
        if not words:
            continue
        text, conf = " ".join(w for w, _ in words), sum(c for _, c in words) / len(words) / 100
        if script(text) == {"sin": "si", "tam": "ta"}[lang] and conf > best[1]:
            best = (text, conf)
    return best


def read(img, langs=None):
    """Return the lines on a photo, top to bottom: [{text, conf, h, y}]."""
    langs = tesseract_langs() if langs is None else langs
    r = engine()(img, use_det=True, use_cls=True, use_rec=True)   # said in full: the engine remembers the last call
    found = [] if r.boxes is None else list(zip(r.boxes, r.txts, r.scores))
    if langs:
        # RapidOCR drops lines it cannot read at all, which is common for Tamil titles. Get those boxes back.
        every = engine()(img, use_det=True, use_cls=False, use_rec=False).boxes
        middles = [np.mean(b, axis=0) for b, _, _ in found]
        for b in ([] if every is None else every):
            lo, hi = np.min(b, axis=0), np.max(b, axis=0)
            if not any((lo <= m).all() and (m <= hi).all() for m in middles):
                found.append((b, "", 0.0))
    out = []
    for box, text, conf in found:
        box, conf = np.asarray(box, dtype=float), float(conf)
        h = min(np.linalg.norm(box[0] - box[3]), np.linalg.norm(box[0] - box[1]))
        x0, y0 = box.min(0).astype(int)
        x1, y1 = box.max(0).astype(int)
        foreign = any("\u3000" <= ch <= "\u9fff" for ch in text)   # Chinese characters here mean a misread
        if (conf < .85 or foreign) and langs:
            pad = int(h * .25) + 2
            t, c = _tesseract(img[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad], langs)
            # RapidOCR only knows Latin letters and is over 90% sure of real ones. Under 70% it is guessing at shapes.
            if c > .5 and (c > conf or conf < .7 or foreign):
                text, conf, foreign = t, c, False
        if script(text) in ("si", "ta"):
            # Vowel signs above and below stretch the box, so weigh in the letter width
            letters = sum({"L": 1, "M": .4}.get(unicodedata.category(ch)[0], .5) for ch in text if ch not in "\u200c\u200d")
            h = (h * .95 * max(np.linalg.norm(box[0] - box[1]), np.linalg.norm(box[0] - box[3])) / max(letters, 1)) ** .5
        if text.strip() and not foreign:
            out.append({"text": text.strip(), "conf": round(conf, 3), "h": round(float(h), 1), "y": int(y0), "x": int(x0)})
    # Reading order: lines that overlap vertically are one row, read left to right.
    out.sort(key=lambda l: l["y"])
    rows = []
    for l in out:
        if rows and l["y"] < rows[-1][0]["y"] + .5 * rows[-1][0]["h"]:
            rows[-1].append(l)
        else:
            rows.append([l])
    return [l for r in rows for l in sorted(r, key=lambda l: l["x"])]
