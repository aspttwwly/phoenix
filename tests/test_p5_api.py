"""Actual P5 owner API, durable command registration and explicit seed behavior."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from collaboration.engineering_executor import EngineeringExecutor
from collaboration.engineering_service import EngineeringService
from collaboration.engineering_store import EngineeringStore
from collaboration.pilot_registry import PILOT_ADAPTER_ID
from collaboration.worker_runtime import process_identity
from scripts.p5_prepare_pilot import ROOT, prepare_pilot
from web.api.routers import collaboration, engineering


class PilotApiTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".model_committee_backups/p5_api_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.seed = prepare_pilot(self.root, reason="Explicit automated owner protocol fixture", approve_goal=True)
        self.store = EngineeringStore(self.root)
        self.task_id = self.seed["task_id"]
        self.service = EngineeringService(self.store, ROOT)
        self.count = 0
        self.key_patch = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)
        self.app = FastAPI()
        self.app.state.conversation_data_root = self.root
        self.app.include_router(collaboration.router, prefix="/api/collaboration")
        self.app.include_router(engineering.router, prefix="/api/collaboration/engineering")
        self.app.dependency_overrides[collaboration.get_collaboration_store] = lambda: self.store
        self.app.dependency_overrides[engineering.get_engineering_service] = lambda: self.service
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8782", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        response = self.client.get("/api/collaboration/session")
        self.assertEqual(response.status_code, 200)
        self.headers = {"X-Phoenix-CSRF": response.json()["csrf_token"], "Origin": "http://127.0.0.1:8782"}

    def approve_plan(self, task_id=None):
        task = self.store.get_task(task_id or self.task_id)
        plan = task["plan_revisions"][-1]
        self.store.decide_revision("plan", plan["plan_revision_id"], "approve", expected_version=task["version"], actor="local_owner", idempotency_key="explicit-api-fixture-approve-" + task["task_id"])

    def post(self, action, payload, *, task_id=None, headers=None, key=None, version=None):
        self.count += 1
        selected = task_id or self.task_id
        return self.client.post(f"/api/collaboration/engineering/tasks/{selected}/commands", json={
            "expected_version": self.store.get_engineering(selected)["version"] if version is None else version,
            "action": action, "payload": payload,
        }, headers={**(self.headers if headers is None else headers), "Idempotency-Key": key or f"pilot-api-{self.count}"})

    def test_seed_is_explicit_idempotent_and_leaves_plan_pending_without_jobs(self):
        repeated = prepare_pilot(self.root, reason="Explicit automated owner protocol fixture", approve_goal=True)
        self.assertEqual(self.seed["project_id"], repeated["project_id"])
        self.assertEqual(self.seed["task_id"], repeated["task_id"])
        self.assertEqual(repeated["plan_decision"], "pending")
        self.assertFalse(repeated["current_workspace_present"])
        self.assertEqual(repeated["current_engineering_job_count"], 0)
        self.assertFalse(repeated["reference_patch_imported"])
        self.assertFalse(repeated["reference_patch_applied"])
        self.assertEqual(len(self.store.list_projects()), 1)
        self.assertEqual(len(self.store.list_tasks()), 1)
        with self.assertRaises(ValueError):
            prepare_pilot(ROOT, reason="Must not touch daily data", approve_goal=True)
        with self.assertRaises(ValueError):
            prepare_pilot(self.root / "not-created", reason="Not explicit", approve_goal=False)
        self.assertFalse((self.root / "not-created").exists())

    def test_unapproved_plan_cannot_queue_the_real_project_adapter(self):
        response = self.post("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.store.get_engineering(self.task_id)["jobs"], [])

    def test_pending_pilot_plan_get_shows_the_real_spec_without_opening_execution(self):
        before = self.store.get_task(self.task_id)
        self.assertIsNone(before["plan_revision"])
        self.assertEqual(before["plan_revisions"][-1]["decision"], "pending")
        response = self.client.get(f"/api/collaboration/engineering/tasks/{self.task_id}")
        self.assertEqual(response.status_code, 200, response.text)
        state = response.json()
        self.assertEqual(state["selected_adapter_id"], PILOT_ADAPTER_ID)
        self.assertEqual(state["pilot_spec"], self.seed["pilot_spec"])
        self.assertFalse(state["backtest_applicable"])
        self.assertEqual(state["research_result"], "not_applicable")
        self.assertTrue(state["backtest_not_applicable_reason"])
        self.assertNotIn("prepare_workspace", state["allowed_actions"])
        self.assertIsNone(state["workspace"])
        self.assertIsNone(state["current_delivery_id"])
        self.assertEqual(state["jobs"], [])
        self.assertEqual(state["runs"], [])
        self.assertEqual(self.store.get_task(self.task_id), before)

    def test_approved_pilot_rejects_research_commands_before_workspace_preparation(self):
        self.approve_plan()
        for action, payload in (("register_experiment", {"method_id": "fixed_prices_costs_v1", "reason": "Not applicable"}),
                                ("run_backtest", {"delivery_id": "not-prepared", "experiment_id": "not-applicable"})):
            with self.subTest(action=action):
                response = self.post(action, payload)
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json()["detail"]["code"], "backtest_not_applicable")
        state = self.store.get_engineering(self.task_id)
        self.assertIsNone(state["workspace"])
        self.assertEqual(state["jobs"], [])

    def test_owner_csrf_and_origin_checks_happen_before_command_registration(self):
        self.approve_plan()
        missing_csrf = self.post("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID}, headers={"Origin": "http://127.0.0.1:8782"})
        self.assertEqual(missing_csrf.status_code, 403)
        self.assertEqual(missing_csrf.json()["detail"]["code"], "csrf_invalid")
        foreign = self.post("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID}, headers={**self.headers, "Origin": "https://foreign.example"})
        self.assertEqual(foreign.status_code, 403)
        self.assertEqual(foreign.json()["detail"]["code"], "origin_rejected")
        with TestClient(self.app, base_url="http://127.0.0.1:8782", client=("198.51.100.7", 50000)) as remote:
            denied = remote.get(f"/api/collaboration/engineering/tasks/{self.task_id}")
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["detail"]["code"], "local_owner_only")
        with patch.dict(os.environ, {"PHOENIX_API_KEY": "p5-owner-api-fixture"}):
            unauthenticated = self.client.get(f"/api/collaboration/engineering/tasks/{self.task_id}")
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(self.store.get_engineering(self.task_id)["jobs"], [])

    def test_arbitrary_adapter_paths_and_commands_are_rejected(self):
        self.approve_plan()
        for payload in ({"adapter_id": "arbitrary_project"},
                        {"adapter_id": PILOT_ADAPTER_ID, "source_root": "D:/outside"},
                        {"adapter_id": PILOT_ADAPTER_ID, "command": "arbitrary.exe"},
                        {"adapter_id": PILOT_ADAPTER_ID, "allowed_paths": ["other.py"]}):
            with self.subTest(payload=payload):
                response = self.post("prepare_workspace", payload)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.store.get_engineering(self.task_id)["jobs"], [])

    def test_same_key_registers_one_persistent_queued_job_without_running_it(self):
        self.approve_plan()
        first = self.post("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID}, key="same-pilot-command", version=0)
        second = self.post("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID}, key="same-pilot-command", version=0)
        self.assertEqual(first.status_code, 202, first.text)
        self.assertEqual(second.status_code, 202, second.text)
        self.assertTrue(second.json()["replayed"])
        self.assertEqual(first.json()["data"], second.json()["data"])
        state = self.store.get_engineering(self.task_id)
        self.assertEqual(len(state["jobs"]), 1)
        self.assertEqual(state["jobs"][0]["status"], "queued")
        self.assertIsNone(state["workspace"])
        self.assertEqual(state["runs"], [])

    def test_both_registered_adapters_can_only_queue_their_approved_scope(self):
        self.approve_plan()
        response = self.post("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID})
        self.assertEqual(response.status_code, 202, response.text)
        task = self.store.create_task(self.seed["project_id"], {"title": "Separate synthetic API control fixture"}, actor="local_owner", idempotency_key="api-control-task")["data"]["task"]
        self.store.create_plan_revision(task["task_id"], {"content": {
            "objective": "Keep the original controlled sample available", "allowed_paths": ["strategy.py"],
            "forbidden_paths": ["data.json", "config.json", "run_checks.py"],
            "acceptance_criteria": ["No arbitrary adapter or command"], "steps": ["Prepare only on an explicit request"],
        }}, expected_version=task["version"], actor="local_owner", idempotency_key="api-control-plan")
        self.approve_plan(task["task_id"])
        response = self.post("prepare_workspace", {"adapter_id": "recoverable_sample_v1"}, task_id=task["task_id"])
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.store.get_engineering(task["task_id"])["jobs"][0]["status"], "queued")

    def test_real_preparation_then_api_backtest_is_rejected_without_research_execution(self):
        self.approve_plan()
        response = self.post("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID})
        self.assertEqual(response.status_code, 202, response.text)
        job = self.store.claim_engineering_job("p5_api_preparation_fixture", process_identity())
        result = EngineeringExecutor(self.store, ROOT).execute(job)
        finished = self.store.finish_engineering_job(job["job_id"], result)
        self.assertEqual(finished["status"], "succeeded", finished.get("reason"))
        state = self.store.get_engineering(self.task_id)
        self.assertTrue(Path(state["workspace"]["root"]).is_dir())
        self.assertFalse(state["backtest_applicable"])
        response = self.post("run_backtest", {"delivery_id": state["current_delivery_id"], "experiment_id": "not-applicable"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "backtest_not_applicable")
        response = self.post("register_experiment", {"method_id": "fixed_prices_costs_v1", "reason": "Not research"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "backtest_not_applicable")
        self.assertEqual(len(self.store.get_engineering(self.task_id)["jobs"]), 1)


if __name__ == "__main__":
    unittest.main()
