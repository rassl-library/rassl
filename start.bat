@echo off
cd /d "%~dp0"
title Library system
if not exist .venv (echo Run setup.bat first. & pause & exit /b 1)
.venv\Scripts\python run.py
pause
