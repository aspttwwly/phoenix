import os
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

if find_spec("fastapi") is not None and find_spec("httpx") is not None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
else:
    FastAPI = None
    TestClient = None

from phoenix_stage_plan import PhoenixStagePlanStore

if FastAPI is not None:
    from web.api import deps
    from web.api.routers import autopilot


@unittest.skipIf(FastAPI is None, "FastAPI and httpx are required for API contract tests.")
class AutopilotApiContractTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(autopilot.router, prefix="/api/autopilot")
        self.client = TestClient(app)
        self.auth = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        self.auth.start()
        self.addCleanup(self.auth.stop)
        self.addCleanup(self.client.close)

    def test_unconnected_start_does_not_report_running(self):
        response = self.client.post("/api/autopilot/start", json={"max_cycles": 2})
        self.assertEqual(response.status_code, 501)
        self.assertEqual(response.json()["detail"]["code"], "not_implemented")
        status = self.client.get("/api/autopilot/status").json()
        self.assertFalse(status["execution_available"])
        self.assertFalse(status["running"])
        self.assertEqual(status["last_action"], "not_implemented")
        self.assertNotEqual(status["message"], "")

    def test_unconnected_stop_does_not_claim_to_stop_an_unobserved_process(self):
        response = self.client.post("/api/autopilot/stop")
        self.assertEqual(response.status_code, 501)
        self.assertEqual(response.json()["detail"]["operation"], "autopilot.stop")

    def test_stage_plan_api_reads_existing_project_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = PhoenixStagePlanStore(root)
            plan = store.create_plan("P0 sample", "Read the existing stage plan.")
            with patch.object(deps, "get_project_root", return_value=root):
                response = self.client.get("/api/autopilot/stage-plans")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()[0]["plan_id"], plan["plan_id"])
            self.assertFalse((root / "stage_plans" / "stage_plans").exists())

    def test_web_stores_use_project_root_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(deps, "get_project_root", return_value=root):
                self.assertEqual(deps.get_stage_plan_store().plans_root, root / "stage_plans")
                self.assertEqual(deps.get_research_store().projects_root, root / "research_projects")


if __name__ == "__main__":
    unittest.main()
