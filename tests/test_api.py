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

    def test_strict_contract_schema_models_cors_and_body_cap(self):
        # Extra field rejected strictly on /contracts and /schemas.
        bad_contract = self.client.post("/contracts", json={
            "contract_id": "x/y@1", "domain": "x", "version": 1,
            "initial": {"a": 1}, "derived": {}, "invariants": [],
            "rules": [{"schema_version": 1, "operation": "op", "payload": {}, "variables": {}, "deltas": {}}],
            "unexpected": True,
        })
        self.assertEqual(bad_contract.status_code, 422)
        bad_schema = self.client.post("/schemas", json={
            "schema_id": "x/v1", "domain": "x", "version": 1,
            "definition": {"type": "object"}, "semantic_contract_id": "x/y@1",
            "extra_field": 1,
        })
        self.assertEqual(bad_schema.status_code, 422)
        # Body size cap returns structured 413 JSON.
        old_max = os.environ.get("PARADOX_MAX_REQUEST_BYTES")
        old_cors = os.environ.get("PARADOX_CORS_ORIGINS")
        os.environ["PARADOX_MAX_REQUEST_BYTES"] = "64"
        os.environ["PARADOX_CORS_ORIGINS"] = "http://127.0.0.1:5173"
        try:
            capped = TestClient(create_app(Coordinator(Memory(), RemoteEvidence(Memory()), "finite")))
            too_big = capped.post("/simulator/scenarios", content=b"{" + b" " * 100 + b"}",
                                  headers={"Content-Type": "application/json"})
            self.assertEqual(too_big.status_code, 413)
            self.assertEqual(too_big.json()["error"], "PayloadTooLarge")
            preflight = capped.options(
                "/health",
                headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "GET"},
            )
            self.assertEqual(preflight.headers.get("access-control-allow-origin"), "http://127.0.0.1:5173")
        finally:
            if old_max is None:
                os.environ.pop("PARADOX_MAX_REQUEST_BYTES", None)
            else:
                os.environ["PARADOX_MAX_REQUEST_BYTES"] = old_max
            if old_cors is None:
                os.environ.pop("PARADOX_CORS_ORIGINS", None)
            else:
                os.environ["PARADOX_CORS_ORIGINS"] = old_cors

    def test_concurrent_api_reads_during_slow_acquire(self):
        import threading

        entered = threading.Event()
        release = threading.Event()
        inner = RemoteEvidence(Memory())

        class SlowRemote:
            def record(self, *args, **kwargs):
                return inner.record(*args, **kwargs)

            def fetch(self, snapshot_id, evidence_id):
                if evidence_id == "scanner-index":
                    entered.set()
                    release.wait(timeout=3.0)
                return inner.fetch(snapshot_id, evidence_id)

        client = TestClient(create_app(Coordinator(Memory(), SlowRemote(), "finite")))
        scenario = client.post("/simulator/scenarios", json={}).json()
        snap = scenario["snapshot"]["snapshot_id"]
        plan = client.post("/evidence/plan", json={"snapshot_id": snap, "expressions": [[">=", "sellable", 7]]}).json()
        acq_status = {}

        def do_acquire():
            acq_status["code"] = client.post("/evidence/acquire", json={
                "snapshot_id": snap, "selected": plan["selected"], "revision_id": plan["evidence_revision"],
            }).status_code

        t = threading.Thread(target=do_acquire)
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        metrics_resp = client.get("/metrics", params={"scenario": scenario["scenario"], "snapshot_id": snap})
        self.assertEqual(metrics_resp.status_code, 200)
        release.set()
        t.join(timeout=3.0)
        self.assertEqual(acq_status.get("code"), 200)

    def test_bounds_and_adaptive_session_endpoints(self):
        scenario = self.post("/simulator/scenarios", {})
        snap = scenario["snapshot"]["snapshot_id"]
        bounds = self.post("/decisions/bounds", {"snapshot_id": snap, "expression": "sellable"})
        self.assertEqual((bounds["status"], bounds["min_val"], bounds["max_val"]), ("BOUNDED", 6, 8))
        plan = self.post("/evidence/plan", {
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "ces_adaptive_exact",
        })
        self.assertEqual(plan["next_step"], "scanner-index")
        self.assertEqual(plan["world_limit"], 4096)
        step = self.post("/evidence/session/step", {
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "ces_adaptive_exact", "acquire": True,
        })
        self.assertEqual(step["next_evidence"], "scanner-index")
        self.assertEqual(step["acquisition"]["status"], "COMPLETE")
        step2 = self.post("/evidence/session/step", {
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "ces_adaptive_exact", "acquire": True,
        })
        self.assertEqual(step2["next_evidence"], "removal-receipt")
        done = self.post("/evidence/session/step", {
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "ces_adaptive_exact",
        })
        self.assertTrue(done["done"])
        self.assertEqual(done["status"], "RESOLVED")
        bounds_after = self.post("/decisions/bounds", {"snapshot_id": snap, "expression": "sellable"})
        self.assertEqual((bounds_after["min_val"], bounds_after["max_val"], bounds_after["ambiguous"]), (8, 8, False))

    def test_domains_fintech_and_quarantine_endpoint(self):
        doms = self.client.get("/domains").json()
        self.assertEqual({d["domain"] for d in doms}, {"warehouse", "fintech"})
        fintech = self.post("/simulator/scenarios", {"domain": "fintech", "category": 0, "fault": "forged_payload"})
        snap = fintech["snapshot"]["snapshot_id"]
        bounds = self.post("/decisions/bounds", {"snapshot_id": snap, "expression": "merchant_net"})
        self.assertEqual((bounds["min_val"], bounds["max_val"]), (1500, 1580))
        acq = self.post("/evidence/acquire", {"snapshot_id": snap, "selected": ["auth-manifest", "gateway-tier-receipt"]})
        self.assertEqual(acq["failures"][0]["reason"], "signature_invalid")
        q = self.client.get("/evidence/quarantine", params={"snapshot_id": snap}).json()
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["reason"], "signature_invalid")
        # Invalid warehouse category=2 rejected cleanly with 422.
        bad = self.client.post("/simulator/scenarios", json={"domain": "warehouse", "category": 2})
        self.assertEqual(bad.status_code, 422)

    def test_rejects_nan_json_and_bool_category(self):
        # Modality 3 regressions: NaN/Infinity must return 422 (never 500), and bool category must return 422.
        nan_resp = self.client.post(
            "/decisions/certify",
            content=b'{"snapshot_id":"s","decision_id":"d","expression":[">=","sellable",NaN]}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(nan_resp.status_code, 422)
        inf_resp = self.client.post(
            "/decisions/certify",
            content=b'{"snapshot_id":"s","decision_id":"d","expression":[">=","sellable",Infinity]}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(inf_resp.status_code, 422)
        bool_resp = self.client.post("/simulator/scenarios", json={"category": True})
        self.assertEqual(bool_resp.status_code, 422)

    def test_adaptive_session_step_symbolic_partial(self):
        from backend.logic import get_z3

        if not get_z3():
            self.skipTest("Z3 bindings unavailable")
        z3_client = TestClient(create_app(Coordinator(Memory(), RemoteEvidence(Memory()), "z3")))
        scen = z3_client.post("/simulator/scenarios", json={"domain": "warehouse", "category": 1}).json()
        snap = scen["snapshot"]["snapshot_id"]
        step1 = z3_client.post("/evidence/session/step", json={
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "symbolic_partial", "acquire": True,
        }).json()
        self.assertEqual(step1["status"], "STEP_READY")
        self.assertEqual(step1["next_evidence"], "scanner-index")
        self.assertIsNone(step1["world_limit"])
        self.assertIsNone(step1["pair_limit"])
        self.assertIsNone(step1["max_items"])
        self.assertEqual(step1["iterations_limit"], 150)
        step2 = z3_client.post("/evidence/session/step", json={
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "symbolic_partial", "acquire": True,
            "revision_id": step1["evidence_revision"],
        }).json()
        self.assertEqual(step2["status"], "STEP_READY")
        self.assertEqual(step2["next_evidence"], "removal-receipt")
        done = z3_client.post("/evidence/session/step", json={
            "snapshot_id": snap, "expressions": [[">=", "sellable", 7]],
            "algorithm": "symbolic_partial",
            "revision_id": step2["evidence_revision"],
        }).json()
        self.assertTrue(done["done"])
        self.assertEqual(done["status"], "RESOLVED")
