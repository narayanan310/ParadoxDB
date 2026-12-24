"""Measure the compiler and certification engine as history and ambiguity grow."""

import argparse
import json
import statistics
import tracemalloc
from pathlib import Path
from time import perf_counter_ns

from backend.contracts import compile_model
from backend.logic import Solver

ROOT = Path(__file__).resolve().parent.parent
CASES = ((16, 0), (64, 4), (256, 4), (1024, 4), (1024, 8), (1024, 12), (1024, 16))


def measure(contract, events, uncertainty, engine, timeout):
    started = perf_counter_ns()
    model = compile_model(contract, events, ["inventory"])
    compile_ms = (perf_counter_ns() - started) / 1e6
    threshold = contract["initial"]["sellable"] - uncertainty // 2
    result = Solver(engine, timeout).certify(model, model.expression([">=", "sellable", threshold]))
    return compile_ms, result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=("auto", "finite", "z3"), default="auto")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout-ms", type=int, default=1000)
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    if min(args.repeats, args.timeout_ms) <= 0:
        parser.error("Use a positive repeat count and timeout")
    engine = Solver(args.engine).name
    base = json.loads((ROOT / "contracts/warehouse/inventory.json").read_text())
    rows = []
    for length, uncertain in CASES:
        contract = base | {"initial": {"sellable": uncertain + 8, "damaged": uncertain + 2}}
        events = [
            {"event_id": f"e{i}", "schema_version": 1, "operation": "remove", "entity_id": "inventory",
             "payload": {"units": 1}} if i < uncertain else
            {"event_id": f"e{i}", "schema_version": 2, "operation": "add", "entity_id": "inventory",
             "payload": {"sellable": 0, "damaged": 1}}
            for i in range(length)
        ]
        samples = [measure(contract, events, uncertain, engine, args.timeout_ms) for _ in range(args.repeats)]
        tracemalloc.start()
        measure(contract, events, uncertain, engine, args.timeout_ms)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rows.append({
            "events": length, "latent_variables": uncertain,
            "compile_ms_median": statistics.median(sample[0] for sample in samples),
            "certification_ms_median": statistics.median(sample[1]["solver_ms"] for sample in samples),
            "statuses": [sample[1]["status"] for sample in samples],
            "peak_python_bytes": peak,
        })
    results = {"engine": engine, "repeats": args.repeats, "timeout_ms": args.timeout_ms, "cases": rows}
    path = args.output / "raw" / "scalability.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
