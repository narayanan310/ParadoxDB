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


if __name__ == "__main__":
    unittest.main()
