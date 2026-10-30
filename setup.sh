#!/usr/bin/env bash
# MTDS — one-shot setup for Linux / macOS.
# Creates a virtualenv, installs dependencies, and seeds a .env file.
set -euo pipefail

cd "$(dirname "$0")"

PY="${PYTHON:-python3}"

echo ">> Creating virtual environment (.venv) ..."
"$PY" -m venv .venv

# shellcheck disable=SC1091
source .venv/bin/activate

echo ">> Upgrading pip ..."
python -m pip install --upgrade pip >/dev/null

echo ">> Installing dependencies ..."
pip install -r requirements.txt

if [ ! -f .env ]; then
  echo ">> Creating .env from .env.example (edit it to add DB credentials) ..."
  cp .env.example .env
else
  echo ">> .env already exists — leaving it untouched."
fi

echo ""
echo "Setup complete."
echo "  1) Edit .env to set MTDS_DATA_BACKEND and (for live data) MTDS_ORACLE_* credentials."
echo "  2) Start the app:  source .venv/bin/activate && ./serve.sh"
echo "     (or for dev:     source .venv/bin/activate && python -m app)"
