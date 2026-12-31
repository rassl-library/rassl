@echo off
cd /d "%~dp0"
echo Setting up the library system. This needs internet and takes a few minutes.
where py >nul 2>nul || (echo Python is missing. Install Python 3.12 from https://www.python.org/downloads/ and run this again. & goto failed)
if exist .venv\Scripts\python.exe goto packages
py -3.12 -m venv .venv 2>nul || py -3 -m venv --clear .venv || goto failed
:packages
.venv\Scripts\python -m pip install --disable-pip-version-check -r requirements.txt || (echo Installation failed. Check the internet connection and run this again. & goto failed)
if not exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" winget install --id UB-Mannheim.TesseractOCR -e --source winget --accept-package-agreements --accept-source-agreements
echo Getting the Sinhala and Tamil reading packs
.venv\Scripts\python -m library.setup_ocr || echo English will work. Admin shows a reminder until Sinhala and Tamil are ready.
if "%1"=="quiet" exit /b 0
echo.
echo Finished. Double-click start.bat to open the library system.
pause
exit /b 0
:failed
if not "%1"=="quiet" pause
exit /b 1
