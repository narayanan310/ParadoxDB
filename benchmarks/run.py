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

from backend.contracts import balanced_sum
from backend.logic import Solver, evaluate
from backend.optimization import Selection
from backend.service import Coordinator, RemoteEvidence
from backend.storage import Memory

ROOT = Path(__file__).resolve().parent.parent
METHODS = (
    "default", "eager", "structural", "defer", "blind", "independent",
    "random", "ec2", "exact", "exact_partial", "greedy", "ces_adaptive",
    "ces_adaptive_exact", "symbolic",
)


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
        total_expression = balanced_sum(variables)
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


def joint_workload(seed, size, profile, engine):
    """Multi-entity workload with per-entity summaries and a cheaper batched export."""
    rng = random.Random(seed)
    coordinator = Coordinator(Memory(), RemoteEvidence(Memory()), engine)
    contract = json.loads((ROOT / "contracts/warehouse/inventory.json").read_text())
    contract["initial"] = {"sellable": size + 4, "damaged": size + 2}
    coordinator.put_contract(contract)
    scenario = f"joint-{seed}"
    entities = ("warehouse-a", "warehouse-b")
    replicas = [f"{scenario}-{entity}" for entity in entities]
    for replica in replicas:
        coordinator.put_replica(replica, scenario, 1)
    event_ids = []
    categories = {entity: [] for entity in entities}
    counts = {entity: max(1, (size + index) // 2) for index, entity in enumerate(entities)}
    for entity, replica in zip(entities, replicas):
        for _ in range(counts[entity]):
            record = coordinator.append(replica, entity, "remove", {"units": 1}, contract["contract_id"])
            event_ids.append(record["event_id"])
            categories[entity].append(rng.randrange(2))
    vars_a = [f"{eid}.category" for eid in event_ids[:counts["warehouse-a"]]]
    vars_b = [f"{eid}.category" for eid in event_ids[counts["warehouse-a"]:]]
    snap = coordinator.snapshot(scenario, contract["contract_id"], list(entities), event_ids, True)["snapshot_id"]
    entries = []

    def evidence(key, cost, deps, expression, outcomes, truth, is_available=True,
                 source=replicas[0], latency_ms=5):
        metadata = {
            "evidence_id": key, "label": key, "source": source, "cost": cost,
            "estimated_bytes": 210, "dependencies": deps, "observation": expression,
            "domain": outcomes, "available": is_available, "associated_events": event_ids,
        }
        entries.append((metadata, truth, latency_ms))

    sum_a = balanced_sum(vars_a)
    sum_b = balanced_sum(vars_b)
    truth_a = sum(categories["warehouse-a"])
    truth_b = sum(categories["warehouse-b"])
    radix = counts["warehouse-b"] + 1
    prereq_deps = ["shared-index"] if profile in ("deep", "cost-trap") else []
    if profile in ("deep", "cost-trap"):
        index_cost = 6 if profile == "cost-trap" else 3 + seed % 3
        evidence("shared-index", index_cost, [], 0, [0], 0)
    # Per-entity receipts are intentionally pricier than summaries when multiple items are removed.
    for index, (var, value) in enumerate(zip(vars_a, categories["warehouse-a"])):
        evidence(f"a-receipt-{index}", 3 + rng.randrange(3), prereq_deps, var, [0, 1], value,
                 profile != "missing" or index == 0, replicas[0], 10)
    for index, (var, value) in enumerate(zip(vars_b, categories["warehouse-b"])):
        evidence(f"b-receipt-{index}", 3 + rng.randrange(3), prereq_deps, var, [0, 1], value,
                 profile != "missing" or index == 0, replicas[1], 10)
    cost_a = 4 + rng.randrange(3)
    cost_b = 4 + rng.randrange(3)
    evidence("summary-a", cost_a, prereq_deps, sum_a, list(range(counts["warehouse-a"] + 1)), truth_a,
             profile != "missing", replicas[0], 12)
    evidence("summary-b", cost_b, prereq_deps, sum_b, list(range(counts["warehouse-b"] + 1)), truth_b,
             profile != "missing", replicas[1], 12)
    # Batched multi-entity export encodes (sum_a, sum_b) in mixed radix at lower cost than fetching both.
    joint_expr = ["+", ["*", radix, sum_a], sum_b]
    joint_domain = list(range((counts["warehouse-a"] + 1) * radix))
    joint_cost = max(cost_a, cost_b) + 1
    evidence("batched-export", joint_cost, [] if profile == "cost-trap" else prereq_deps,
             joint_expr, joint_domain, radix * truth_a + truth_b,
             profile != "missing", replicas[0], 16)
    evidence("unrelated-log", 6, [], 0, [0], 0)
    coordinator.add_catalog(snap, [meta for meta, _, _ in entries])
    for meta, truth, latency in entries:
        coordinator.remote.record(snap, meta, truth, latency_ms=latency, bandwidth=40000)
    thresh_a = contract["initial"]["sellable"] - (counts["warehouse-a"] // 2)
    thresh_b = contract["initial"]["sellable"] - (counts["warehouse-b"] // 2)
    decisions = [
        [">=", "warehouse-a.sellable", thresh_a],
        [">=", "warehouse-b.sellable", thresh_b],
    ]
    sellable_a = contract["initial"]["sellable"] - (counts["warehouse-a"] - truth_a)
    sellable_b = contract["initial"]["sellable"] - (counts["warehouse-b"] - truth_b)
    expected = [sellable_a >= thresh_a, sellable_b >= thresh_b]
    return coordinator, snap, decisions, expected


def stress_workload(seed, size, profile, engine):
    """Diverse stress suite covering independent, coupled, partial, and adaptive-favored regimes."""
    rng = random.Random(seed)
    coordinator = Coordinator(Memory(), RemoteEvidence(Memory()), engine)
    contract = json.loads((ROOT / "contracts/warehouse/inventory.json").read_text())
    contract["initial"] = {"sellable": size + 4, "damaged": size + 2}
    coordinator.put_contract(contract)
    scenario = f"stress-{seed}"
    entries = []

    if profile == "ec2-favored":
        # Single entity with uniform-cost receipts and an asymmetric threshold where
        # adaptive policies can certify early after observing a small prefix.
        replica = f"{scenario}-r0"
        coordinator.put_replica(replica, scenario, 1)
        event_ids, cats = [], []
        for _ in range(size):
            ev = coordinator.append(replica, "warehouse-a", "remove", {"units": 1}, contract["contract_id"])
            event_ids.append(ev["event_id"])
            cats.append(rng.randrange(2))
        snap = coordinator.snapshot(scenario, contract["contract_id"], ["warehouse-a"], event_ids, True)["snapshot_id"]
        for idx, (eid, val) in enumerate(zip(event_ids, cats)):
            entries.append(({
                "evidence_id": f"r-{idx:02}", "label": f"r-{idx:02}", "source": replica,
                "cost": 2, "estimated_bytes": 180, "dependencies": [],
                "observation": f"{eid}.category", "domain": [0, 1],
                "available": True, "associated_events": [eid],
            }, val, 8))
        # High threshold: observing a single category=0 item (sellable decreases by 1) suffices to certify FALSE.
        threshold = contract["initial"]["sellable"]
        decisions = [[">=", "sellable", threshold]]
        expected = [contract["initial"]["sellable"] - sum(c == 0 for c in cats) >= threshold]
    else:
        entities = ("warehouse-a", "warehouse-b")
        replicas = [f"{scenario}-{e}" for e in entities]
        for r in replicas:
            coordinator.put_replica(r, scenario, 1)
        counts = {e: max(1, (size + i) // 2) for i, e in enumerate(entities)}
        event_ids, cats = [], {e: [] for e in entities}
        for e, r in zip(entities, replicas):
            for _ in range(counts[e]):
                ev = coordinator.append(r, e, "remove", {"units": 1}, contract["contract_id"])
                event_ids.append(ev["event_id"])
                cats[e].append(rng.randrange(2))
        vars_a = [f"{eid}.category" for eid in event_ids[:counts["warehouse-a"]]]
        vars_b = [f"{eid}.category" for eid in event_ids[counts["warehouse-a"]:]]
        snap = coordinator.snapshot(scenario, contract["contract_id"], list(entities), event_ids, True)["snapshot_id"]
        sum_a, sum_b = balanced_sum(vars_a), balanced_sum(vars_b)
        truth_a, truth_b = sum(cats["warehouse-a"]), sum(cats["warehouse-b"])
        prereq = ["idx"] if profile in ("coupled-batch", "partial-missing") else []
        if prereq:
            entries.append(({
                "evidence_id": "idx", "label": "idx", "source": replicas[0], "cost": 2,
                "estimated_bytes": 120, "dependencies": [], "observation": 0, "domain": [0],
                "available": True, "associated_events": [],
            }, 0, 5))
        entries.append(({
            "evidence_id": "summary-a", "label": "summary-a", "source": replicas[0],
            "cost": 4, "estimated_bytes": 200, "dependencies": prereq,
            "observation": sum_a, "domain": list(range(counts["warehouse-a"] + 1)),
            "available": True, "associated_events": event_ids[:counts["warehouse-a"]],
        }, truth_a, 10))
        b_available = profile != "partial-missing"
        entries.append(({
            "evidence_id": "summary-b", "label": "summary-b", "source": replicas[1],
            "cost": 4, "estimated_bytes": 200, "dependencies": prereq,
            "observation": sum_b, "domain": list(range(counts["warehouse-b"] + 1)),
            "available": b_available, "associated_events": event_ids[counts["warehouse-a"]:],
        }, truth_b, 10))
        if profile == "coupled-batch":
            radix = counts["warehouse-b"] + 1
            entries.append(({
                "evidence_id": "batch-ab", "label": "batch-ab", "source": replicas[0],
                "cost": 5, "estimated_bytes": 260, "dependencies": [],
                "observation": ["+", ["*", radix, sum_a], sum_b],
                "domain": list(range((counts["warehouse-a"] + 1) * radix)),
                "available": True, "associated_events": event_ids,
            }, radix * truth_a + truth_b, 14))
        elif profile == "independent-multi":
            for i, (v, val) in enumerate(zip(vars_a, cats["warehouse-a"])):
                entries.append(({
                    "evidence_id": f"a-{i}", "label": f"a-{i}", "source": replicas[0],
                    "cost": 1, "estimated_bytes": 160, "dependencies": [],
                    "observation": v, "domain": [0, 1], "available": True,
                    "associated_events": [event_ids[i]],
                }, val, 6))
        thresh_a = contract["initial"]["sellable"] - (counts["warehouse-a"] // 2)
        thresh_b = contract["initial"]["sellable"] - (counts["warehouse-b"] // 2)
        decisions = [[">=", "warehouse-a.sellable", thresh_a], [">=", "warehouse-b.sellable", thresh_b]]
        expected = [
            contract["initial"]["sellable"] - (counts["warehouse-a"] - truth_a) >= thresh_a,
            contract["initial"]["sellable"] - (counts["warehouse-b"] - truth_b) >= thresh_b,
        ]
    coordinator.add_catalog(snap, [meta for meta, _, _ in entries])
    for meta, truth, latency in entries:
        coordinator.remote.record(snap, meta, truth, latency_ms=latency, bandwidth=40000)
    return coordinator, snap, decisions, expected


def mixed_workload(seed, size, profile, engine):
    """Stratified synthetic fixtures with explicitly constructed cost and availability regimes."""
    rng = random.Random(seed)
    coordinator = Coordinator(Memory(), RemoteEvidence(Memory()), engine)
    contract = json.loads((ROOT / "contracts/warehouse/inventory.json").read_text())
    contract["initial"] = {"sellable": size + 4, "damaged": size + 2}
    coordinator.put_contract(contract)
    scenario = f"mixed-{seed}"
    entries = []
    if profile == "adaptive-early":
        replica = f"{scenario}-r0"
        coordinator.put_replica(replica, scenario, 1)
        event_ids, cats = [], []
        for _ in range(size):
            ev = coordinator.append(replica, "warehouse-a", "remove", {"units": 1}, contract["contract_id"])
            event_ids.append(ev["event_id"])
            cats.append(rng.randrange(2))
        snap = coordinator.snapshot(scenario, contract["contract_id"], ["warehouse-a"], event_ids, True)["snapshot_id"]
        for idx, (eid, val) in enumerate(zip(event_ids, cats)):
            entries.append(({
                "evidence_id": f"r-{idx:02}", "label": f"r-{idx:02}", "source": replica,
                "cost": rng.randint(1, 4), "estimated_bytes": 180, "dependencies": [],
                "observation": f"{eid}.category", "domain": [0, 1],
                "available": True, "associated_events": [eid],
            }, val, 8))
        offset = rng.randint(0, size)
        threshold = contract["initial"]["sellable"] - offset
        decisions = [[">=", "sellable", threshold]]
        expected = [contract["initial"]["sellable"] - sum(c == 0 for c in cats) >= threshold]
    else:
        entities = ("warehouse-a", "warehouse-b")
        replicas = [f"{scenario}-{e}" for e in entities]
        for r in replicas:
            coordinator.put_replica(r, scenario, 1)
        counts = {e: max(1, (size + i) // 2) for i, e in enumerate(entities)}
        event_ids, cats = [], {e: [] for e in entities}
        for e, r in zip(entities, replicas):
            for _ in range(counts[e]):
                ev = coordinator.append(r, e, "remove", {"units": 1}, contract["contract_id"])
                event_ids.append(ev["event_id"])
                cats[e].append(rng.randrange(2))
        vars_a = [f"{eid}.category" for eid in event_ids[:counts["warehouse-a"]]]
        vars_b = [f"{eid}.category" for eid in event_ids[counts["warehouse-a"]:]]
        snap = coordinator.snapshot(scenario, contract["contract_id"], list(entities), event_ids, True)["snapshot_id"]
        sum_a, sum_b = balanced_sum(vars_a), balanced_sum(vars_b)
        truth_a, truth_b = sum(cats["warehouse-a"]), sum(cats["warehouse-b"])
        radix = counts["warehouse-b"] + 1
        cost_a = rng.randint(3, 6)
        cost_b = rng.randint(3, 6)
        if profile == "competing-prereq":
            idx_a_cost = rng.randint(1, 5)
            idx_b_cost = rng.randint(1, 5)
            entries.append(({
                "evidence_id": "idx-a", "label": "idx-a", "source": replicas[0], "cost": idx_a_cost,
                "estimated_bytes": 120, "dependencies": [], "observation": 0, "domain": [0],
                "available": True, "associated_events": [],
            }, 0, 4))
            entries.append(({
                "evidence_id": "idx-b", "label": "idx-b", "source": replicas[1], "cost": idx_b_cost,
                "estimated_bytes": 120, "dependencies": [], "observation": 0, "domain": [0],
                "available": True, "associated_events": [],
            }, 0, 4))
            deps_a, deps_b = ["idx-a"], ["idx-a"]
            batch_deps = ["idx-b"]
            batch_cost = rng.randint(max(cost_a, cost_b), cost_a + cost_b + 1)
        else:
            deps_a, deps_b, batch_deps = [], [], []
            if profile == "joint-favored":
                batch_cost = max(cost_a, cost_b) + 1
            elif profile == "break-even":
                batch_cost = cost_a + cost_b
            elif profile == "independent-favored":
                batch_cost = cost_a + cost_b + rng.randint(2, 5)
            else:  # partial-budget
                batch_cost = cost_a + cost_b + 2
        b_available = profile != "partial-budget"
        entries.append(({
            "evidence_id": "summary-a", "label": "summary-a", "source": replicas[0],
            "cost": cost_a, "estimated_bytes": 200, "dependencies": deps_a,
            "observation": sum_a, "domain": list(range(counts["warehouse-a"] + 1)),
            "available": True, "associated_events": event_ids[:counts["warehouse-a"]],
        }, truth_a, 10))
        entries.append(({
            "evidence_id": "summary-b", "label": "summary-b", "source": replicas[1],
            "cost": cost_b, "estimated_bytes": 200, "dependencies": deps_b,
            "observation": sum_b, "domain": list(range(counts["warehouse-b"] + 1)),
            "available": b_available, "associated_events": event_ids[counts["warehouse-a"]:],
        }, truth_b, 10))
        entries.append(({
            "evidence_id": "batched-export", "label": "batched-export", "source": replicas[0],
            "cost": batch_cost, "estimated_bytes": 260, "dependencies": batch_deps,
            "observation": ["+", ["*", radix, sum_a], sum_b],
            "domain": list(range((counts["warehouse-a"] + 1) * radix)),
            "available": b_available, "associated_events": event_ids,
        }, radix * truth_a + truth_b, 15))
        for i, (v, val) in enumerate(zip(vars_a, cats["warehouse-a"])):
            entries.append(({
                "evidence_id": f"a-{i}", "label": f"a-{i}", "source": replicas[0],
                "cost": rng.randint(2, 4), "estimated_bytes": 160, "dependencies": deps_a,
                "observation": v, "domain": [0, 1], "available": True,
                "associated_events": [event_ids[i]],
            }, val, 6))
        entries.append(({
            "evidence_id": "noise-log", "label": "noise-log", "source": replicas[0],
            "cost": rng.randint(3, 7), "estimated_bytes": 190, "dependencies": [],
            "observation": 0, "domain": [0], "available": True, "associated_events": [],
        }, 0, 5))
        thresh_a = contract["initial"]["sellable"] - (counts["warehouse-a"] // 2)
        thresh_b = contract["initial"]["sellable"] - (counts["warehouse-b"] // 2)
        decisions = [[">=", "warehouse-a.sellable", thresh_a], [">=", "warehouse-b.sellable", thresh_b]]
        expected = [
            contract["initial"]["sellable"] - (counts["warehouse-a"] - truth_a) >= thresh_a,
            contract["initial"]["sellable"] - (counts["warehouse-b"] - truth_b) >= thresh_b,
        ]
    coordinator.add_catalog(snap, [meta for meta, _, _ in entries])
    for meta, truth, latency in entries:
        coordinator.remote.record(snap, meta, truth, latency_ms=latency, bandwidth=40000)
    return coordinator, snap, decisions, expected


def ces_adaptive_step(selection, planner_name, solver, budget=None):
    """Replan with a dependency-aware planner and return the next single ready item."""
    plan = selection.plan(planner_name, solver, budget)
    chosen = set(plan["selected"])
    if not chosen:
        return set(), plan
    ready = [key for key in chosen if not (selection.closures[key] - {key})]
    if not ready:
        return set(), plan
    masks, target, nonempty = selection.separation_masks(1024, 100000, solver.timeout)
    if not nonempty or not target:
        return set(), plan
    # Among causally ready items inside the joint plan, prefer highest pair-cut per cost;
    # zero-cost prerequisites (which unlock dependents) precede positive-cost items.
    ranked = []
    for key in ready:
        gain = (masks[key] & target).bit_count()
        cost = selection.items[key]["cost"]
        ranked.append((cost != 0, -Fraction(gain, cost or 1), cost, key))
    return {min(ranked)[-1]}, plan


def edge_count(outcomes):
    return (sum(outcomes.values()) ** 2 - sum(count ** 2 for count in outcomes.values())) // 2


def ec2_candidate(selection, budget=None):
    """Uniform-prior adaptive edge cutting with a bundled observation per prerequisite closure."""
    worlds = list(selection.model.worlds())
    outcomes = [tuple(evaluate(expr, world) for expr in selection.decisions) for world in worlds]
    edges = edge_count(Counter(outcomes))
    if edges == 0:
        return set()
    best = None
    for key in selection.candidates:
        bundle = selection.closures[key]
        cost = selection.cost(bundle)
        if budget is not None and cost > budget:
            continue
        expressions = [selection.expressions[item] for item in sorted(bundle)]
        groups = defaultdict(Counter)
        for world, outcome in zip(worlds, outcomes):
            signature = tuple(evaluate(expr, world) for expr in expressions)
            groups[signature][outcome] += 1
        expected = Fraction(sum(sum(group.values()) * edge_count(group) for group in groups.values()), len(worlds))
        gain = edges - expected
        if gain > 0:
            rank = (cost != 0, -gain / (cost or 1), cost, key)
            best = min(best, rank) if best else rank
    return selection.closures[best[-1]] if best else set()


def evaluate_method(coordinator, snapshot, expressions, method, seed, *, budget=None, weights=None):
    started = perf_counter_ns()
    _, _, model = coordinator.context(snapshot)
    catalog = coordinator.catalog(snapshot)
    available = [key for key, item in catalog.items() if coordinator.available(item)]
    selection = Selection(model, [model.expression(expr) for expr in expressions], catalog.values(), (), available,
                          weights=weights)
    plans, logs = [], []
    outputs = None
    selected = []
    adaptive_ms = 0

    def remaining_budget():
        return None if budget is None else budget - sum(log["modeled_cost"] for log in logs)

    if method == "default":
        example = next(model.worlds(), None)
        outputs = [evaluate(model.expression(expr), example) if example is not None else None for expr in expressions]
    elif method == "structural":
        # Validate the operation documents for schema conformance and abstain on eligibility.
        snap = coordinator.require("snapshots", snapshot)
        assert all(coordinator.event(event)["ingestion_status"] == "READY" for event in snap["event_ids"])
        outputs = [None for _ in expressions]
    elif method == "eager":
        eager = set()
        for key in selection.candidates if budget is None else selection.order:
            if key not in selection.closures:
                continue
            bundle = eager | selection.closures[key]
            if budget is None or selection.cost(bundle) <= budget:
                eager = bundle
        selected = sorted(eager)
    elif method == "independent":
        union = set()
        for expr in expressions:
            plan = coordinator.plan(snapshot, [expr], "exact", budget)
            expanded = union | set(plan["selected"])
            if budget is not None and selection.cost(expanded) > budget:
                plan = plan | {"status": "UNRESOLVABLE"}
            else:
                union = expanded
            plans.append(plan)
        selected = sorted(union)
        statuses = {plan["status"] for plan in plans}
        independent_status = ("VERIFIED" if statuses == {"VERIFIED"} else
                              "UNKNOWN" if "UNKNOWN" in statuses else
                              "PARTIAL" if "VERIFIED" in statuses else "UNRESOLVABLE")
    elif method in ("ces_adaptive", "ces_adaptive_exact"):
        planner_name = "greedy" if method == "ces_adaptive" else "exact_partial"
        while True:
            _, revision, current = coordinator.context(snapshot)
            start_step = perf_counter_ns()
            step = Selection(current, [current.expression(expr) for expr in expressions],
                             catalog.values(), revision["values"], available, weights=weights)
            bundle, last_plan = ces_adaptive_step(step, planner_name, coordinator.solver(), remaining_budget())
            plans.append(last_plan)
            adaptive_ms += (perf_counter_ns() - start_step) / 1e6
            if not bundle:
                break
            report = coordinator.acquire(snapshot, sorted(bundle))
            logs.append(report)
            if not report["accepted"]:
                break
    elif method == "ec2":
        while True:
            _, revision, current = coordinator.context(snapshot)
            start_step = perf_counter_ns()
            step = Selection(current, [current.expression(expr) for expr in expressions],
                             catalog.values(), revision["values"], available, weights=weights)
            bundle = ec2_candidate(step, remaining_budget())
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
                bundle = selection.closures[key] - revision["values"].keys()
                remaining = remaining_budget()
                if remaining is None or selection.cost(bundle) <= remaining:
                    logs.append(coordinator.acquire(snapshot, sorted(bundle)))
    elif method != "defer":
        plans.append(coordinator.plan(snapshot, expressions, method, budget, weights=weights))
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
        "optimization_ms": (adaptive_ms if method in ("ec2", "ces_adaptive", "ces_adaptive_exact")
                            else sum(plan.get("elapsed_ms", 0) for plan in plans)),
        "solver_calls": calls,
        "certification_ms": certification_ms, "replayed": replay_count, "replay_audit_ms": replay_ms,
        "replay_agrees": replay_agrees,
        "status": (independent_status if method == "independent" else
                   plans[-1]["status"] if plans else "BASELINE"),
        "vector_feasible": all(plan["verified"] for plan in plans) if method in ("exact", "exact_partial", "greedy", "symbolic") else None,
        "decisions": len(expressions), "covered": sum(value is not None for value in outputs),
        "answered": "".join("1" if value is not None else "0" for value in outputs),
        "covered_weight": sum(weight for weight, value in zip(selection.weights, outputs) if value is not None),
        "total_weight": sum(selection.weights),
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
        means = [statistics.mean(rng.choices(costs, k=len(costs))) for _ in range(2000)]
        summaries.append({
            "name": name, "mean_cost": statistics.mean(costs),
            "cost_ci95": [quantile(means, .025), quantile(means, .975)],
            "mean_bytes": statistics.mean(row["bytes"] for row in group),
            "coverage": sum(row["covered"] for row in group)/sum(row["decisions"] for row in group),
            "incorrect": sum(row["incorrect"] for row in group),
            "weighted_coverage": (sum(row.get("covered_weight", row["covered"]) for row in group)
                                  / sum(row.get("total_weight", row["decisions"]) for row in group)),
            "planning_p50_ms": statistics.median(row.get("optimization_ms", 0) for row in group),
            "planning_p95_ms": quantile([row.get("optimization_ms", 0) for row in group], .95),
            "unknown_count": sum(row["status"] == "UNKNOWN" for row in group),
            "p50_ms": statistics.median(latency), "p95_ms": quantile(latency, .95),
            "replay_disagreements": sum(not row["replay_agrees"] for row in group),
        })
    oracle = {row["seed"]: row["cost"] for row in grouped.get("exact", []) if row["vector_feasible"]}
    comparable = {}
    for name in ("eager", "blind", "independent", "random", "greedy", "ec2", "exact_partial", "ces_adaptive", "ces_adaptive_exact"):
        if name not in grouped:
            continue
        matched = [row for row in grouped[name] if row["seed"] in oracle]
        deltas = [row["cost"] - oracle[row["seed"]] for row in matched]
        if deltas:
            rng = random.Random(1013)
            boot = [statistics.mean(rng.choices(deltas, k=len(deltas))) for _ in range(2000)]
            ci = [quantile(boot, .025), quantile(boot, .975)]
        else:
            ci = None
        comparable[name] = {
            "runs": len(matched),
            "mean_cost_delta_to_exact": statistics.mean(deltas) if deltas else None,
            "delta_ci95": ci,
            "wins": sum(d < 0 for d in deltas),
            "ties": sum(d == 0 for d in deltas),
            "losses": sum(d > 0 for d in deltas),
        }
    # Matched-coverage comparisons ensure policies with different abstention rates
    # are compared fairly on the exact seeds where both achieved identical coverage.
    matched_coverage = {}
    for ref_name in ("greedy", "ec2"):
        if ref_name not in grouped:
            continue
        ref_by_seed = {row["seed"]: row for row in grouped[ref_name]}
        pairs = {}
        for name, group in grouped.items():
            if name in ("default", "structural", "defer", ref_name):
                continue
            shared = [row for row in group
                      if row["seed"] in ref_by_seed
                      and row.get("answered", row["covered"])
                      == ref_by_seed[row["seed"]].get("answered", ref_by_seed[row["seed"]]["covered"])]
            diffs = [row["cost"] - ref_by_seed[row["seed"]]["cost"] for row in shared]
            if diffs:
                rng = random.Random(2027)
                boot = [statistics.mean(rng.choices(diffs, k=len(diffs))) for _ in range(2000)]
                pairs[name] = {
                    "runs": len(shared),
                    "mean_cost_diff": statistics.mean(diffs),
                    "median_cost_diff": statistics.median(diffs),
                    "mean_coverage_diff": 0,
                    "diff_ci95": [quantile(boot, .025), quantile(boot, .975)],
                    "wins": sum(d < 0 for d in diffs),
                    "ties": sum(d == 0 for d in diffs),
                    "losses": sum(d > 0 for d in diffs),
                }
        matched_coverage[f"vs_{ref_name}"] = pairs
    per_profile = {}
    per_profile_paired = {}
    for profile in sorted({row["profile"] for row in rows}):
        subset = [row for row in rows if row["profile"] == profile]
        profile_groups = defaultdict(list)
        for row in subset:
            profile_groups[row["method"]].append(row)
        per_profile[profile] = {
            name: {
                "runs": len(group),
                "mean_cost": statistics.mean(row["cost"] for row in group),
                "coverage": sum(row["covered"] for row in group) / sum(row["decisions"] for row in group),
                "p50_ms": statistics.median(row["elapsed_ms"] for row in group),
                "p95_ms": quantile([row["elapsed_ms"] for row in group], .95),
                "unknown_count": sum(row["status"] == "UNKNOWN" for row in group),
            }
            for name, group in profile_groups.items()
        }
        profile_pairs = {}
        for ref_name in ("exact", "ec2"):
            if ref_name not in profile_groups:
                continue
            ref_rows = {row["seed"]: row for row in profile_groups[ref_name]}
            ref_map = {}
            for name in profile_groups:
                if name in ("default", "structural", "defer", ref_name):
                    continue
                cand_rows = [row for row in subset if row["method"] == name and row["seed"] in ref_rows]
                diffs = [row["cost"] - ref_rows[row["seed"]]["cost"] for row in cand_rows]
                cov_diffs = [
                    (row["covered"] / row["decisions"]) - (ref_rows[row["seed"]]["covered"] / ref_rows[row["seed"]]["decisions"])
                    for row in cand_rows
                ]
                if diffs:
                    rng = random.Random(3041)
                    boot = [statistics.mean(rng.choices(diffs, k=len(diffs))) for _ in range(2000)]
                    ref_map[name] = {
                        "runs": len(diffs),
                        "mean_cost_diff": statistics.mean(diffs),
                        "median_cost_diff": statistics.median(diffs),
                        "diff_ci95": [quantile(boot, .025), quantile(boot, .975)],
                        "mean_coverage_diff": statistics.mean(cov_diffs),
                        "wins": sum(d < 0 for d in diffs),
                        "ties": sum(d == 0 for d in diffs),
                        "losses": sum(d > 0 for d in diffs),
                    }
            profile_pairs[f"vs_{ref_name}"] = ref_map
        per_profile_paired[profile] = profile_pairs
    return {"comparison_on_feasible_vectors": comparable, "matched_coverage": matched_coverage,
            "per_profile": per_profile, "per_profile_paired": per_profile_paired,
            "runs": instances, "method_runs": len(rows), "engine": engine, "methods": summaries,
            "platform": platform.platform(), "python": platform.python_version(), "elapsed_ms": elapsed_ms}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", default="auto", choices=("auto", "finite", "z3"))
    parser.add_argument("--suite", default="warehouse", choices=("warehouse", "joint", "stress", "mixed", "mixed-balanced"))
    parser.add_argument("--seeds", default=24, type=int)
    parser.add_argument("--start-seed", default=100, type=int)
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    config = parser.parse_args()
    if config.seeds < 1 or config.start_seed < 0:
        parser.error("Use at least one nonnegative seed")
    engine = Solver(config.engine).name
    methods = [method for method in METHODS if method != "symbolic" or engine == "z3"]
    builders = {
        "warehouse": workload,
        "joint": joint_workload,
        "stress": stress_workload,
        "mixed": mixed_workload,
        "mixed-balanced": mixed_workload,
    }
    builder = builders[config.suite]
    started = perf_counter_ns()
    rows = []
    for index in range(config.seeds):
        seed = config.start_seed + index
        size = (2, 3, 4, 5, 6, 7)[index % 6]
        balanced = config.suite == "mixed-balanced"
        if balanced:
            size = 2 + (index + index // 6) % 6
        if config.suite == "stress":
            profile = ("independent-multi", "coupled-batch", "partial-missing", "ec2-favored")[(index // 2) % 4]
        elif config.suite in ("mixed", "mixed-balanced"):
            profile = ("joint-favored", "break-even", "independent-favored",
                       "competing-prereq", "partial-budget", "adaptive-early")[index % 6]
        else:
            profile = ("shared", "deep", "missing", "cost-trap")[(index // 2) % 4]
        for method in methods:
            coordinator, snapshot, expressions, ground_truth = builder(seed, size, profile, engine)
            settings = random.Random(10_000 + seed)
            weights = [settings.randint(1, 4) for _ in expressions] if balanced else None
            budget = settings.randint(2, 7) if balanced and profile == "partial-budget" else None
            result, outputs = evaluate_method(coordinator, snapshot, expressions, method, seed,
                                              budget=budget, weights=weights)
            if budget is not None and result["cost"] > budget:
                raise RuntimeError(f"{method} exceeded the shared budget for seed {seed}")
            result["incorrect"] = sum(model is not None and model != reality
                                      for model, reality in zip(outputs, ground_truth))
            rows.append({"seed": seed, "suite": config.suite, "size": size, "profile": profile,
                         "budget": budget, "weights": "|".join(map(str, weights or [])), **result})
    raw, processed = [config.output / kind for kind in ("raw", "processed")]
    for directory in (raw, processed):
        directory.mkdir(parents=True, exist_ok=True)
    with (raw / "measurements.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    summary = {"suite": config.suite} | summarize(rows, config.seeds, engine, (perf_counter_ns() - started) / 1e6)
    (processed / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
