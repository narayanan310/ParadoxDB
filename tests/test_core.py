import json
import os
import random
import tempfile
import unittest
from itertools import product
from pathlib import Path
from uuid import uuid4

from backend.contracts import compile_model, validate_contract
from backend.demo import run
from backend.logic import Invalid, Model, Solver, evaluate, get_z3, kind
from backend.optimization import Selection
from backend.service import Coordinator, RemoteEvidence
from backend.storage import Memory, SQLite

ROOT = Path(__file__).resolve().parent.parent


def contract():
    return json.loads((ROOT / "contracts/warehouse/inventory.json").read_text())


def service(engine="finite"):
    return Coordinator(Memory(), RemoteEvidence(Memory()), engine)


def selection_from_fixture(c, fixture):
    snap = fixture["snapshot"]["snapshot_id"]
    _, _, model = c.context(snap)
    return Selection(model, [model.expression([">=", "sellable", 7])], fixture["catalog"])


class WarehouseTest(unittest.TestCase):
    def test_verified_vertical_slice(self):
        result = run(service())
        worlds = result["decisions"][1]["counterexamples"]
        self.assertEqual({world["state"]["warehouse-a.sellable"] for world in worlds.values()}, {6, 8})
        self.assertEqual(result["replay"]["examined"], 3)
        self.assertGreater(result["acquisition"]["actual_bytes"], 0)

    def test_no_evidence_preserves_ambiguity(self):
        c = service()
        fixture = c.seed(availability=False)
        snap = fixture["snapshot"]["snapshot_id"]
        first = c.certify(snap, "order", [">=", "sellable", 7])
        plan = c.plan(snap, [[">=", "sellable", 7]], "exact")
        self.assertEqual(plan["status"], "UNRESOLVABLE")
        self.assertEqual(c.certify(snap, "order", [">=", "sellable", 7]), first)
        acquire = c.acquire(snap, ["scanner-index", "removal-receipt"])
        self.assertEqual(acquire["accepted"], [])
        self.assertEqual(acquire["actual_bytes"], 0)

    def test_partial_stale_corrupt_and_unavailable_transfers(self):
        for fault in ("partial", "stale", "corrupt", "unavailable"):
            with self.subTest(fault=fault):
                c = service()
                snap = c.seed(fault=fault)["snapshot"]["snapshot_id"]
                plan = c.plan(snap, [[">=", "sellable", 7]], "exact")
                report = c.acquire(snap, plan["selected"])
                self.assertEqual(report["accepted"], ["scanner-index"])
                self.assertEqual(report["status"], "PARTIAL")
                result = c.certify(snap, "order", [">=", "sellable", 7])
                self.assertEqual(result["status"], "AMBIGUOUS")

    def test_conflicting_evidence_is_quarantined(self):
        c = service()
        snap = c.seed(fault="conflict", category=0)["snapshot"]["snapshot_id"]
        c.acquire(snap, ["inventory-export"])
        report = c.acquire(snap, ["scanner-index", "removal-receipt"])
        self.assertEqual(report["status"], "INCONSISTENT")
        self.assertEqual(c.certify(snap, "order", [">=", "sellable", 7])["status"], "CERTIFIED_FALSE")
        self.assertEqual(len(c.store.list("evidence_quarantine")), 1)

    def test_revision_guard_and_retry(self):
        c = service()
        snap = c.seed()["snapshot"]["snapshot_id"]
        plan = c.plan(snap, [[">=", "sellable", 7]], "exact")
        c.acquire(snap, ["scanner-index"])
        with self.assertRaises(Invalid):
            c.acquire(snap, plan["selected"], plan["evidence_revision"])
        retry = c.plan(snap, [[">=", "sellable", 7]], "exact")
        self.assertEqual(retry["cost"], 2)
        report = c.acquire(snap, retry["selected"])
        self.assertEqual(report["accepted"], ["removal-receipt"])
        self.assertEqual(c.acquire(snap, ["scanner-index", "removal-receipt"])["actual_bytes"], 0)

    def test_original_replay_and_contract_correction(self):
        c = service()
        original = c.seed()["snapshot"]
        expr = [">=", "sellable", 7]
        previous = c.certify(original["snapshot_id"], "order", expr)
        revised = contract()
        revised["contract_id"] = "warehouse/inventory@2"
        revised["version"] = 2
        revised["initial"]["sellable"] = 13
        c.put_contract(revised)
        corrected = c.snapshot(original["scenario"], revised["contract_id"], original["entity_scope"],
                               original["event_ids"], True)
        report = c.replay(original["snapshot_id"], previous["evidence_revision"],
                          mode="counterfactual", target_snapshot_id=corrected["snapshot_id"])
        self.assertEqual(report["reevaluated"][0]["current"], "CERTIFIED_TRUE")
        reconstructed = c.replay(original["snapshot_id"], previous["evidence_revision"], mode="original")
        self.assertEqual(reconstructed["reevaluated"][0]["result"], previous)

    def test_selective_replay_matches_full(self):
        c = service()
        snap = c.seed(expanded=True)["snapshot"]["snapshot_id"]
        expressions = [[">=", "warehouse-a.sellable", 7], [">=", "warehouse-b.sellable", 9]]
        first = [c.certify(snap, f"order-{i}", expr) for i, expr in enumerate(expressions)]
        plan = c.plan(snap, expressions, "exact")
        log = c.acquire(snap, plan["selected"])
        selective = c.replay(snap, log["previous_revision"])
        full = c.replay(snap, log["previous_revision"], full=True)
        self.assertEqual(len(selective["reevaluated"]), 1)
        self.assertEqual(len(full["reevaluated"]), 2)
        self.assertEqual(selective["reevaluated"][0], full["reevaluated"][0])
        self.assertEqual(first[1]["status"], full["reevaluated"][1]["current"])

    def test_submitted_snapshot_is_immutable_when_events_arrive(self):
        c = service()
        demo = c.seed()
        snapshot = demo["snapshot"]["snapshot_id"]
        expr = [">=", "sellable", 9]
        first = c.certify(snapshot, "order", expr)
        event = c.append(demo["replicas"]["modern"], demo["entity"], "add", {"sellable": 3, "damaged": 0},
                         demo["contract_id"], demo["snapshot"]["frontier"])
        event_ids = demo["snapshot"]["event_ids"] + [event["event_id"]]
        new = c.snapshot(demo["scenario"], demo["contract_id"], [demo["entity"]], event_ids, True)
        self.assertEqual(c.certify(snapshot, "order", expr), first)
        report = c.replay(snapshot, first["evidence_revision"], mode="new_snapshot",
                          target_snapshot_id=new["snapshot_id"])
        self.assertEqual(report["reevaluated"][0]["current"], "CERTIFIED_TRUE")


class CausalityTest(unittest.TestCase):
    def setUp(self):
        self.c = service()
        self.c.put_contract(contract())
        self.c.put_replica("legacy", "test", 1)

    @staticmethod
    def event(key, sequence, parents):
        return {"event_id": key, "entity_id": "warehouse-a", "replica_id": "legacy",
                "local_sequence": sequence, "schema_version": 1, "operation": "remove",
                "payload": {"units": 1}, "parent_event_ids": parents, "scenario": "test",
                "contract_id": "warehouse/inventory@1"}

    def test_pending_duplicate_and_conflicting_delivery(self):
        second = self.event("b", 2, ["a"])
        self.assertEqual(self.c.ingest(second)["ingestion_status"], "PENDING")
        with self.assertRaises(Invalid):
            self.c.snapshot("test", second["contract_id"], ["warehouse-a"], ["b"], True)
        partial = self.c.snapshot("test", second["contract_id"], ["warehouse-a"], ["b"], False)
        self.assertEqual(self.c.certify(partial["snapshot_id"], "order", [">=", "sellable", 7])["status"], "UNKNOWN")
        first = self.event("a", 1, [])
        self.c.ingest(first)
        self.assertEqual(self.c.ingest(second)["ingestion_status"], "READY")
        with self.assertRaises(Invalid):
            self.c.ingest(second | {"payload": {"units": 2}})
        with self.assertRaises(Invalid):
            self.c.ingest(second | {"event_id": "c"})
        self.assertEqual(len(self.c.store.list("events")), 2)

    def test_cross_replica_causal_cycle_is_rejected(self):
        self.c.put_replica("other", "test", 1)
        self.c.ingest(self.event("a", 1, ["b"]))
        with self.assertRaises(Invalid):
            self.c.ingest(self.event("b", 1, ["a"]) | {"replica_id": "other"})
        self.assertIsNone(self.c.store.get("events", "b"))

    def test_offline_reverse_delivery(self):
        self.c.set_online("legacy", False)
        events = [self.c.append("legacy", "warehouse-a", "remove", {"units": 1}, "warehouse/inventory@1")
                  for _ in range(3)]
        self.assertEqual(events[-1]["ingestion_status"], "OFFLINE")
        self.c.set_online("legacy", True, reverse=True)
        self.assertTrue(all(self.c.event(item["event_id"])["ingestion_status"] == "READY" for item in events))

    def test_durable_sqlite_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            db, remote = Path(directory)/"public.db", Path(directory)/"remote.db"
            first = Coordinator(SQLite(db), RemoteEvidence(SQLite(remote)))
            scenario = first.seed()
            snap = scenario["snapshot"]["snapshot_id"]
            second = Coordinator(SQLite(db), RemoteEvidence(SQLite(remote)))
            self.assertEqual(first.event(scenario["events"][0]["event_id"]),
                             second.event(scenario["events"][0]["event_id"]))
            plan = second.plan(snap, [[">=", "sellable", 7]], "exact")
            second.acquire(snap, plan["selected"], plan["evidence_revision"])
            third = Coordinator(SQLite(db), RemoteEvidence(SQLite(remote)))
            self.assertEqual(third.certify(snap, "persisted", [">=", "sellable", 7])["status"], "CERTIFIED_TRUE")

    def test_retry_after_storage_failure(self):
        store = self.c.store

        class FailingStore(Memory):
            def insert(self, collection, key, record):
                if collection == "acquired_evidence" and key.endswith("/removal-receipt"):
                    raise OSError("simulated coordinator storage interruption")
                super().insert(collection, key, record)

        failing = FailingStore()
        failing.records = store.records
        self.c.store = failing
        snapshot = self.c.seed()["snapshot"]["snapshot_id"]
        plan = self.c.plan(snapshot, [[">=", "sellable", 7]], "exact")
        with self.assertRaises(OSError):
            self.c.acquire(snapshot, plan["selected"], plan["evidence_revision"])
        self.c.store = store
        self.assertEqual(set(self.c.revision(snapshot)["values"]), {"scanner-index"})
        retry = self.c.plan(snapshot, [[">=", "sellable", 7]], "exact")
        self.assertEqual(retry["selected"], ["removal-receipt"])
        self.assertEqual(self.c.acquire(snapshot, retry["selected"])["status"], "COMPLETE")


def oracle_check(units, threshold, engine):
    events = [{"event_id": f"e{i}", "schema_version": 1, "operation": "remove",
               "entity_id": "w", "payload": {"units": value}} for i, value in enumerate(units)]
    model = compile_model(contract(), events, ["w"])
    values = set()
    for categories in product((0, 1), repeat=len(units)):
        sellable = 8 - sum(value for value, category in zip(units, categories) if category == 0)
        damaged = 2 - sum(value for value, category in zip(units, categories) if category == 1)
        if min(sellable, damaged) >= 0:
            values.add(sellable >= threshold)
    return Solver(engine).certify(model, model.expression([">=", "sellable", threshold]))["status"] == {
        frozenset(): "INCONSISTENT", frozenset({False}): "CERTIFIED_FALSE", frozenset({True}): "CERTIFIED_TRUE",
        frozenset({True, False}): "AMBIGUOUS",
    }[frozenset(values)]


class LogicTest(unittest.TestCase):
    def test_seeded_oracle(self):
        rng = random.Random(495)
        engine = "z3" if get_z3() else "finite"
        for _ in range(100):
            units = [rng.randint(1, 4) for _ in range(rng.randrange(7))]
            self.assertTrue(oracle_check(units, rng.randint(0, 12), engine))

    def test_empty_world_and_solver_bound(self):
        model = Model({"x": [0, 1]}, [False], {}, {})
        self.assertEqual(Solver("finite").certify(model, True)["status"], "INCONSISTENT")
        self.assertEqual(Solver("finite", 0).certify(model, True)["status"], "UNKNOWN")
        if get_z3():
            self.assertEqual(Solver("z3", 0).certify(model, True)["status"], "UNKNOWN")

    def test_rounding_and_unsupported_expressions(self):
        self.assertEqual(evaluate(["ceil_div", -3, 2], {}), -1)
        self.assertEqual(evaluate(["floor_div", -3, 2], {}), -2)
        with self.assertRaises(Invalid):
            kind(["*", "a", "a"], {"a": int})
        with self.assertRaises(Invalid):
            kind(["floor_div", 4, 0], {})
        malformed = contract()
        malformed["invariants"] = [["exec", 1]]
        with self.assertRaises(Invalid):
            validate_contract(malformed)

    def test_expression_depth_and_contract_name_safety(self):
        nested = 0
        for _ in range(70):
            nested = ["+", nested, 1]
        with self.assertRaises(Invalid):
            kind(nested, {}, max_depth=64)
        model = Model({}, [], {"sellable": 1}, {"sellable": 1})
        with self.assertRaises(Invalid):
            model.expression(nested, int)
        for bad_field in ("", "a.b", "$sum"):
            bad = contract()
            bad["initial"] = {bad_field: 1}
            bad["derived"] = {}
            bad["invariants"] = []
            bad["rules"] = [{
                "schema_version": 1, "operation": "noop",
                "payload": {}, "variables": {}, "deltas": {},
            }]
            with self.assertRaises(Invalid):
                validate_contract(bad)
        bad_mapping = contract()
        bad_mapping["rules"][0]["mapping"] = 123
        with self.assertRaises(Invalid):
            validate_contract(bad_mapping)
        colliding_event = [{"event_id": "warehouse-a", "schema_version": 1, "operation": "remove",
                            "entity_id": "warehouse-a", "payload": {"units": 1}}]
        collision_contract = contract()
        collision_contract["rules"][0]["variables"] = {"sellable": [0, 1]}
        collision_contract["rules"][0]["deltas"] = {"sellable": ["-", 0, "sellable"]}
        with self.assertRaises(Invalid):
            compile_model(collision_contract, colliding_event, ["warehouse-a"])
        with self.assertRaises(Invalid):
            compile_model(contract(), [
                {"event_id": "e1", "schema_version": 1, "operation": "remove",
                 "entity_id": "outside", "payload": {"units": 1}}
            ], ["warehouse-a"])
        dup = {"event_id": "e1", "schema_version": 1, "operation": "remove",
               "entity_id": "warehouse-a", "payload": {"units": 1}}
        with self.assertRaises(Invalid):
            compile_model(contract(), [dup, dup], ["warehouse-a"])

    def test_expanded_depth_and_iterative_evaluation(self):
        # A valid depth-55 user expression referencing 'sellable' compiled from 1024 events
        # (balanced_sum depth 10 -> expanded depth 65 > 64) must succeed, while raw depth > 64 fails.
        events = [{"event_id": f"e{i}", "schema_version": 2, "operation": "add",
                   "entity_id": "warehouse-a", "payload": {"sellable": 1, "damaged": 0}}
                  for i in range(1024)]
        model = compile_model(contract(), events, ["warehouse-a"])
        deep_valid = "sellable"
        for _ in range(54):
            deep_valid = ["+", deep_valid, 0]
        expr = [">=", deep_valid, 10]
        self.assertEqual(Solver("finite").certify(model, model.expression(expr))["status"], "CERTIFIED_TRUE")
        too_deep = 0
        for _ in range(66):
            too_deep = ["+", too_deep, 1]
        with self.assertRaises(Invalid):
            model.expression(too_deep, int)


class OptimizerTest(unittest.TestCase):
    def test_exhaustive_independent_partition_oracle(self):
        rng = random.Random(17)
        for _ in range(40):
            model = Model({"x": [0, 1], "y": [0, 1], "z": [0, 1]}, [], {}, {"x":"x", "y":"y", "z":"z"})
            candidates = []
            for i, variable in enumerate(("x", "y", "z", "x", "y", "z", "x")):
                candidates.append({"evidence_id": str(i), "cost": rng.randrange(7), "observation": variable,
                                   "dependencies": [str(rng.randrange(i))] if i and rng.random() < .6 else []})
            available = [item["evidence_id"] for item in candidates if rng.random() < .87]
            selector = Selection(model, [["==", "x", "y"], ["==", "z", 1]], candidates, available=available)
            expected = None
            for bits in product((False, True), repeat=len(candidates)):
                chosen = [item for pick, item in zip(bits, candidates) if pick]
                keys = [item["evidence_id"] for item in chosen]
                if any(item["evidence_id"] not in available or set(item["dependencies"]) - set(keys) for item in chosen):
                    continue
                groups = {}
                for x, y, z in product((0, 1), repeat=3):
                    world = {"x": x, "y": y, "z": z}
                    outcome = (x == y, bool(z))
                    groups.setdefault(tuple(world[item["observation"]] for item in chosen), set()).add(outcome)
                if all(len(group) == 1 for group in groups.values()):
                    rank = (sum(item["cost"] for item in chosen), len(chosen), keys)
                    expected = min(expected, rank) if expected is not None else rank
            result = selector.plan("exact", Solver("finite"))
            self.assertEqual(result["verified"], expected is not None)
            if expected:
                self.assertEqual((result["cost"], len(result["selected"]), sorted(result["selected"])), expected)

    def test_shared_prerequisite_zero_cost_and_budget(self):
        model = Model({"x": [0, 1], "y": [0, 1]}, [], {}, {"x":"x", "y":"y"})
        items = [
            {"evidence_id": "index", "dependencies": [], "cost": 4, "observation": 0},
            {"evidence_id": "x", "dependencies": ["index"], "cost": 0, "observation": "x"},
            {"evidence_id": "y", "dependencies": ["index"], "cost": 1, "observation": "y"},
        ]
        selector = Selection(model, [["==", "x", 1], ["==", "y", 1]], items)
        for method in ("exact", "greedy"):
            plan = selector.plan(method, Solver("finite"), budget=5)
            self.assertEqual(plan["selected"], ["index", "x", "y"])
            self.assertEqual(plan["cost"], 5)
        self.assertEqual(selector.plan("exact", Solver("finite"), budget=4)["status"], "UNRESOLVABLE")

    def test_exact_prunes_useless_leaves_and_rejects_bad_inputs(self):
        model = Model({"x": [0, 1], "y": [0, 1]}, [], {}, {"x": "x", "y": "y"})
        items = [{"evidence_id": f"noise-{i}", "dependencies": [], "cost": 1, "observation": 0}
                 for i in range(20)]
        items.append({"evidence_id": "obs-x", "dependencies": [], "cost": 2, "observation": "x"})
        selector = Selection(model, [["==", "x", 1]], items)
        plan = selector.plan("exact", Solver("finite"), max_items=18)
        self.assertEqual((plan["status"], plan["selected"], plan["cost"]), ("VERIFIED", ["obs-x"], 2))
        with self.assertRaises(Invalid):
            Selection(model, [["==", "x", 1]], [items[0], items[0]])
        with self.assertRaises(Invalid):
            selector.plan("exact", Solver("finite"), budget=-1)
        unresolvable = Selection(model, [["==", "x", 1]], items[:20])
        self.assertEqual(unresolvable.plan("exact", Solver("finite"))["status"], "UNRESOLVABLE")

    def test_greedy_reverse_deletes_subsumed_items(self):
        # Step 1 picks cheap 'left' (cost 2, covers 1 pair); step 2 picks 'both' (cost 5, covers all pairs),
        # leaving 'left' strictly redundant once 'both' is selected.
        model = Model({"x": [0, 1, 2]}, [], {}, {"x": "x"})
        items = [
            {"evidence_id": "left", "dependencies": [], "cost": 2,
             "observation": ["if", ["==", "x", 0], 0, 1]},
            {"evidence_id": "both", "dependencies": [], "cost": 5, "observation": "x"},
        ]
        selector = Selection(model, [["==", "x", 0], ["==", "x", 1]], items)
        plan = selector.plan("greedy", Solver("finite"))
        self.assertEqual((plan["status"], plan["selected"], plan["cost"]), ("VERIFIED", ["both"], 5))

    def test_exact_branch_and_bound_matches_reverse_dependencies(self):
        # Dependent 'a' precedes prerequisite 'z' lexicographically.
        model = Model({"x": [0, 1], "y": [0, 1]}, [], {}, {"x": "x", "y": "y"})
        items = [
            {"evidence_id": "a", "dependencies": ["z"], "cost": 1, "observation": "x"},
            {"evidence_id": "b", "dependencies": [], "cost": 3, "observation": "x"},
            {"evidence_id": "z", "dependencies": [], "cost": 1, "observation": 0},
            {"evidence_id": "c", "dependencies": ["z"], "cost": 0, "observation": "y"},
        ]
        selector = Selection(model, [["==", "x", 1], ["==", "y", 1]], items)
        plan = selector.plan("exact", Solver("finite"))
        self.assertEqual((plan["status"], plan["selected"], plan["cost"]), ("VERIFIED", ["z", "a", "c"], 2))

    def test_storage_and_service_hardening(self):
        for store_factory in (Memory, lambda: SQLite(Path(self._tmpdir.name) / "test.db")):
            with tempfile.TemporaryDirectory() as tmp:
                self._tmpdir = type("D", (), {"name": tmp})()
                store = store_factory()
                store.insert("t", "k", {"flag": 1})
                with self.assertRaises(Invalid):
                    store.insert("t", "k", {"flag": True})
                self.assertEqual(store.list("t", flag=True), [])
                self.assertEqual(len(store.list("t", flag=1)), 1)
        c = service()
        c.put_contract(contract())
        c.put_replica("r1", "s1", 1, online=True)
        with self.assertRaises(Invalid):
            c.append("r1", "warehouse-a", "remove", {"units": 1}, "warehouse/inventory@1", ["r1:1"])
        self.assertEqual(c.store.list("edge_log", replica_id="r1"), [])
        with self.assertRaises(Invalid):
            c.snapshot("s1", "warehouse/inventory@1", ["warehouse-a"], ["missing-id"], False)
        c2 = service()
        demo = c2.seed()
        snap = demo["snapshot"]["snapshot_id"]
        with self.assertRaises(Invalid):
            c2.add_catalog(snap, [demo["catalog"][0], demo["catalog"][0]])
        bad_item = demo["catalog"][0] | {"evidence_id": "bad-avail", "available": 1}
        with self.assertRaises(Invalid):
            c2.add_catalog(snap, [bad_item])
        c2.remote._store.save("remote_payloads", f"{snap}/scanner-index",
                              {"payload": "not-a-dict", "fault": None, "latency_ms": 1, "bandwidth": 1000})
        malformed = c2.acquire(snap, ["scanner-index"])
        self.assertEqual(malformed["failures"][0]["reason"], "malformed evidence payload")
        self.assertEqual(len(c2.store.list("evidence_quarantine")), 1)
        c3 = service()
        snap3 = c3.seed(availability=True, fault="unavailable")["snapshot"]["snapshot_id"]
        report = c3.acquire(snap3, ["scanner-index", "removal-receipt"])
        self.assertEqual(report["modeled_cost"], 1)
        rev0 = report["previous_revision"]
        c3.store.save("evidence_revisions", rev0,
                      {"revision_id": rev0, "snapshot_id": snap3, "values": {"scanner-index": 0}})
        with self.assertRaises(Invalid):
            c3.replay(snap3, rev0)

    def test_optimizer_status_contract_and_profile_stats(self):
        from benchmarks.run import summarize

        model = Model({"x": [0, 1]}, [], {}, {"x": "x"})
        no_ev = [{"evidence_id": "c", "dependencies": [], "cost": 1, "observation": 0}]
        sel = Selection(model, [["==", "x", 1]], no_ev)
        for alg, exp_opt, exp_res, exp_term in (
            ("exact", True, False, "infeasible"),
            ("exact_partial", True, False, "infeasible"),
            ("greedy", False, None, "heuristic_unresolvable"),
        ):
            res = sel.plan(alg, Solver("finite"))
            self.assertEqual(res["optimal"], exp_opt)
            self.assertEqual(res["full_vector_resolvable"], exp_res)
            self.assertEqual(res["termination_reason"], exp_term)
            self.assertFalse(res["sufficient"])
        timeout_res = sel.plan("exact", Solver("finite", timeout_ms=0))
        self.assertEqual((timeout_res["status"], timeout_res["optimal"], timeout_res["termination_reason"]),
                         ("UNKNOWN", False, "limit"))
        # Regression check: profile-specific and pooled stats cannot be conflated.
        rows = [
            {"seed": 1, "profile": "ec2-favored", "method": "ec2", "cost": 2, "bytes": 10, "covered": 1, "decisions": 1, "incorrect": 0, "elapsed_ms": 1.0, "replay_agrees": True, "status": "BASELINE", "vector_feasible": None},
            {"seed": 1, "profile": "ec2-favored", "method": "ces_adaptive", "cost": 2, "bytes": 10, "covered": 1, "decisions": 1, "incorrect": 0, "elapsed_ms": 1.0, "replay_agrees": True, "status": "VERIFIED", "vector_feasible": None},
            {"seed": 1, "profile": "ec2-favored", "method": "exact", "cost": 4, "bytes": 20, "covered": 1, "decisions": 1, "incorrect": 0, "elapsed_ms": 1.0, "replay_agrees": True, "status": "VERIFIED", "vector_feasible": True},
            {"seed": 2, "profile": "other", "method": "ec2", "cost": 6, "bytes": 10, "covered": 1, "decisions": 1, "incorrect": 0, "elapsed_ms": 1.0, "replay_agrees": True, "status": "BASELINE", "vector_feasible": None},
            {"seed": 2, "profile": "other", "method": "ces_adaptive", "cost": 5, "bytes": 10, "covered": 1, "decisions": 1, "incorrect": 0, "elapsed_ms": 1.0, "replay_agrees": True, "status": "VERIFIED", "vector_feasible": None},
            {"seed": 2, "profile": "other", "method": "exact", "cost": 5, "bytes": 20, "covered": 1, "decisions": 1, "incorrect": 0, "elapsed_ms": 1.0, "replay_agrees": True, "status": "VERIFIED", "vector_feasible": True},
        ]
        summary = summarize(rows, 2, "finite", 1.0)
        self.assertEqual(summary["per_profile_paired"]["ec2-favored"]["vs_ec2"]["ces_adaptive"]["mean_cost_diff"], 0)
        self.assertEqual(summary["per_profile_paired"]["other"]["vs_ec2"]["ces_adaptive"]["mean_cost_diff"], -1)

    def test_durability_candidate_refresh_and_unknown_dedup(self):
        # 1. Fail-injection on set_online keeps replica offline and recovers idempotently.
        c = service()
        c.put_contract(contract())
        c.put_replica("r1", "s1", 1, online=False)
        ev1 = c.append("r1", "warehouse-a", "remove", {"units": 1}, "warehouse/inventory@1")
        ev2 = c.append("r1", "warehouse-a", "remove", {"units": 1}, "warehouse/inventory@1")
        real_store = c.store

        class FailSecond(Memory):
            def insert(self, collection, key, record):
                if collection == "events" and key == ev2["event_id"]:
                    raise OSError("disk hiccup")
                super().insert(collection, key, record)

        wrapper = FailSecond()
        wrapper.records = real_store.records
        c.store = wrapper
        with self.assertRaises(OSError):
            c.set_online("r1", True)
        c.store = real_store
        self.assertFalse(c.store.get("replicas", "r1")["online"])
        self.assertIsNotNone(c.store.get("events", ev1["event_id"]))
        resumed = c.set_online("r1", True)
        self.assertTrue(resumed["online"])
        self.assertEqual(c.event(ev2["event_id"])["ingestion_status"], "READY")

        # 2. Cached AMBIGUOUS decision refreshes candidate_evidence when catalog grows.
        c2 = service()
        c2.put_contract(contract())
        c2.put_replica("leg", "dyn", 1)
        ev = c2.append("leg", "warehouse-a", "remove", {"units": 2}, "warehouse/inventory@1")
        snap = c2.snapshot("dyn", "warehouse/inventory@1", ["warehouse-a"], [ev["event_id"]], True)["snapshot_id"]
        first = c2.certify(snap, "d", [">=", "sellable", 7])
        self.assertEqual(first["candidate_evidence"], [])
        c2.add_catalog(snap, [{
            "evidence_id": "late-obs", "source": "leg", "label": "late", "cost": 1, "estimated_bytes": 100,
            "dependencies": [], "observation": f"{ev['event_id']}.category", "domain": [0, 1],
            "available": True, "associated_events": [ev["event_id"]],
        }])
        second = c2.certify(snap, "d", [">=", "sellable", 7])
        self.assertEqual(second["candidate_evidence"], ["late-obs"])

        # 3. Repeated UNKNOWN results deduplicate by (context, reason).
        c3 = service()
        snap3 = c3.seed()["snapshot"]["snapshot_id"]
        r1 = c3.certify(snap3, "t", [">=", "sellable", 7], timeout_ms=0)
        r2 = c3.certify(snap3, "t", [">=", "sellable", 7], timeout_ms=0)
        self.assertEqual(r1["result_id"], r2["result_id"])
        self.assertEqual(len(c3.store.list("decisions", decision_id="t")), 1)

    def test_schema_contract_scoping_and_ambiguity(self):
        c = service()
        c.seed()
        other = contract() | {"contract_id": "warehouse/inventory@other", "version": 2}
        c.put_contract(other)
        dup_schema = {
            "schema_id": "warehouse/v1-dup", "domain": "warehouse", "version": 1,
            "semantic_contract_id": "warehouse/inventory@1",
            "definition": {"type": "object"},
            "operations": {"remove": {"type": "object", "required": ["units"]}},
        }
        with self.assertRaisesRegex(Invalid, "already registered"):
            c.put_schema(dup_schema)
        c.put_replica("v1-ambig", "ambig-s", 1)
        event = c.append("v1-ambig", "warehouse-a", "remove", {"units": 1}, "warehouse/inventory@1")
        self.assertEqual(event["ingestion_status"], "READY")
        # Different contract_id is unaffected by warehouse/inventory@1 schemas.
        c.put_replica("v1-other", "ambig-s", 1)
        ev = c.append("v1-other", "warehouse-a", "remove", {"units": 1}, "warehouse/inventory@other")
        self.assertEqual(ev["ingestion_status"], "READY")

    def test_exact_partial_matches_exhaustive_oracle(self):
        rng = random.Random(314)
        for _ in range(30):
            model = Model({"x": [0, 1], "y": [0, 1], "z": [0, 1]}, [], {},
                          {"x": "x", "y": "y", "z": "z"})
            items = []
            for i, obs in enumerate(("x", "y", "z", ["+", "x", "y"], "x", "z")):
                deps = [str(rng.randrange(i))] if i and rng.random() < 0.5 else []
                items.append({
                    "evidence_id": str(i), "cost": rng.randrange(5),
                    "observation": obs, "dependencies": deps,
                })
            available = [item["evidence_id"] for item in items if rng.random() < 0.8]
            decisions = [["==", "x", 1], ["==", "y", 1], ["==", "z", 1]]
            weights = [rng.randint(1, 4) for _ in decisions]
            budget = rng.choice([None, 0, 2, 4, 6])
            selector = Selection(model, decisions, items, available=available, weights=weights)
            worlds = [{"x": x, "y": y, "z": z} for x, y, z in product((0, 1), repeat=3)]
            best_rank, best_cert = None, None
            for bits in product((False, True), repeat=len(items)):
                chosen = [item for pick, item in zip(bits, items) if pick]
                keys = tuple(sorted(item["evidence_id"] for item in chosen))
                cost = sum(item["cost"] for item in chosen)
                if budget is not None and cost > budget:
                    continue
                if any(item["evidence_id"] not in available or set(item["dependencies"]) - set(keys) for item in chosen):
                    continue
                cert = []
                for d_idx, expr in enumerate(decisions):
                    groups = {}
                    for w in worlds:
                        sig = tuple(evaluate(item["observation"], w) for item in chosen)
                        groups.setdefault(sig, set()).add(evaluate(expr, w))
                    if all(len(vals) == 1 for vals in groups.values()):
                        cert.append(d_idx)
                util = sum(weights[i] for i in cert)
                rank = (-util, cost, len(keys), keys)
                if best_rank is None or rank < best_rank:
                    best_rank, best_cert = rank, cert
            plan = selector.plan("exact_partial", Solver("finite"), budget=budget)
            self.assertEqual((-best_rank[0], best_rank[1], list(best_rank[3]), best_cert),
                             (plan["decision_utility"], plan["cost"], sorted(plan["selected"]), plan["guaranteed_certified"]))
            self.assertTrue(plan["optimal"])

    def test_in_domain_conflict_and_distinct_fault_classes(self):
        # Verify in-domain conflict works for default category=1 (contradictory value 0, valid digest).
        c = service()
        snap = c.seed(fault="conflict", category=1)["snapshot"]["snapshot_id"]
        c.acquire(snap, ["inventory-export"])
        report = c.acquire(snap, ["scanner-index", "removal-receipt"])
        self.assertEqual(report["status"], "INCONSISTENT")
        self.assertEqual(report["failures"][0]["reason"], "inconsistent with model")
        self.assertEqual(len(c.store.list("evidence_quarantine")), 1)
        self.assertEqual(c.certify(snap, "order", [">=", "sellable", 7])["status"], "CERTIFIED_TRUE")
        # Verify invalid_domain and malformed are distinct from conflict.
        c2 = service()
        snap2 = c2.seed(fault="invalid_domain", category=1)["snapshot"]["snapshot_id"]
        rep2 = c2.acquire(snap2, ["scanner-index", "removal-receipt"])
        self.assertEqual(rep2["failures"][0]["reason"], "value outside declared outcome domain")
        c3 = service()
        snap3 = c3.seed(fault="malformed", category=1)["snapshot"]["snapshot_id"]
        rep3 = c3.acquire(snap3, ["scanner-index", "removal-receipt"])
        self.assertEqual(rep3["failures"][0]["reason"], "malformed evidence payload")

    def test_json_schema_operation_validation(self):
        c = service()
        c.seed()
        c.put_replica("v1-strict", "schema-test", 1)
        c.put_replica("v2-strict", "schema-test", 2)
        with self.assertRaises(Invalid):
            c.append("v1-strict", "warehouse-a", "remove", {"units": 1, "extra": 2}, "warehouse/inventory@1")
        with self.assertRaises(Invalid):
            c.append("v1-strict", "warehouse-a", "add", {"sellable": 1, "damaged": 0}, "warehouse/inventory@1")
        with self.assertRaises(Invalid):
            c.append("v2-strict", "warehouse-a", "remove", {"units": 1}, "warehouse/inventory@1")
        with self.assertRaises(Invalid):
            c.append("v2-strict", "warehouse-a", "remove", {"units": 1, "category": 3}, "warehouse/inventory@1")
        ev = c.append("v2-strict", "warehouse-a", "remove", {"units": 1, "category": 1}, "warehouse/inventory@1")
        self.assertEqual(ev["ingestion_status"], "READY")

    def test_http_remote_evidence_transport(self):
        from backend.remote_http import HttpRemoteEvidence, create_evidence_app, start_uvicorn_background

        private = Memory()
        app = create_evidence_app(private, latency_ms=2.0)
        try:
            url, stop = start_uvicorn_background(app)
        except PermissionError as error:
            self.skipTest(f"Environment denies loopback socket binding: {error}")
        try:
            # Provisioning helper uses separate remote store; runtime client holds no private store.
            provisioner = HttpRemoteEvidence(url, private, timeout_s=2.0)
            runtime_gateway = HttpRemoteEvidence(url, timeout_s=2.0)
            c = Coordinator(Memory(), runtime_gateway, "finite")
            c_setup = Coordinator(c.store, provisioner, "finite")
            fixture = c_setup.seed()
            snap = fixture["snapshot"]["snapshot_id"]
            plan = c.plan(snap, [[">=", "sellable", 7]], "exact")
            acq = c.acquire(snap, plan["selected"], plan["evidence_revision"])
            self.assertEqual(acq["status"], "COMPLETE")
            self.assertGreater(acq["actual_bytes"], 0)
            self.assertGreater(acq["simulated_ms"], 0)
            self.assertEqual(c.certify(snap, "http-order", [">=", "sellable", 7])["status"], "CERTIFIED_TRUE")
            # Verify missing (404), partial (206), malformed, corrupt, stale, and in-domain conflict.
            for fault, expected_reason in (
                ("partial", "partial transfer"),
                ("malformed", "malformed evidence payload"),
                ("corrupt", "invalid evidence integrity or value"),
                ("stale", "stale evidence or mismatched source"),
                ("invalid_domain", "value outside declared outcome domain"),
            ):
                with self.subTest(fault=fault):
                    f_snap = c_setup.seed(fault=fault)["snapshot"]["snapshot_id"]
                    rep = c.acquire(f_snap, ["scanner-index", "removal-receipt"])
                    self.assertEqual(rep["failures"][0]["reason"], expected_reason)
            c_snap = c_setup.seed(fault="conflict", category=1)["snapshot"]["snapshot_id"]
            c.acquire(c_snap, ["inventory-export"])
            c_rep = c.acquire(c_snap, ["scanner-index", "removal-receipt"])
            self.assertEqual(c_rep["status"], "INCONSISTENT")
            self.assertEqual(c_rep["failures"][0]["reason"], "inconsistent with model")
            # Missing item (404) & unavailable source (503).
            payload, nbytes, _, err = runtime_gateway.fetch("no-such-snap", "no-such-item")
            self.assertEqual((payload, err), (None, "source unavailable"))
            self.assertGreater(nbytes, 0)
            app.state.available = False
            fixture2 = c_setup.seed()
            rep = c.acquire(fixture2["snapshot"]["snapshot_id"], ["scanner-index"])
            self.assertEqual(rep["failures"][0]["reason"], "source unavailable")
            self.assertGreater(rep["actual_bytes"], 0)
            self.assertEqual(rep["modeled_cost"], 0)
            # Restart source and confirm recovery.
            app.state.available = True
            rep_retry = c.acquire(fixture2["snapshot"]["snapshot_id"], ["scanner-index"])
            self.assertEqual(rep_retry["status"], "COMPLETE")
            # Slow source timeout handling.
            app.state.latency_ms = 250.0
            fast_timeout = HttpRemoteEvidence(url, timeout_s=0.05)
            _, _, _, t_err = fast_timeout.fetch(fixture2["snapshot"]["snapshot_id"], "scanner-index")
            self.assertEqual(t_err, "source timeout")
        finally:
            stop()

    @unittest.skipUnless(get_z3(), "Z3 bindings unavailable")
    def test_symbolic_matches_exact(self):
        for mode in (True, False):
            c = service("z3")
            fixture = c.seed(mode)
            selector = selection_from_fixture(c, fixture)
            for budget in (None, 2, 3):
                expected = selector.plan("exact", Solver("z3"), budget)
                actual = selector.plan("symbolic", Solver("z3"), budget)
                self.assertEqual(actual["status"], expected["status"])
                self.assertEqual(actual["selected"], expected["selected"])
                self.assertEqual(actual["cost"], expected["cost"])


@unittest.skipUnless(os.getenv("PARADOX_TEST_MONGO_URI"), "Set PARADOX_TEST_MONGO_URI to a running test server")
class MongoTest(unittest.TestCase):
    def test_real_mongodb_vertical_slice_restart_and_pending_event(self):
        from backend.storage import Mongo

        uri = os.environ["PARADOX_TEST_MONGO_URI"]
        name = "paradoxdb_test_" + uuid4().hex
        store = Mongo(uri, name)
        private = Mongo(uri, name + "_remote", remote=True)
        self.addCleanup(store.client.drop_database, name)
        self.addCleanup(private.client.drop_database, name + "_remote")
        c = Coordinator(store, RemoteEvidence(private))
        result = run(c)
        resumed = Coordinator(Mongo(uri, name), RemoteEvidence(Mongo(uri, name + "_remote", remote=True)))
        snap = result["fixture"]["snapshot"]["snapshot_id"]
        self.assertEqual(resumed.certify(snap, "resumed", [">=", "sellable", 7])["status"], "CERTIFIED_TRUE")
        c.put_replica("legacy", "test", 1)
        later = CausalityTest.event("b", 2, ["a"])
        self.assertEqual(c.ingest(later)["ingestion_status"], "PENDING")
        self.assertEqual(resumed.ingest(CausalityTest.event("a", 1, []))["ingestion_status"], "READY")
        self.assertEqual(resumed.ingest(later)["ingestion_status"], "READY")
        # Unique replica sequence conflict, schema validation, quarantine, and exact_partial persistence.
        with self.assertRaises(Invalid):
            resumed.ingest(CausalityTest.event("dup-seq", 1, []))
        stored_parent = resumed.store.get("events", "a")
        with self.assertRaises(Invalid):
            resumed.store.insert("events", "index-collision", stored_parent | {"event_id": "index-collision"})
        resumed.set_online("legacy", False)
        queued = resumed.append("legacy", "warehouse-a", "remove", {"units": 1},
                               "warehouse/inventory@1", request_id="mongo-outbox")
        restarted = Coordinator(Mongo(uri, name), RemoteEvidence(private), "z3")
        self.assertEqual(restarted.store.get("edge_log", queued["event_id"])["local_sequence"], 3)
        restarted.set_online("legacy", True, reverse=True)
        self.assertEqual(restarted.event(queued["event_id"])["ingestion_status"], "READY")
        conf_snap = resumed.seed(fault="conflict", category=1)["snapshot"]["snapshot_id"]
        resumed.acquire(conf_snap, ["inventory-export"])
        conf_rep = resumed.acquire(conf_snap, ["scanner-index", "removal-receipt"])
        self.assertEqual(conf_rep["status"], "INCONSISTENT")
        self.assertEqual(len(Mongo(uri, name).list("evidence_quarantine", snapshot_id=conf_snap)), 1)
        partial_plan = resumed.plan(snap, [[">=", "sellable", 5], [">=", "sellable", 7]], "exact_partial")
        self.assertTrue(partial_plan["optimal"])


if __name__ == "__main__":
    unittest.main()
