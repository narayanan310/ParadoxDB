#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
if [ "${1:-}" = "--compose" ]; then
  exec docker compose up --build
fi
exec "${PARADOX_PYTHON:-.venv/bin/python}" -m uvicorn backend.api:create_app --factory --host 127.0.0.1 --port 8000
