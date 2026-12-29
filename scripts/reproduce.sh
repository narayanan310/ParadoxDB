#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
paradox_run_python="${PARADOX_PYTHON:-.venv/bin/python}"
"$paradox_run_python" -m pytest -v -rs
npm --prefix frontend test
"$paradox_run_python" -m backend.demo --in-memory --engine "${PARADOX_ENGINE:-auto}"
paradox_results_dir="${PARADOX_RESULTS_DIR:-results-factorial-v2-z3}"
"$paradox_run_python" -m benchmarks.factorial --engine "${PARADOX_ENGINE:-auto}" --replicates 6 "$@" --output "$paradox_results_dir"
"$paradox_run_python" -m benchmarks.symbolic_stress --output results-symbolic-stress-v3
"$paradox_run_python" -m benchmarks.storage_bench --output results-storage-bench
"$paradox_run_python" -m benchmarks.plot --output "$paradox_results_dir"
