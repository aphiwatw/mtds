#!/usr/bin/env bash
# MTDS — start the server (Linux / macOS).
# Uses gunicorn if available, otherwise falls back to the Flask dev server.
set -euo pipefail

cd "$(dirname "$0")"

if [ -d .venv ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

# Read host/port from .env if present (defaults match config.py).
HOST="${MTDS_HOST:-127.0.0.1}"
PORT="${MTDS_PORT:-5000}"
if [ -f .env ]; then
  HOST="$(grep -E '^MTDS_HOST=' .env | tail -1 | cut -d= -f2- || true)"; HOST="${HOST:-127.0.0.1}"
  PORT="$(grep -E '^MTDS_PORT=' .env | tail -1 | cut -d= -f2- || true)"; PORT="${PORT:-5000}"
fi

if command -v gunicorn >/dev/null 2>&1; then
  echo ">> Starting Lumentum LITEVIEW with gunicorn on ${HOST}:${PORT} ..."
  exec gunicorn --bind "${HOST}:${PORT}" --workers 3 "app:app"
else
  echo ">> gunicorn not found; using Flask dev server on ${HOST}:${PORT} ..."
  exec python -m app
fi
