import datetime as dt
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

from task_plan_generator import generate_task_plan
from task_plan_store import TaskPlanStore

if FastAPI is not None:
    from web.api.auth import verify_api_key
    from web.api.routers import task_plans


@unittest.skipIf(FastAPI is None, "FastAPI and httpx are required for API contract tests.")
class TaskPlansApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.store = TaskPlanStore(self.root)
        self.root_patch = patch.object(task_plans, "get_project_root", return_value=self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        app = FastAPI()
        app.dependency_overrides[verify_api_key] = lambda: None
        app.include_router(task_plans.router, prefix="/api/task-plans")
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def _save_plan(self, task_id: str = "TASK-api"):
        plan = generate_task_plan(
            user_task="Check the task plan API.",
            committee_report="Use the stored task snapshot.",
            project_root=self.root,
            now=dt.datetime(2026, 6, 22, 12, 0, 0),
        )
        plan["task_id"] = task_id
        saved = self.store.save_plan(plan)
        self.assertTrue(saved.ok, saved.to_dict())
        return saved

    def test_empty_catalog_is_a_successful_empty_list(self) -> None:
        response = self.client.get("/api/task-plans")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        self.assertFalse(self.store.root.exists())

    def test_list_and_detail_use_the_store_project_root_contract(self) -> None:
        saved = self._save_plan()

        listing = self.client.get("/api/task-plans")
        detail = self.client.get("/api/task-plans/TASK-api")

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json(), [saved.task_plan])
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json(), saved.task_plan)
        self.assertFalse((self.store.root / "task_plans").exists())

    def test_missing_plan_returns_404(self) -> None:
        response = self.client.get("/api/task-plans/TASK-missing")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Task plan not found."})

    def test_path_like_id_returns_400(self) -> None:
        for task_id in ("..%5Coutside", "D%3A%5Coutside", "bad%3Aid", "CON", "TASK."):
            with self.subTest(task_id=task_id):
                response = self.client.get(f"/api/task-plans/{task_id}")
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"detail": "Invalid task plan ID or path."})

    def test_invalid_limit_returns_422(self) -> None:
        for limit in ("0", "-1", "101", "invalid"):
            with self.subTest(limit=limit):
                response = self.client.get("/api/task-plans", params={"limit": limit})
                self.assertEqual(response.status_code, 422)

    def test_limit_is_applied_to_current_snapshots(self) -> None:
        self._save_plan("TASK-first")
        self._save_plan("TASK-second")

        response = self.client.get("/api/task-plans", params={"limit": 1})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)

    def test_corrupt_snapshot_is_an_explicit_sanitized_server_error(self) -> None:
        saved = self._save_plan()
        for content in ("private-invalid-json", "[]", '{"task_id": "TASK-wrong"}'):
            Path(saved.task_plan_path).write_text(content, encoding="utf-8")
            with self.subTest(content=content):
                detail = self.client.get("/api/task-plans/TASK-api")
                listing = self.client.get("/api/task-plans")
                self.assertEqual(detail.status_code, 500)
                self.assertEqual(detail.json(), {"detail": "Stored task plan could not be read."})
                self.assertEqual(listing.status_code, 500)
                self.assertEqual(listing.json(), {"detail": "Stored task plan catalog could not be read."})
                self.assertNotIn(str(self.root), detail.text + listing.text)
                self.assertNotIn("private-invalid-json", detail.text + listing.text)


if __name__ == "__main__":
    unittest.main()
