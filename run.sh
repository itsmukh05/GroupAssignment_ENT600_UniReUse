#!/usr/bin/env bash
# UniReUse launcher for Linux and macOS.
#   ./run.sh          -> only this computer
#   ./run.sh --lan    -> share on your Wi-Fi
cd "$(dirname "$0")" || exit 1

PY=$(command -v python3 || command -v python)
if [ -z "$PY" ]; then
  echo "Python 3.9+ was not found. Install it from https://www.python.org/downloads/"
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "Setting up UniReUse for the first time (needs internet, about a minute)..."
  "$PY" -m venv .venv || { echo "Could not create a virtual environment (on Ubuntu/Debian try: sudo apt install python3-venv)"; exit 1; }
  .venv/bin/python -m pip install --quiet --upgrade pip
  .venv/bin/python -m pip install --quiet -r requirements.txt || { echo "Install failed - check your internet connection."; exit 1; }
fi

exec .venv/bin/python run.py "$@"
