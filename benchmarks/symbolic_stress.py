"""Hard symbolic optimization and non-homogeneous Z3 scaling benchmark (F10)."""

import argparse
import json
import tracemalloc
from pathlib import Path
from time import perf_counter_ns

from backend.contracts import compile_model
from backend.logic import Model, Solver
from backend.optimization import Selection


def equal_cost_cover_case(num_vars, copies, timeout_ms=5000):
    """Many distinct informative observations with multiple equal-cost feasible covers.

    Stresses Z3's deferred PbEq/PbLe lexicographic tie-breaking across many optimal subsets.
    """
    domains = {f"v{i}": [0, 1] for i in range(num_vars)}
    aliases = {f"v{i}": f"v{i}" for i in range(num_vars)}
    model = Model(domains, [], {}, aliases)
    decisions = [["==", f"v{i}", 1] for i in range(num_vars)]
    items = []
    # Root prerequisite shared across copies, creating coupled equal-cost covers.
    items.append({"evidence_id": "p0", "cost": 2, "dependencies": [], "observation": 0})
    items.append({"evidence_id": "p1", "cost": 2, "dependencies": ["p0"], "observation": 0})
    for c in range(copies):
        for i in range(num_vars):
            deps = ["p1"] if c == 0 else []
            items.append({
                "evidence_id": f"c{c:02d}_v{i:02d}",
                "cost": 1 if c == 0 else 3,
                "dependencies": deps,
                "observation": f"v{i}",
            })
    # Extra equal-cost pair sums that tie with direct per-variable observations when cost matches.
    for i in range(0, num_vars - 1, 2):
        items.append({
            "evidence_id": f"pair_{i:02d}",
            "cost": 2,
            "dependencies": ["p1"],
            "observation": ["+", ["*", 2, f"v{i}"], f"v{i+1}"],
        })
    sel = Selection(model, decisions, items)
    return sel, num_vars


def non_homogeneous_model(num_events, timeout_ms=2000):
    """Non-homogeneous multi-entity model using if, floor_div, and ceil_div derived fields."""
    contract = {
        "contract_id": "stress/mixed@1",
        "domain": "stress",
        "version": 1,
        "initial": {"sellable": num_events * 2 + 4, "damaged": num_events + 2, "reserved": 1},
        "derived": {
            "usable": ["-", "sellable", "reserved"],
            "crates": ["floor_div", "sellable", 3],
            "ship_boxes": ["ceil_div", ["-", "sellable", "reserved"], 4],
        },
        "invariants": [[">=", "sellable", 0], [">=", "damaged", 0]],
        "rules": [
            {
                "schema_version": 1, "operation": "remove",
                "payload": {"units": {"min": 1, "max": 100}},
                "variables": {"category": [0, 1]},
                "deltas": {
                    "sellable": ["if", ["==", "category", 0], ["-", 0, "units"], 0],
                    "damaged": ["if", ["==", "category", 1], ["-", 0, "units"], 0],
                },
            },
            {
                "schema_version": 2, "operation": "rebalance",
                "payload": {"delta": {"min": 1, "max": 50}},
                "variables": {"mode": [0, 1, 2]},
                "constraints": [["<=", "mode", 1]],
                "deltas": {
                    "sellable": ["if", ["==", "mode", 0], "delta", ["-", 0, "delta"]],
                    "reserved": ["if", ["==", "mode", 1], "delta", 0],
                },
            },
        ],
    }
    entities = ["e-a", "e-b"]
    events = []
    for i in range(num_events):
        ent = entities[i % 2]
        if i % 3 == 0:
            events.append({"event_id": f"ev{i}", "entity_id": ent, "schema_version": 2,
                           "operation": "rebalance", "payload": {"delta": 1 + (i % 3)}})
        else:
            events.append({"event_id": f"ev{i}", "entity_id": ent, "schema_version": 1,
                           "operation": "remove", "payload": {"units": 1 + (i % 4)}})
    model = compile_model(contract, events, entities)
    decision = ["and", [">=", "e-a.crates", 2], [">=", "e-b.ship_boxes", 2]]
    return model, decision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("results-symbolic-stress"))
    parser.add_argument("--timeout-ms", type=int, default=5000)
    args = parser.parse_args()

    results = {"cover_cases": [], "non_homogeneous_cert": [], "contradiction_check": None}

    # Warm up Z3 once before timing/tracemalloc so num_vars=4 excludes one-time library init.
    warm_sel, _ = equal_cost_cover_case(2, 1, args.timeout_ms)
    warm_sel.plan("symbolic", Solver("z3", timeout_ms=args.timeout_ms))

    # 1. Hard equal-cost coupled-cover cases (comparing symbolic vs exact where tractable).
    for num_vars, copies in ((4, 2), (6, 2), (8, 2), (10, 2), (12, 2)):
        sel, _ = equal_cost_cover_case(num_vars, copies, args.timeout_ms)
        tracemalloc.start()
        t0 = perf_counter_ns()
        sym = sel.plan("symbolic", Solver("z3", timeout_ms=args.timeout_ms))
        sym_ms = (perf_counter_ns() - t0) / 1e6
        _, peak_py = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        row = {
            "num_vars": num_vars, "catalog_items": len(sel.candidates),
            "implicit_worlds": 1 << num_vars,
            "symbolic_status": sym["status"], "symbolic_optimal": sym["optimal"],
            "symbolic_cost": sym["cost"], "symbolic_selected_count": len(sym["selected"]),
            "symbolic_iterations": sym["iterations"], "symbolic_solver_calls": sym["solver_calls"],
            "symbolic_ms": round(sym_ms, 2), "symbolic_peak_py_bytes": peak_py,
            "exact_status": None, "exact_cost": None, "exact_ms": None, "agrees": None,
        }
        if num_vars <= 6 and len(sel.candidates) <= 18:
            ex = sel.plan("exact", Solver("finite", timeout_ms=args.timeout_ms))
            row.update({
                "exact_status": ex["status"], "exact_cost": ex["cost"],
                "exact_ms": round(ex["elapsed_ms"], 2),
                "agrees": (sym["status"] == ex["status"] and sym["selected"] == ex["selected"] and sym["cost"] == ex["cost"]),
            })
        results["cover_cases"].append(row)

    # 2. Non-homogeneous multi-entity Z3 certification with if / floor_div / ceil_div.
    for n in (4, 8, 12, 16, 24):
        model, dec = non_homogeneous_model(n, args.timeout_ms)
        expr = model.expression(dec)
        z3_res = Solver("z3", timeout_ms=args.timeout_ms).certify(model, expr)
        row = {
            "events": n, "latent_vars": len(model.domains),
            "z3_status": z3_res["status"], "z3_ms": round(z3_res["solver_ms"], 2),
            "finite_status": None, "finite_ms": None, "agrees": None,
        }
        if n <= 8:
            fin_res = Solver("finite", timeout_ms=args.timeout_ms).certify(model, expr)
            row.update({
                "finite_status": fin_res["status"], "finite_ms": round(fin_res["solver_ms"], 2),
                "agrees": z3_res["status"] == fin_res["status"],
            })
        results["non_homogeneous_cert"].append(row)

    # 3. Valid-domain contradictory observation check under Z3.
    model, dec = non_homogeneous_model(6, args.timeout_ms)
    var = sorted(model.domains)[0]
    model.constraints.append(["==", var, 0])
    model.constraints.append(["==", var, 1])
    contra = Solver("z3", timeout_ms=args.timeout_ms).certify(model, model.expression(dec))
    results["contradiction_check"] = {"status": contra["status"], "solver_ms": round(contra["solver_ms"], 2)}

    args.output.mkdir(parents=True, exist_ok=True)
    out_file = args.output / "summary.json"
    out_file.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
