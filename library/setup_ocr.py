"""Download the Sinhala and Tamil reading packs once. Run by setup.bat / setup.sh; needs internet."""
import sys

import requests

from . import db

URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/{}.traineddata"


def main():
    folder = db.DATA / "tessdata"
    folder.mkdir(parents=True, exist_ok=True)
    for lang in ("sin", "tam"):
        f = folder / f"{lang}.traineddata"
        if not f.exists():
            r = requests.get(URL.format(lang), timeout=120)
            r.raise_for_status()
            tmp = f.with_suffix(".part")
            tmp.write_bytes(r.content)
            tmp.replace(f)
        print(f"  {lang}: ready")
    from .ocr import tesseract_langs
    if tesseract_langs() != ["sin", "tam"]:
        print("  Tesseract is not installed, so Sinhala and Tamil covers cannot be read yet. See README.md.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
