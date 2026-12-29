#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
"${PARADOX_PYTHON:-python3}" -m venv .venv
.venv/bin/python -m pip install -e '.[research,test,plots]'
npm --prefix frontend ci --no-audit --no-fund
npm --prefix frontend run build
