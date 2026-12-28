@echo off
title XAU/USD Gold Signal Bot - Easy Setup
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Setting up Python environment for first time...
    python -m venv .venv
)

echo Installing dependencies...
".venv\Scripts\pip.exe" install -q -r requirements.txt

echo Opening the Easy Setup Page in your browser...
start "" "http://127.0.0.1:8080"

echo Starting XAU/USD Signal Bot (keep this window open)...
".venv\Scripts\python.exe" main.py --web
pause
