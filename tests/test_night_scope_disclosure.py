"""Read-only capability disclosure for new real cases, without enabling execution."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from collaboration.engineering_service import EngineeringService
from collaboration.engineering_store import EngineeringStore
from collaboration.pilot_registry import PILOT_ADAPTER_ID, PILOT_ALLOWED_PATHS
from web.api.routers import collaboration, engineering

ROOT = Path(__file__).resolve().parents[1]


class NightScopeDisclosureTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".model_committee_backups/night_scope_tests"
        parent.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(directory.cleanup)
        self.store = EngineeringStore(Path(directory.name))
        self.sequence = 0
        project = self.store.create_project({"name": "New-case capability fixture"}, **self.write())["data"]["project"]
        proposed = self.store.create_goal_revision(project["project_id"], {"content": {
            "objective": "Track one manually scoped real case", "success_criteria": ["Record the actual project boundary"]}},
            expected_version=project["version"], **self.write())
        self.project = self.store.decide_revision("goal", proposed["data"]["goal_revision"]["goal_revision_id"],
            "approve", expected_version=proposed["data"]["project"]["version"], **self.write())["data"]["project"]
        self.task = self.store.create_task(self.project["project_id"], {"title": "A new case"}, **self.write())["data"]["task"]
        self.service = EngineeringService(self.store, ROOT)
        environment = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        environment.start()
        self.addCleanup(environment.stop)
        app = FastAPI()
        app.state.conversation_data_root = self.store.project_root
        app.include_router(collaboration.router, prefix="/api/collaboration")
        app.include_router(engineering.router, prefix="/api/collaboration/engineering")
        app.dependency_overrides[collaboration.get_collaboration_store] = lambda: self.store
        app.dependency_overrides[engineering.get_engineering_service] = lambda: self.service
        self.client = TestClient(app, base_url="http://127.0.0.1:8782", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        session = self.client.get("/api/collaboration/session")
        self.headers = {"X-Phoenix-CSRF": session.json()["csrf_token"], "Origin": "http://127.0.0.1:8782"}

    def write(self):
        self.sequence += 1
        return {"actor": "local_owner", "idempotency_key": f"scope-fixture-{self.sequence}"}

    def plan(self, allowed):
        current = self.store.get_task(self.task["task_id"])
        return self.store.create_plan_revision(current["task_id"], {"content": {
            "objective": "Explicitly scope one manual case", "allowed_paths": allowed, "forbidden_paths": [],
            "acceptance_criteria": ["Require actual evidence"], "steps": ["Approve", "Check"]}},
            expected_version=current["version"], **self.write())["data"]

    def get_state(self):
        before = self.store.get_task(self.task["task_id"])
        response = self.client.get(f"/api/collaboration/engineering/tasks/{self.task['task_id']}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.store.get_task(self.task["task_id"]), before)
        state = response.json()
        self.assertEqual(state["jobs"], [])
        self.assertIsNone(state["workspace"])
        self.assertIsNone(state["current_delivery_id"])
        return state

    def test_no_plan_is_explicit_and_does_not_present_a_default_sample(self):
        state = self.get_state()
        self.assertEqual(state["adapter_status"], "not_planned")
        self.assertIsNone(state["selected_adapter_id"])
        self.assertIn("计划", state["adapter_notice"])
        self.assertNotIn("prepare_workspace", state["allowed_actions"])

    def test_arbitrary_case_keeps_manual_plan_approval_but_cannot_run_a_sample_in_its_place(self):
        proposed = self.plan(["src/app.py"])
        state = self.get_state()
        self.assertEqual(state["adapter_status"], "unsupported")
        self.assertIsNone(state["selected_adapter_id"])
        self.assertIn("讨论", state["unsupported_reason"])
        task = self.store.decide_revision("plan", proposed["plan_revision"]["plan_revision_id"], "approve",
            expected_version=proposed["task"]["version"], **self.write())["data"]["task"]
        self.assertEqual(task["status"], "ready")
        state = self.get_state()
        self.assertEqual(state["adapter_status"], "unsupported")
        self.assertIsNone(state["selected_adapter_id"])
        self.assertEqual(state["allowed_actions"], [])
        for adapter in ("recoverable_sample_v1", PILOT_ADAPTER_ID):
            self.sequence += 1
            response = self.client.post(f"/api/collaboration/engineering/tasks/{task['task_id']}/commands", json={
                "action": "prepare_workspace", "payload": {"adapter_id": adapter}, "expected_version": state["version"]},
                headers={**self.headers, "Idempotency-Key": f"blocked-scope-{self.sequence}"})
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()["detail"]["code"], "pilot_scope_required")
        self.assertEqual(self.get_state()["jobs"], [])

    def test_same_named_strategy_is_disclosed_as_fixed_synthetic_source(self):
        self.plan(["strategy.py"])
        state = self.get_state()
        self.assertEqual(state["adapter_status"], "registered")
        self.assertEqual(state["selected_adapter_id"], "recoverable_sample_v1")
        self.assertIn("固定合成", state["adapter_notice"])
        self.assertIn("不会加载", state["adapter_notice"])
        self.assertIn("同名", state["adapter_notice"])
        self.assertNotIn("prepare_workspace", state["allowed_actions"])

    def test_registered_real_pilot_remains_distinct_pending_and_backtest_not_applicable(self):
        self.plan(list(PILOT_ALLOWED_PATHS))
        state = self.get_state()
        self.assertEqual(state["adapter_status"], "registered")
        self.assertEqual(state["selected_adapter_id"], PILOT_ADAPTER_ID)
        self.assertFalse(state["backtest_applicable"])
        self.assertEqual(state["research_result"], "not_applicable")
        self.assertNotIn("prepare_workspace", state["allowed_actions"])
        self.assertEqual(self.store.get_task(self.task["task_id"])["plan_revisions"][-1]["decision"], "pending")


if __name__ == "__main__":
    unittest.main()
