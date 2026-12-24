import unittest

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
