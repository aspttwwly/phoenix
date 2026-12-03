import json
import os
import sqlite3
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

WEB_AVAILABLE = find_spec("fastapi") is not None and find_spec("httpx") is not None
if WEB_AVAILABLE:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from web.api.routers import collaboration as routes


@unittest.skipUnless(WEB_AVAILABLE, "optional FastAPI/httpx dependencies are not installed")
class CollaborationApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.key_patch = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)
        self.root_patch = patch.object(routes, "get_project_root", return_value=self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.app = FastAPI()
        self.app.include_router(routes.router, prefix="/api/collaboration")
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        session = self.client.get("/api/collaboration/session")
        self.assertEqual(session.status_code, 200, session.text)
        self.csrf = session.json()["csrf_token"]
        self.counter = 0

    def _post(self, path, body, *, key=None, expected_status=200):
        self.counter += 1
        response = self.client.post(
            "/api/collaboration" + path,
            json=body,
            headers={"X-Phoenix-CSRF": self.csrf, "Idempotency-Key": key or f"fixture-{self.counter}"},
        )
        self.assertEqual(response.status_code, expected_status, response.text)
        return response.json()

    def _get(self, path):
        response = self.client.get("/api/collaboration" + path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _approved_project(self):
        project = self._post("/projects", {"name": "Fixture project"})["data"]["project"]
        goal = self._post(
            f"/projects/{project['project_id']}/goals",
            {
                "expected_version": project["version"],
                "content": {
                    "objective": "Keep an inspectable manual research record.",
                    "success_criteria": ["Retain requirements and evidence."],
                    "constraints": ["No model execution."],
                },
            },
        )["data"]
        return self._post(
            "/approvals",
            {
                "subject_type": "goal",
                "revision_id": goal["goal_revision"]["goal_revision_id"],
                "decision": "approve",
                "expected_version": goal["project"]["version"],
            },
        )["data"]["project"]

    def _ready_task(self):
        project = self._approved_project()
        task = self._post("/tasks", {"project_id": project["project_id"], "title": "Inspect the manual loop"})[
            "data"
        ]["task"]
        plan = self._post(
            f"/tasks/{task['task_id']}/plans",
            {
                "expected_version": task["version"],
                "content": {
                    "objective": "Record implementation, review, and rework evidence.",
                    "allowed_paths": ["fixture.py"],
                    "forbidden_paths": ["secrets/"],
                    "acceptance_criteria": ["Reports retain their unverified source."],
                    "steps": ["Import manual reports."],
                },
            },
        )["data"]
        return self._post(
            "/approvals",
            {
                "subject_type": "plan",
                "revision_id": plan["plan_revision"]["plan_revision_id"],
                "decision": "approve",
                "expected_version": plan["task"]["version"],
            },
        )["data"]["task"]

    def _action(self, task, action, **fields):
        return self._post(
            f"/tasks/{task['task_id']}/actions",
            {"expected_version": task["version"], "action": action, **fields},
        )["data"]["task"]

    def _report(self, task, kind, **fields):
        return self._post(
            f"/tasks/{task['task_id']}/reports/import",
            {"expected_version": task["version"], "kind": kind, "text": f"Manual {kind} report.", **fields},
        )["data"]

    def test_empty_board_has_explicit_manual_only_capability(self):
        board = self._get("/board")
        self.assertEqual(board["projects"], [])
        self.assertIsNone(board["current_project"])
        self.assertEqual(board["tasks"], [])
        self.assertEqual(board["inbox"], [])
        self.assertIs(board["execution_available"], False)

    def test_actor_and_nested_authority_fields_cannot_be_supplied_by_client(self):
        self._post("/projects", {"name": "Fixture", "actor": "forged-owner"}, expected_status=422)
        project = self._post("/projects", {"name": "Fixture"})["data"]["project"]
        self._post(
            f"/projects/{project['project_id']}/goals",
            {
                "expected_version": project["version"],
                "content": {"objective": "Fixture", "success_criteria": ["Fixture"], "approved_by": "forged"},
            },
            expected_status=422,
        )
        task = self._ready_task()
        self._post(
            f"/tasks/{task['task_id']}/messages",
            {"expected_version": True, "role": "planner", "text": "A boolean is not a task version."},
            expected_status=422,
        )
        self._post(
            f"/tasks/{task['task_id']}/reports/import",
            {
                "expected_version": task["version"],
                "kind": "implementation",
                "text": "Untrusted claim.",
                "verification_status": "verified",
            },
            expected_status=422,
        )

    def test_idempotent_replay_and_conflicting_key_have_distinct_results(self):
        body = {"name": "One project"}
        first = self._post("/projects", body, key="same-project-key")
        replay = self._post("/projects", body, key="same-project-key")
        self.assertFalse(first["replayed"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(first["event_seq"], replay["event_seq"])
        self.assertEqual(first["data"], replay["data"])
        conflict = self._post("/projects", {"name": "Other project"}, key="same-project-key", expected_status=409)
        self.assertEqual(conflict["detail"]["code"], "idempotency_conflict")
        self.assertEqual(len(self._get("/projects")), 1)

    def test_version_conflict_does_not_override_current_goal(self):
        project = self._approved_project()
        conflict = self._post(
            f"/projects/{project['project_id']}/goals",
            {
                "expected_version": project["version"] - 1,
                "content": {"objective": "Stale change", "success_criteria": ["Must not override"]},
            },
            expected_status=409,
        )
        self.assertEqual(conflict["detail"]["code"], "version_conflict")
        current = self._get(f"/projects/{project['project_id']}")
        self.assertEqual(current["approved_goal"], project["approved_goal"])

    def test_rejected_goal_proposal_preserves_approved_goal(self):
        project = self._approved_project()
        proposal = self._post(
            f"/projects/{project['project_id']}/goals",
            {
                "expected_version": project["version"],
                "content": {"objective": "Proposed replacement", "success_criteria": ["Would change the task"]},
            },
        )["data"]
        decided = self._post(
            "/approvals",
            {
                "subject_type": "goal",
                "revision_id": proposal["goal_revision"]["goal_revision_id"],
                "decision": "reject",
                "reason": "Keep the current objective.",
                "expected_version": proposal["project"]["version"],
            },
        )["data"]
        self.assertEqual(decided["project"]["approved_goal"], project["approved_goal"])
        self.assertEqual(decided["goal_revision"]["decision"], "rejected")

    def test_message_is_persistent_but_not_dispatched_and_actor_comes_from_service(self):
        task = self._ready_task()
        result = self._post(
            f"/tasks/{task['task_id']}/messages",
            {"expected_version": task["version"], "role": "implementer", "text": "Discuss the open question."},
        )["data"]
        self.assertEqual(result["message"]["status"], "recorded")
        self.assertEqual(result["message"]["delivery_status"], "not_dispatched")
        self.assertIs(result["message"]["executed"], False)
        detail = self._get(f"/tasks/{task['task_id']}")
        self.assertEqual(detail["messages"][0]["message_id"], result["message"]["message_id"])
        events = self._get(f"/tasks/{task['task_id']}/events")
        self.assertTrue(events["events"])
        self.assertEqual({event["actor"] for event in events["events"]}, {"local_owner"})
        after = self._get(f"/tasks/{task['task_id']}/events?after_seq={events['next_seq']}")
        self.assertEqual(after["events"], [])
        self.assertNotIn(self.csrf, json.dumps(detail) + json.dumps(events))

    def test_manual_rework_and_archive_never_claim_engineering_acceptance(self):
        task = self._action(self._ready_task(), "begin_manual_work")
        task_id = task["task_id"]
        implementation = self._report(task, "implementation", source="Imported implementation notes")
        task = self._action(implementation["task"], "submit_for_review")
        review = self._report(task, "review", declared_verdict="rework")
        self.assertEqual(review["report"]["subject_report_id"], implementation["report"]["report_id"])
        task = self._action(review["task"], "request_rework", reason="Clarify the missing check.")
        self.assertEqual(task["rework_count"], 1)
        implementation = self._report(
            task,
            "implementation",
            artifacts=[{"label": "Imported log reference", "reference": "fixture-log.txt", "sha256": "a" * 64}],
        )
        task = self._action(implementation["task"], "submit_for_review")
        review = self._report(task, "review", declared_verdict="pass")
        task = self._action(review["task"], "submit_for_acceptance")
        acceptance = self._report(task, "acceptance", declared_verdict="pass")
        denied = self._post(
            f"/tasks/{task_id}/actions",
            {"expected_version": acceptance["task"]["version"], "action": "engineering_accept"},
            expected_status=409,
        )
        self.assertTrue(denied["detail"]["code"])
        task = self._action(acceptance["task"], "archive", completion_kind="manual_record")
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["engineering_result"], "unverified")
        self.assertIs(task["release_authorized"], False)
        detail = self._get(f"/tasks/{task_id}")
        for report in detail["reports"]:
            self.assertEqual(report["verification_status"], "unverified")
            self.assertIs(report["executed"], False)
        self.assertTrue(detail["jobs"])
        self.assertTrue(detail["runs"])
        self.assertIs(detail["execution_available"], False)
        recorded_job = self._get(f"/jobs/{detail['jobs'][0]['job_id']}")
        self.assertIs(recorded_job["executed"], False)

    def test_handoff_exports_the_current_manual_record_without_authorizing_execution(self):
        task = self._ready_task()
        result = self._post(
            f"/tasks/{task['task_id']}/messages",
            {"expected_version": task["version"], "role": "reviewer", "text": "Keep this question in the handoff."},
        )["data"]
        handoff = self._get(f"/tasks/{task['task_id']}/handoff")
        self.assertEqual(handoff["task_id"], task["task_id"])
        self.assertEqual(handoff["task_version"], result["task"]["version"])
        self.assertIs(handoff["authoritative"], False)
        self.assertEqual(handoff["source"], "collaboration_sqlite")
        self.assertEqual(handoff["workflow_mode"], "manual")
        self.assertIn(task["task_id"], handoff["markdown"])
        self.assertIn("Keep this question in the handoff.", handoff["markdown"])
        self.assertEqual(len(handoff["snapshot_sha256"]), 64)
        self.assertNotIn(self.csrf, json.dumps(handoff))

    def test_inbox_can_be_promoted_without_dispatching_work(self):
        project = self._approved_project()
        item = self._post("/inbox", {"text": "Keep a possible follow-up."})["data"]["inbox_item"]
        promoted = self._post(
            f"/inbox/{item['inbox_id']}/promote",
            {"project_id": project["project_id"], "expected_version": item["version"]},
        )["data"]
        self.assertEqual(promoted["inbox_item"]["promoted_task_id"], promoted["task"]["task_id"])
        self.assertEqual(promoted["inbox_item"]["status"], "promoted")
        self.assertIs(promoted["task"]["execution_available"], False)

    def test_missing_records_and_storage_errors_are_explicit(self):
        response = self.client.get("/api/collaboration/tasks/task_missing")
        self.assertEqual(response.status_code, 404)
        with patch("collaboration.engineering_store.EngineeringStore", side_effect=sqlite3.OperationalError("private-storage-path")):
            response = self.client.get("/api/collaboration/board")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "storage_unavailable")
        self.assertNotIn("private-storage-path", response.text)

    def test_write_requires_both_csrf_session_and_idempotency_header(self):
        response = self.client.post("/api/collaboration/projects", json={"name": "No CSRF"})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            "/api/collaboration/projects", json={"name": "No key"}, headers={"X-Phoenix-CSRF": self.csrf}
        )
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
