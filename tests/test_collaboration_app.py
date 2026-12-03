import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.store import CollaborationStore
from task_plan_generator import generate_task_plan
from task_plan_store import TaskPlanStore

WEB_AVAILABLE = all(importlib.util.find_spec(name) for name in ("fastapi", "httpx", "uvicorn"))
if WEB_AVAILABLE:
    from fastapi.testclient import TestClient

    import phoenix_server
    from web.api import app as app_module
    from web.api.routers.collaboration import get_collaboration_store


@unittest.skipUnless(WEB_AVAILABLE, "FastAPI/httpx/uvicorn are required for application contract tests.")
class CollaborationApplicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = CollaborationStore(self.root)
        previous = app_module.app.dependency_overrides.copy()
        app_module.app.dependency_overrides[get_collaboration_store] = lambda: self.store
        def restore_dependencies():
            app_module.app.dependency_overrides.clear()
            app_module.app.dependency_overrides.update(previous)
        self.addCleanup(restore_dependencies)
        environment = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        environment.start()
        self.addCleanup(environment.stop)
        self.client = TestClient(app_module.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        session = self.client.get("/api/collaboration/session")
        self.assertEqual(session.status_code, 200)
        self.csrf = session.json()["csrf_token"]

    def post(self, path, data, key):
        return self.client.post(
            "/api/collaboration" + path, json=data,
            headers={"X-Phoenix-CSRF": self.csrf, "Idempotency-Key": key, "Origin": "http://127.0.0.1"},
        )

    def test_application_mounts_authoritative_store_and_handoff(self):
        project = self.post("/projects", {"name": "Application fixture"}, "project").json()["data"]["project"]
        response = self.client.get("/api/collaboration/board")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["current_project"]["project_id"], project["project_id"])
        self.assertFalse(response.json()["execution_available"])
        self.assertEqual(CollaborationStore(self.root).get_project(project["project_id"])["name"], "Application fixture")

    def test_legacy_import_is_owner_triggered_and_frozen(self):
        project = self.post("/projects", {"name": "Legacy fixture"}, "project").json()["data"]["project"]
        plan = generate_task_plan(user_task="Import a historical task.", committee_report="Historical fixture.", project_root=self.root)
        legacy = TaskPlanStore(self.root)
        legacy.save_plan(plan)
        response = self.post("/imports/legacy-plans", {
            "project_id": project["project_id"], "legacy_task_id": plan["task_id"],
        }, "import")
        self.assertEqual(response.status_code, 200, response.text)
        task_id = response.json()["data"]["task"]["task_id"]
        export = self.client.get(f"/api/collaboration/tasks/{task_id}/handoff")
        self.assertEqual(export.status_code, 200, export.text)
        self.assertFalse(export.json()["authoritative"])
        self.assertEqual(export.json()["task"]["engineering_result"], "unverified")

    def test_unknown_api_never_returns_a_successful_spa_page(self):
        response = self.client.get("/api/collaboration/does-not-exist")
        self.assertEqual(response.status_code, 404)

    def test_spa_cannot_read_project_files_outside_frontend(self):
        frontend = self.root / "dist"
        frontend.mkdir()
        (frontend / "index.html").write_text("<html>fixture</html>")
        (self.root / "private.txt").write_text("not-a-frontend-asset")
        with patch.object(app_module, "_FRONTEND_DIST", frontend):
            response = self.client.get("/%2e%2e/private.txt")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("not-a-frontend-asset", response.text)

    def test_default_server_does_not_expose_local_owner_or_trust_forwarded_peer(self):
        with patch("sys.argv", ["phoenix_server.py"]), patch("uvicorn.run") as run:
            phoenix_server.main()
        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")
        self.assertFalse(run.call_args.kwargs["proxy_headers"])


if __name__ == "__main__":
    unittest.main()
