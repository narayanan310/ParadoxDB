import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.service import Coordinator, RemoteEvidence
from backend.storage import Memory


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(Coordinator(Memory(), RemoteEvidence(Memory()), "finite")))

    def post(self, path, body):
        response = self.client.post(path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_certify_plan_acquire_and_replay(self):
        scenario = self.post("/simulator/scenarios", {})
        snapshot = scenario["snapshot"]["snapshot_id"]
        target = {"snapshot_id": snapshot, "decision_id": "order", "expression": [">=", "sellable", 7]}
        self.assertEqual(self.post("/decisions/certify", target)["status"], "AMBIGUOUS")
        plan = self.post("/evidence/plan", {"snapshot_id": snapshot, "expressions": [target["expression"]]})
        self.assertEqual(plan["selected"], ["scanner-index", "removal-receipt"])
        log = self.post("/evidence/acquire", {"snapshot_id": snapshot, "selected": plan["selected"],
                                             "revision_id": plan["evidence_revision"]})
        replay = self.post("/replay", {"snapshot_id": snapshot, "previous_revision": log["previous_revision"]})
        self.assertEqual(replay["reevaluated"][0]["current"], "CERTIFIED_TRUE")
        history = self.client.get("/provenance/order").json()["history"]
        self.assertEqual([record["status"] for record in history], ["AMBIGUOUS", "CERTIFIED_TRUE"])
        catalog = self.client.get("/evidence/catalog", params={"snapshot_id": snapshot}).json()
        self.assertTrue(all("value" not in record and "integrity" not in record for record in catalog))

    def test_openapi_and_request_validation(self):
        self.assertIn("/events", self.client.get("/openapi.json").json()["paths"])
        self.assertEqual(self.client.get("/events/unknown").status_code, 404)
        self.assertEqual(self.client.post("/simulator/scenarios", json={"category":"1"}).status_code, 422)
        self.assertEqual(self.client.post("/events", json={"local_sequence":False}).status_code, 422)

    def test_built_dashboard_is_served(self):
        response = self.client.get("/")
        if response.status_code == 404:
            self.skipTest("Build the dashboard with npm run build")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="root"', response.text)

    def test_benchmarks_env_and_concurrent_access(self):
        with tempfile.TemporaryDirectory() as directory:
            processed = Path(directory) / "processed"
            processed.mkdir()
            (processed / "summary.json").write_text(json.dumps({"runs": 2, "engine": "finite", "methods": []}))
            old = os.environ.get("PARADOX_RESULTS_DIR")
            os.environ["PARADOX_RESULTS_DIR"] = directory
            try:
                self.assertEqual(self.client.get("/benchmarks").json()["runs"], 2)
            finally:
                if old is None:
                    os.environ.pop("PARADOX_RESULTS_DIR", None)
                else:
                    os.environ["PARADOX_RESULTS_DIR"] = old
        scenario = self.post("/simulator/scenarios", {})
        snap = scenario["snapshot"]["snapshot_id"]

        def worker(i):
            self.client.post("/decisions/certify", json={
                "snapshot_id": snap, "decision_id": f"d-{i}", "expression": [">=", "sellable", 5 + (i % 5)],
            })
            self.client.get("/evidence/catalog", params={"snapshot_id": snap})
            self.client.get("/metrics", params={"scenario": scenario["scenario"], "snapshot_id": snap})
            return self.client.get(f"/provenance/d-{i}").status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = list(pool.map(worker, range(18)))
        self.assertEqual(codes, [200] * 18)

    def test_request_validation_weights_and_acquire_timeout(self):
        scenario = self.post("/simulator/scenarios", {})
        snap = scenario["snapshot"]["snapshot_id"]
        bad_weight = self.client.post("/evidence/plan", json={
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "exact_partial", "weights": [0],
        })
        self.assertEqual(bad_weight.status_code, 422)
        bad_timeout = self.client.post("/evidence/acquire", json={
            "snapshot_id": snap, "selected": [], "timeout_ms": 0,
        })
        self.assertEqual(bad_timeout.status_code, 422)
        ok_acquire = self.post("/evidence/acquire", {
            "snapshot_id": snap, "selected": ["scanner-index"], "timeout_ms": 2000,
        })
        self.assertEqual(ok_acquire["status"], "COMPLETE")
