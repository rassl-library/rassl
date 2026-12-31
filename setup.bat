@echo off
cd /d "%~dp0"
echo Setting up the library system. This needs internet and takes a few minutes.
where py >nul 2>nul || (echo Python is missing. Install Python 3.12 from https://www.python.org/downloads/ and run this again. & pause & exit /b 1)
if not exist .venv py -3 -m venv .venv || (pause & exit /b 1)
.venv\Scripts\python -m pip install -r requirements.txt || (echo Installation failed. Check the internet connection and run this again. & pause & exit /b 1)
if not exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" winget install --id UB-Mannheim.TesseractOCR -e --accept-package-agreements --accept-source-agreements
echo Getting the Sinhala and Tamil reading packs
.venv\Scripts\python -m library.setup_ocr
echo.
echo Finished. Double-click start.bat to open the library system.
pause
