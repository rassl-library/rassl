@echo off
rem Everything after this runs as one line, because an update may replace this file while it is running.
cd /d "%~dp0" & title Library system & (if exist .venv\Scripts\python.exe (.venv\Scripts\python.exe launch.py || pause) else (echo Run setup.bat first. & pause)) & exit
