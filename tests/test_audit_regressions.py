"""Regressions for the corrective audit, including durable and HTTP-facing paths."""

import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from urllib.error import HTTPError
from urllib.parse import urlsplit
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.logic import Invalid, get_z3
from backend.remote_http import HttpRemoteEvidence, create_evidence_app
from backend.service import Coordinator, RemoteEvidence
from backend.storage import Memory
from benchmarks.run import METHODS, evaluate_method, mixed_workload, summarize

ROOT = Path(__file__).resolve().parent.parent


def warehouse_contract():
    return json.loads((ROOT / "contracts/warehouse/inventory.json").read_text())


class AuditRegressionTest(unittest.TestCase):
    def test_offline_reservations_validate_the_combined_causal_graph(self):
        c = Coordinator(Memory(), RemoteEvidence(Memory()), "finite")
        contract = c.put_contract(warehouse_contract())["contract_id"]
        c.put_replica("legacy", "warehouse", 1, online=False)
        c.put_replica("peer", "warehouse", 1)
        first = c.append("legacy", "warehouse-a", "remove", {"units": 1}, contract, ["peer:1"])
        args = ("peer", "warehouse-a", "remove", {"units": 1}, contract)
        with self.assertRaisesRegex(Invalid, "cycle"):
            c.append(*args, parents=[first["event_id"]])
        self.assertEqual(c.store.list("events"), [])
        collision = {key: value for key, value in first.items() if key != "ingestion_status"}
        with self.assertRaisesRegex(Invalid, "queued event identifier"):
            c.ingest(collision | {"payload": {"units": 2}})
        with self.assertRaisesRegex(Invalid, "Duplicate replica sequence"):
            c.ingest(collision | {"event_id": "different-id"})
        parent = c.append(*args)
        self.assertEqual(parent["event_id"], "peer:1")
        c.set_online("legacy", True)
        self.assertEqual(c.event(first["event_id"])["ingestion_status"], "READY")

    def test_online_retry_after_write_and_offline_retry(self):
        class Store(Memory):
            fail_after_online_insert = True

            def insert(self, collection, key, record):
                super().insert(collection, key, record)
                if collection == "events" and self.fail_after_online_insert:
                    self.fail_after_online_insert = False
                    raise OSError("lost acknowledgement")

        c = Coordinator(Store(), RemoteEvidence(Memory()), "finite")
        contract = c.put_contract(warehouse_contract())["contract_id"]
        c.put_replica("legacy", "warehouse", 1)
        args = ("legacy", "warehouse-a", "remove", {"units": 1}, contract)
        with self.assertRaises(OSError):
            c.append(*args, request_id="request-a")
        event = c.append(*args, request_id="request-a")
        self.assertEqual(event["local_sequence"], 1)
        self.assertEqual(len(c.store.list("events")), 1)
        self.assertEqual(c.store.list("edge_log"), [])
        with self.assertRaisesRegex(Invalid, "already assigned"):
            c.append("legacy", "warehouse-a", "remove", {"units": 2}, contract, request_id="request-a")
        c.set_online("legacy", False)
        queued = c.append(*args, request_id="request-b")
        self.assertEqual(c.append(*args, request_id="request-b"), queued)
        c.set_online("legacy", True, reverse=True)
        self.assertEqual(c.append(*args, request_id="request-b")["local_sequence"], 2)
        self.assertEqual(len(c.store.list("events")), 2)

    def test_catalog_domains_checked_against_original_worlds_and_availability(self):
        for engine in (["finite", "z3"] if get_z3() else ["finite"]):
            with self.subTest(engine=engine):
                c = Coordinator(Memory(), RemoteEvidence(Memory()), engine)
                fixture = c.seed()
                snap = fixture["snapshot"]["snapshot_id"]
                scanner = fixture["replicas"]["scanner"]
                first = c.certify(snap, "order", [">=", "sellable", 7])
                self.assertIn("removal-receipt", first["candidate_evidence"])
                c.set_online(scanner, False)
                self.assertEqual(c.certify(snap, "order", [">=", "sellable", 7])["candidate_evidence"], [])
                with self.assertRaisesRegex(Invalid, "different expression"):
                    c.certify(snap, "order", [">=", "sellable", 8])
                self.assertEqual(c.certify(snap, "order", [">=", "sellable", 8], 2)["status"], "AMBIGUOUS")
                c.set_online(scanner, True)
                c.acquire(snap, ["inventory-export"])
                receipt = next(item for item in fixture["catalog"] if item["evidence_id"] == "removal-receipt")
                with self.assertRaisesRegex(Invalid, "omits a possible observation"):
                    c.add_catalog(snap, [receipt | {"evidence_id": "incomplete-domain", "domain": [1]}])
                self.assertNotIn("incomplete-domain", c.catalog(snap))

    def test_malformed_expressions_and_required_schema(self):
        c = Coordinator(Memory(), RemoteEvidence(Memory()), "finite")
        fixture = c.seed()
        snapshot = fixture["snapshot"]["snapshot_id"]
        client = TestClient(create_app(c))
        decision = {"snapshot_id": snapshot, "decision_id": "empty-ast", "expression": []}
        self.assertEqual(client.post("/decisions/certify", json=decision).json()["status"], "UNSUPPORTED")
        deep = True
        for _ in range(100):
            deep = ["not", deep]
        decision["expression"] = deep
        self.assertEqual(client.post("/decisions/certify", json=decision).status_code, 422)
        self.assertEqual(client.post("/evidence/plan", json={
            "snapshot_id": snapshot, "expressions": [True], "weights": [1_000_001],
        }).status_code, 422)
        strict = c.put_contract(warehouse_contract() | {
            "contract_id": "warehouse/strict", "require_operation_schema": True,
        })["contract_id"]
        c.put_replica("strict", "strict", 1)
        args = ("strict", "warehouse-a", "remove", {"units": 1}, strict)
        with self.assertRaisesRegex(Invalid, "requires a registered"):
            c.append(*args)
        schema = {
            "schema_id": "strict/v1", "domain": "warehouse", "version": 1,
            "semantic_contract_id": strict, "definition": True,
            "operations": {"remove": {"$ref": "#/$defs/op", "$defs": {"op": {"type": "object"}}}},
        }
        c.put_schema(schema)
        self.assertEqual(c.append(*args)["ingestion_status"], "READY")
        with self.assertRaisesRegex(Invalid, "Only local JSON Schema references"):
            c.put_schema(schema | {"schema_id": "strict/invalid", "definition": {"$ref": "urn:outside"}})

    def test_http_asgi_round_trip_and_external_mode_isolation(self):
        private = Memory()
        source = TestClient(create_evidence_app(private))
        provision = RemoteEvidence(private)
        c = Coordinator(Memory(), provision, "finite")
        fixture = c.seed()
        snap = fixture["snapshot"]["snapshot_id"]
        receipt = next(item for item in fixture["catalog"] if item["evidence_id"] == "inventory-export")
        item = receipt | {"evidence_id": "archive/receipt"}
        c.add_catalog(snap, [item])
        provision.record(snap, item, 1)

        class Response(io.BytesIO):
            def __init__(self, body, status):
                super().__init__(body)
                self.status = status

        def asgi_opener(url, timeout):
            self.assertLessEqual(timeout, 0.5)
            target = urlsplit(url)
            response = source.get(f"{target.path}?{target.query}")
            if response.status_code >= 400:
                raise HTTPError(url, response.status_code, "test", response.headers, io.BytesIO(response.content))
            return Response(response.content, response.status_code)

        gateway = HttpRemoteEvidence("http://evidence.local", timeout_s=0.5)
        c.remote = gateway
        with patch("backend.remote_http.urllib.request.urlopen", side_effect=asgi_opener):
            payload, count, _, error = gateway.fetch(snap, item["evidence_id"])
            self.assertIsNone(error)
            self.assertEqual(payload["value"], 1)
            self.assertEqual(count, len(source.get("/evidence", params={
                "snapshot_id": snap, "evidence_id": item["evidence_id"],
            }).content))
            acquired = c.acquire(snap, [item["evidence_id"]], timeout_ms=500)
            self.assertEqual(acquired["status"], "COMPLETE")
            self.assertEqual(acquired["actual_bytes"], count)
            _, missing_bytes, _, error = gateway.fetch(snap, "missing")
            self.assertGreater(missing_bytes, 0)
            self.assertEqual(error, "source unavailable")
        with patch("backend.remote_http.urllib.request.urlopen", return_value=Response(b'{"value":NaN}', 200)):
            self.assertIsInstance(gateway.fetch(snap, "odd")[0], str)
        with patch.dict(os.environ, {"PARADOX_REMOTE_URL": "http://evidence.local"}), \
                patch("backend.api.connect", return_value=(Memory(), None)) as connect:
            external = TestClient(create_app())
            connect.assert_called_once_with(include_private=False)
            self.assertEqual(external.post("/simulator/scenarios", json={}).status_code, 422)
            self.assertEqual(external.get("/contracts").json(), [])

    def test_acquisition_releases_coordinator_lock_while_waiting(self):
        started, release = Event(), Event()

        class BlockingSource(RemoteEvidence):
            def fetch(self, snapshot_id, evidence_id, *, timeout_s=None):
                started.set()
                if not release.wait(3):
                    raise TimeoutError("test source disconnected")
                return super().fetch(snapshot_id, evidence_id, timeout_s=timeout_s)

        c = Coordinator(Memory(), BlockingSource(Memory()), "finite")
        client = TestClient(create_app(c))
        fixture = c.seed()
        snap = fixture["snapshot"]["snapshot_id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            inflight = pool.submit(c.acquire, snap, ["scanner-index"])
            try:
                self.assertTrue(started.wait(1))
                catalog = pool.submit(client.get, "/evidence/catalog", params={"snapshot_id": snap})
                self.assertEqual(catalog.result(timeout=1).status_code, 200)
            finally:
                release.set()
            self.assertEqual(inflight.result(timeout=1)["status"], "COMPLETE")

    @unittest.skipUnless(get_z3(), "Z3 bindings unavailable")
    def test_hard_budget_applies_to_every_baseline(self):
        for method in METHODS:
            with self.subTest(method=method):
                c, snap, decisions, _ = mixed_workload(829, 6, "partial-budget", "z3")
                row, outputs = evaluate_method(c, snap, decisions, method, 829, budget=2, weights=[1, 3])
                self.assertLessEqual(row["cost"], 2)
                self.assertEqual(row["covered_weight"], sum(w for w, answer in zip([1, 3], outputs)
                                                           if answer is not None))

    def test_equal_coverage_counts_with_different_answers_are_not_paired(self):
        common = {"seed": 42, "profile": "budget", "cost": 3, "bytes": 12,
                  "covered": 1, "decisions": 2, "incorrect": 0, "elapsed_ms": 1.0,
                  "replay_agrees": True, "status": "PARTIAL", "vector_feasible": False}
        rows = [common | {"method": "ec2", "answered": "10"},
                common | {"method": "ces_adaptive_exact", "answered": "01"}]
        self.assertEqual(summarize(rows, 1, "finite", 1)["matched_coverage"]["vs_ec2"], {})
