#!/bin/sh
# Linux and macOS. Install Tesseract first: "sudo apt install tesseract-ocr" or "brew install tesseract"
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m library.setup_ocr || true
echo "Finished. Run: .venv/bin/python run.py"
