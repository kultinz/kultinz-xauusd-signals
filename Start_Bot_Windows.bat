@echo off
title XAU/USD Gold Signal Bot - Easy Setup
cd /d "%~dp0"

set "PYTHON_CMD="
where python >nul 2>&1 && set "PYTHON_CMD=python"
if not defined PYTHON_CMD (
    where py >nul 2>&1 && set "PYTHON_CMD=py -3"
)
if not defined PYTHON_CMD (
    echo ERROR: Python 3 is not installed or not in your PATH.
    echo Please download Python 3.10+ from https://www.python.org/downloads/
    echo IMPORTANT: Check the box "Add Python to PATH" during installation.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Setting up Python environment for first time...
    %PYTHON_CMD% -m venv .venv
)

echo Installing/updating dependencies...
".venv\Scripts\pip.exe" install -q -r requirements.txt

echo Starting XAU/USD Signal Bot and opening your browser once ready...
".venv\Scripts\python.exe" main.py --web --open-browser
pause
