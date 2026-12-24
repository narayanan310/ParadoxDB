#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
paradox_run_python="${PARADOX_PYTHON:-.venv/bin/python}"
"$paradox_run_python" -m unittest discover -s tests -v
"$paradox_run_python" -m backend.demo --in-memory --engine "${PARADOX_ENGINE:-auto}"
paradox_results_dir="${PARADOX_RESULTS_DIR:-results}"
"$paradox_run_python" -m benchmarks.run --engine "${PARADOX_ENGINE:-auto}" "$@" --output "$paradox_results_dir"
"$paradox_run_python" -m benchmarks.scale --engine "${PARADOX_ENGINE:-auto}" --output "$paradox_results_dir"
"$paradox_run_python" -m benchmarks.plot --output "$paradox_results_dir"
