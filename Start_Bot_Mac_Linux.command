#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: Python 3 is not installed."
    echo "Please install Python 3.10+ from https://www.python.org/downloads/"
    exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "Setting up Python environment for first time..."
    python3 -m venv .venv
fi

echo "Installing/updating dependencies..."
.venv/bin/pip install -q -r requirements.txt

echo "Starting XAU/USD Signal Bot and opening your browser once ready..."
exec .venv/bin/python main.py --web --open-browser
