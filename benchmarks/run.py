"""Evaluate decision coverage, observations and cost using identical seeded fixtures."""

import argparse
import csv
import json
import platform
import random
import statistics
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from time import perf_counter_ns

from backend.logic import Solver, evaluate
from backend.optimization import Selection
from backend.service import Coordinator, RemoteEvidence
from backend.storage import Memory

ROOT = Path(__file__).resolve().parent.parent
METHODS = ("default", "eager", "structural", "defer", "blind", "independent", "random", "ec2", "exact", "greedy", "symbolic")


def workload(seed, size, profile, engine):
    rng = random.Random(seed)
    coordinator = Coordinator(Memory(), RemoteEvidence(Memory()), engine)
    contract = json.loads((ROOT / "contracts/warehouse/inventory.json").read_text())
    contract["initial"] = {"sellable": size + 6, "damaged": size + 1}
    coordinator.put_contract(contract)
    scenario = f"seed-{seed}"
    replica_count = 2 + seed % 3
    replica_ids = [f"{scenario}-replica-{num}" for num in range(replica_count)]
    for replica in replica_ids:
        coordinator.put_replica(replica, scenario, 1)
    event_ids = []
    categories = []
    for i in range(size):
        record = coordinator.append(replica_ids[i % replica_count], "inventory", "remove", {"units": 1},
                                    contract["contract_id"])
        event_ids.append(record["event_id"])
        categories.append(rng.randrange(2))
    if seed % 2:
        modern = f"{scenario}-modern"
        coordinator.put_replica(modern, scenario, 2)
        event = coordinator.append(modern, "inventory", "add", {"sellable": 2, "damaged": 0},
                                   contract["contract_id"], event_ids[::2])
        event_ids.append(event["event_id"])
    snap = coordinator.snapshot(scenario, contract["contract_id"], ["inventory"], event_ids[::-1], True)["snapshot_id"]
    variables = [f"{event}.category" for event in event_ids[:size]]
    entries = []

    def evidence(key, cost, deps, expression, outcomes, truth, is_available=True,
                 source=replica_ids[0], latency_ms=5):
        metadata = {
            "evidence_id": key, "label": key, "source": source, "cost": cost,
            "estimated_bytes": 190, "dependencies": deps, "observation": expression,
            "domain": outcomes, "available": is_available, "associated_events": event_ids[:size],
        }
        entries.append((metadata, truth, latency_ms))

    prerequisite_cost = 12 if profile == "cost-trap" else 1 + seed % 5
    evidence("index", prerequisite_cost, [], 0, [0], 0)
    if profile in ("deep", "cost-trap"):
        evidence("archive", 2, ["index"], 0, [0], 0)
    for i, (variable, value) in enumerate(zip(variables, categories)):
        deps = ["archive"] if profile in ("deep", "cost-trap") else ["index"] if i % 3 != 2 else []
        evidence(f"receipt-{i:02}", 1 + rng.randrange(5), deps, variable, [0, 1], value,
                 profile != "missing" or rng.random() >= .55, replica_ids[i % replica_count], rng.randint(5, 25))
    start = contract["initial"]["sellable"] + (2 if seed % 2 else 0)
    if profile != "missing":
        total_expression = 0
        for variable in variables:
            total_expression = ["+", variable, total_expression]
        evidence("category-summary", 5 + rng.randrange(max(3, size * 4)), [], total_expression,
                 list(range(size + 1)), sum(categories), True, replica_ids[-1], 18)
    evidence("unrelated-log", 7, [], 0, [0], 0)
    catalog = [metadata for metadata, _, _ in entries]
    coordinator.add_catalog(snap, catalog)
    for meta, truth, latency in entries:
        coordinator.remote.record(snap, meta, truth, latency_ms=latency, bandwidth=25000 + seed % 3 * 50000)
    amount = list(dict.fromkeys([start - size - 1, start - size + 1, start - size // 2, start + 1]))
    decisions = [[">=", "sellable", value] for value in amount]
    # Ground truth uses direct arithmetic and is passed only to the scoring step.
    expected = [start - sum(category == 0 for category in categories) >= value for value in amount]
    return coordinator, snap, decisions, expected


def edge_count(outcomes):
    return (sum(outcomes.values()) ** 2 - sum(count ** 2 for count in outcomes.values())) // 2


def ec2_candidate(selection):
    """Uniform-prior adaptive edge cutting with a bundled observation per prerequisite closure."""
    worlds = list(selection.model.worlds())
    outcomes = [tuple(evaluate(expr, world) for expr in selection.decisions) for world in worlds]
    edges = edge_count(Counter(outcomes))
    if edges == 0:
        return set()
    best = None
    for key in selection.candidates:
        bundle = selection.closures[key]
        expressions = [selection.expressions[item] for item in sorted(bundle)]
        groups = defaultdict(Counter)
        for world, outcome in zip(worlds, outcomes):
            signature = tuple(evaluate(expr, world) for expr in expressions)
            groups[signature][outcome] += 1
        expected = Fraction(sum(sum(group.values()) * edge_count(group) for group in groups.values()), len(worlds))
        gain = edges - expected
        cost = selection.cost(bundle)
        if gain > 0:
            rank = (cost != 0, -gain / (cost or 1), cost, key)
            best = min(best, rank) if best else rank
    return selection.closures[best[-1]] if best else set()


def evaluate_method(coordinator, snapshot, expressions, method, seed):
    started = perf_counter_ns()
    _, _, model = coordinator.context(snapshot)
    catalog = coordinator.catalog(snapshot)
    available = [key for key, item in catalog.items() if coordinator.available(item)]
    selection = Selection(model, [model.expression(expr) for expr in expressions], catalog.values(), (), available)
    plans, logs = [], []
    outputs = None
    selected = []
    adaptive_ms = 0
    if method == "default":
        example = next(model.worlds(), None)
        outputs = [evaluate(model.expression(expr), example) if example is not None else None for expr in expressions]
    elif method == "structural":
        # Validate the operation documents for schema conformance and abstain on eligibility.
        snap = coordinator.require("snapshots", snapshot)
        assert all(coordinator.event(event)["ingestion_status"] == "READY" for event in snap["event_ids"])
        outputs = [None for _ in expressions]
    elif method == "eager":
        selected = selection.candidates
    elif method == "independent":
        for expr in expressions:
            plans.append(coordinator.plan(snapshot, [expr], "exact"))
        selected = sorted({key for plan in plans for key in plan["selected"]})
    elif method == "ec2":
        while True:
            _, revision, current = coordinator.context(snapshot)
            start_step = perf_counter_ns()
            step = Selection(current, [current.expression(expr) for expr in expressions],
                             catalog.values(), revision["values"], available)
            bundle = ec2_candidate(step)
            adaptive_ms += (perf_counter_ns() - start_step) / 1e6
            if not bundle:
                break
            report = coordinator.acquire(snapshot, sorted(bundle))
            logs.append(report)
            if not report["accepted"]:
                break
    elif method == "random":
        candidates = selection.candidates.copy()
        random.Random(seed).shuffle(candidates)
        for key in candidates:
            _, revision, current = coordinator.context(snapshot)
            solver = coordinator.solver()
            if all(solver.certify(current, current.expression(expr))["status"].startswith("CERTIFIED")
                   for expr in expressions):
                break
            if key not in revision["values"]:
                logs.append(coordinator.acquire(snapshot, sorted(selection.closures[key])))
    elif method != "defer":
        plans.append(coordinator.plan(snapshot, expressions, method))
        selected = plans[-1]["selected"]
    if selected:
        logs.append(coordinator.acquire(snapshot, selected))

    certification_ms = 0
    calls = sum(plan.get("solver_calls", 0) for plan in plans)
    replay_count = 0
    replay_agrees = True
    if outputs is None:
        final = [coordinator.certify(snapshot, f"order-{index}", expr) for index, expr in enumerate(expressions)]
        outputs = [{"CERTIFIED_TRUE": True, "CERTIFIED_FALSE": False}.get(row["status"]) for row in final]
        certification_ms = sum(row["solver_ms"] for row in final)
        calls += sum(row["solver_calls"] for row in final)
    pipeline_ms = (perf_counter_ns() - started) / 1e6
    replay_started = perf_counter_ns()
    if logs:
        revision = logs[0]["previous_revision"]
        for index, expr in enumerate(expressions):
            coordinator.certify(snapshot, f"order-{index}", expr, revision_id=revision)
        selective = coordinator.replay(snapshot, revision)
        full = coordinator.replay(snapshot, revision, full=True)
        replay_count = len(selective["reevaluated"])
        replay_agrees = all(any(full_row["decision_id"] == row["decision_id"]
                                and full_row["current"] == row["current"] for full_row in full["reevaluated"])
                            for row in selective["reevaluated"])
        selective_keys = {row["decision_id"] for row in selective["reevaluated"]}
        replay_agrees &= all(row["previous"] == row["current"] or row["decision_id"] in selective_keys
                             for row in full["reevaluated"])
    replay_ms = (perf_counter_ns() - replay_started) / 1e6 if logs else 0
    return {
        "method": method, "elapsed_ms": pipeline_ms,
        "cost": sum(log["modeled_cost"] for log in logs), "bytes": sum(log["actual_bytes"] for log in logs),
        "items": sum(len(log["accepted"]) for log in logs),
        "dependency_cost": sum(catalog[key]["cost"] for log in logs for key in log["accepted"]
                               if not isinstance(catalog[key]["observation"], (str, list))),
        "network_ms": sum(log["simulated_ms"] for log in logs), "sync_ms": sum(log["elapsed_ms"] for log in logs),
        "optimization_ms": adaptive_ms + sum(plan.get("elapsed_ms", 0) for plan in plans), "solver_calls": calls,
        "certification_ms": certification_ms, "replayed": replay_count, "replay_audit_ms": replay_ms,
        "replay_agrees": replay_agrees, "status": plans[-1]["status"] if plans else "BASELINE",
        "vector_feasible": all(plan["verified"] for plan in plans) if method in ("exact", "greedy", "symbolic") else None,
        "decisions": len(expressions), "covered": sum(value is not None for value in outputs),
    }, outputs


def quantile(values, proportion):
    ordered = sorted(values)
    point = (len(ordered) - 1) * proportion
    index = int(point)
    return ordered[index] + (ordered[min(index + 1, len(ordered) - 1)] - ordered[index]) * (point - index)


def summarize(rows, instances, engine, elapsed_ms):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["method"]].append(row)
    summaries = []
    for name, group in grouped.items():
        latency = [row["elapsed_ms"] for row in group]
        costs = [row["cost"] for row in group]
        rng = random.Random(841)
        means = [statistics.mean(rng.choices(costs, k=len(costs))) for _ in range(500)]
        summaries.append({
            "name": name, "mean_cost": statistics.mean(costs),
            "cost_ci95": [quantile(means, .025), quantile(means, .975)],
            "mean_bytes": statistics.mean(row["bytes"] for row in group),
            "coverage": sum(row["covered"] for row in group)/sum(row["decisions"] for row in group),
            "incorrect": sum(row["incorrect"] for row in group),
            "p50_ms": statistics.median(latency), "p95_ms": quantile(latency, .95),
            "replay_disagreements": sum(not row["replay_agrees"] for row in group),
        })
    oracle = {row["seed"]: row["cost"] for row in grouped["exact"] if row["vector_feasible"]}
    comparable = {}
    for name in ("eager", "blind", "independent", "greedy", "ec2"):
        matched = [row for row in grouped[name] if row["seed"] in oracle]
        comparable[name] = {
            "runs": len(matched),
            "mean_cost_delta_to_exact": statistics.mean(
                row["cost"] - oracle[row["seed"]] for row in matched) if matched else None,
        }
    return {"comparison_on_feasible_vectors": comparable, "runs": instances, "method_runs": len(rows), "engine": engine, "methods": summaries,
            "platform": platform.platform(), "python": platform.python_version(), "elapsed_ms": elapsed_ms}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", default="auto", choices=("auto", "finite", "z3"))
    parser.add_argument("--seeds", default=24, type=int)
    parser.add_argument("--start-seed", default=100, type=int)
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    config = parser.parse_args()
    if config.seeds < 1 or config.start_seed < 0:
        parser.error("Use at least one nonnegative seed")
    engine = Solver(config.engine).name
    methods = [method for method in METHODS if method != "symbolic" or engine == "z3"]
    started = perf_counter_ns()
    rows = []
    for index in range(config.seeds):
        seed = config.start_seed + index
        size = (2, 3, 4, 5, 6, 7)[index % 6]
        profile = ("shared", "deep", "missing", "cost-trap")[(index // 2) % 4]
        for method in methods:
            coordinator, snapshot, expressions, ground_truth = workload(seed, size, profile, engine)
            result, outputs = evaluate_method(coordinator, snapshot, expressions, method, seed)
            result["incorrect"] = sum(model is not None and model != reality
                                      for model, reality in zip(outputs, ground_truth))
            rows.append({"seed": seed, "size": size, "profile": profile, **result})
    raw, processed = [config.output / kind for kind in ("raw", "processed")]
    for directory in (raw, processed):
        directory.mkdir(parents=True, exist_ok=True)
    with (raw / "measurements.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    summary = summarize(rows, config.seeds, engine, (perf_counter_ns() - started) / 1e6)
    (processed / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
