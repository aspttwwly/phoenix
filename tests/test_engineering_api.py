import copy
import os
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

WEB_AVAILABLE = find_spec("fastapi") is not None and find_spec("httpx") is not None
if WEB_AVAILABLE:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from collaboration.domain import CollaborationError
    from web.api.routers import collaboration, engineering


class EngineeringServiceFixture:
    def __init__(self):
        self.calls = []
        self.state = {
            "task_id": "task_fixture", "version": 3, "state": "unprepared", "workspace": None,
            "proposals": [], "deliveries": [], "validations": [], "reviews": [], "findings": [],
            "experiments": [], "acceptances": [], "jobs": [], "allowed_actions": ["prepare_workspace"],
            "blocked_reasons": [], "engineering_result": "unverified", "research_result": "unverified",
            "release_authorized": False,
        }

    def get(self, task_id):
        self.calls.append(("get", task_id))
        return copy.deepcopy(self.state)

    def profiles(self):
        self.calls.append(("profiles",))
        return [{"profile_id": "fixture", "enabled": False, "blocked_reasons": ["fixture only"]}]

    def get_job(self, job_id):
        self.calls.append(("get_job", job_id))
        return {"job_id": job_id, "status": "dispatch_unknown"}

    def events(self, task_id, **kwargs):
        self.calls.append(("events", task_id, kwargs))
        return {"events": [], "next_seq": kwargs["after_seq"]}

    def handoff(self, task_id):
        self.calls.append(("handoff", task_id))
        return {"task_id": task_id, "authoritative": False, "markdown": "# Fixed delivery handoff"}

    def command(self, task_id, action, payload, **kwargs):
        self.calls.append(("command", task_id, action, payload, kwargs))
        return {"data": {"job": {"job_id": "job_fixture", "action": action, "status": "queued"},
                         "engineering": copy.deepcopy(self.state)}, "event_seq": 12, "replayed": False}

    def resolve_unknown(self, job_id, **kwargs):
        self.calls.append(("resolve_unknown", job_id, kwargs))
        return {"data": {"job": {"job_id": job_id, "status": "state_unknown", "resolved_at": "2026-10-27T16:00:00+08:00"},
                         "engineering": copy.deepcopy(self.state)}, "event_seq": 13, "replayed": False}


@unittest.skipUnless(WEB_AVAILABLE, "optional FastAPI/httpx dependencies are not installed")
class EngineeringApiTests(unittest.TestCase):
    def setUp(self):
        self.key_patch = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)
        self.service = EngineeringServiceFixture()
        app = FastAPI()
        app.include_router(collaboration.router, prefix="/api/collaboration")
        app.include_router(engineering.router, prefix="/api/collaboration/engineering")
        app.dependency_overrides[engineering.get_engineering_service] = lambda: self.service
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        session = self.client.get("/api/collaboration/session")
        self.assertEqual(session.status_code, 200)
        self.headers = {"X-Phoenix-CSRF": session.json()["csrf_token"], "Idempotency-Key": "engineering-fixture"}

    def post(self, action, payload, status=202, **changes):
        body = {"expected_version": 3, "action": action, "payload": payload, **changes}
        response = self.client.post("/api/collaboration/engineering/tasks/task_fixture/commands", json=body, headers=self.headers)
        self.assertEqual(response.status_code, status, response.text)
        return response

    def test_preparation_is_only_queued_and_uses_server_actor_and_engineering_version(self):
        response = self.post("prepare_workspace", {"adapter_id": "recoverable_sample_v1"})
        self.assertEqual(response.json()["data"]["job"]["status"], "queued")
        self.assertEqual(response.json()["data"]["engineering"]["engineering_result"], "unverified")
        self.assertEqual(len(self.service.calls), 1)
        self.assertEqual(self.service.calls[0], ("command", "task_fixture", "prepare_workspace",
                                               {"adapter_id": "recoverable_sample_v1"},
                                               {"expected_version": 3, "actor": "local_owner", "idempotency_key": "engineering-fixture"}))

    def test_all_engineering_actions_are_individual_strict_commands(self):
        cases = {
            "create_proposal": {"patch_text": "--- a/sample.py\n+++ b/sample.py", "base_delivery_id": "delivery_1", "source": "manual"},
            "approve_proposal": {"proposal_id": "proposal_1", "reason": "Reviewed exact patch."},
            "reject_proposal": {"proposal_id": "proposal_1", "reason": "Out of scope."},
            "apply_proposal": {"proposal_id": "proposal_1"},
            "register_experiment": {"method_id": "fixed_prices_costs_v1", "reason": "Fix method before backtest."},
            "run_tests": {"delivery_id": "delivery_1"},
            "run_backtest": {"delivery_id": "delivery_1", "experiment_id": "experiment_1"},
            "request_review": {"delivery_id": "delivery_1", "profile_id": "qwen_fixture"},
            "request_acceptance": {"delivery_id": "delivery_1", "profile_id": "codex_fixture"},
            "request_rework": {"review_id": "review_1", "reason": "Resolve the finding.", "finding_responses": [
                {"finding_id": "finding_1", "status": "fixed", "explanation": "Next proposal addresses the finding."}]},
            "rollback": {"delivery_id": "delivery_1", "reason": "Return to this registered delivery."},
            "request_model_proposal": {"profile_id": "deepseek_fixture", "instruction": "Propose one bounded fix."},
        }
        for action, payload in cases.items():
            with self.subTest(action=action):
                before = len(self.service.calls)
                self.post(action, payload)
                self.assertEqual(len(self.service.calls), before + 1)
                self.assertEqual(self.service.calls[-1][2], action)

    def test_unknown_payload_fields_and_client_authority_are_rejected_before_service(self):
        forbidden = [
            ("prepare_workspace", {"adapter_id": "recoverable_sample_v1", "work_dir": "C:/other"}),
            ("run_tests", {"delivery_id": "d1", "argv": ["powershell", "-Command", "anything"]}),
            ("request_review", {"delivery_id": "d1", "profile_id": "p1", "executable": "other.exe"}),
            ("request_acceptance", {"delivery_id": "d1", "profile_id": "p1", "trusted": True}),
            ("create_proposal", {"patch_text": "diff", "base_delivery_id": "d1", "approved": True}),
            ("request_rework", {"review_id": "r1", "reason": "Fix", "finding_responses": [
                {"finding_id": "f1", "status": "fixed", "explanation": "Fix", "resolved": True}]}),
        ]
        for action, payload in forbidden:
            with self.subTest(action=action, payload=payload):
                self.post(action, payload, 422)
        self.post("prepare_workspace", {"adapter_id": "recoverable_sample_v1"}, 422, actor="administrator")
        self.assertEqual(self.service.calls, [])

    def test_arbitrary_adapter_method_agent_mode_and_legacy_acceptance_stay_closed(self):
        self.post("prepare_workspace", {"adapter_id": "external_project"}, 422)
        self.post("register_experiment", {"method_id": "new-parameters", "reason": "Change"}, 422)
        self.post("agent_workspace", {}, 422)
        self.post("engineering_accept", {}, 422)
        self.assertEqual(self.service.calls, [])

    def test_missing_binding_empty_reasons_and_boolean_versions_do_not_queue(self):
        self.post("run_tests", {}, 422)
        self.post("run_backtest", {"delivery_id": "d1"}, 422)
        self.post("approve_proposal", {"proposal_id": "p1", "reason": "  "}, 422)
        self.post("request_model_proposal", {"profile_id": "p1", "instruction": ""}, 422)
        self.post("prepare_workspace", {"adapter_id": "recoverable_sample_v1"}, 422, expected_version=True)
        self.assertEqual(self.service.calls, [])

    def test_reads_only_observe_and_events_bound_the_cursor(self):
        base = "/api/collaboration/engineering"
        for path in ["/profiles", "/tasks/task_fixture", "/jobs/job_fixture", "/tasks/task_fixture/handoff", "/tasks/task_fixture/events?after_seq=7&limit=20"]:
            response = self.client.get(base + path)
            self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(all(call[0] != "command" for call in self.service.calls))
        self.assertEqual(self.service.calls[-1], ("events", "task_fixture", {"after_seq": 7, "limit": 20}))
        for query in ["after_seq=-1", "limit=501", "limit=0"]:
            self.assertEqual(self.client.get(base + "/tasks/task_fixture/events?" + query).status_code, 422)

    def test_writes_require_csrf_and_idempotency_key(self):
        url = "/api/collaboration/engineering/tasks/task_fixture/commands"
        body = {"expected_version": 0, "action": "prepare_workspace", "payload": {"adapter_id": "recoverable_sample_v1"}}
        self.assertEqual(self.client.post(url, json=body).status_code, 403)
        self.assertEqual(self.client.post(url, json=body, headers={"X-Phoenix-CSRF": self.headers["X-Phoenix-CSRF"]}).status_code, 422)
        self.assertEqual(self.service.calls, [])

    def test_configured_key_cannot_fall_back_to_loopback_owner(self):
        with patch.dict(os.environ, {"PHOENIX_API_KEY": "fixture-key"}):
            response = self.client.get("/api/collaboration/engineering/tasks/task_fixture")
            self.assertEqual(response.status_code, 401)
        self.assertEqual(self.service.calls, [])

    def test_domain_conflicts_keep_current_version_and_do_not_auto_execute(self):
        with patch.object(self.service, "command", side_effect=CollaborationError(
            "version_conflict", "Refresh engineering state.", 409, {"current_version": 9, "blocked_reasons": ["Delivery changed"]}
        )):
            response = self.post("run_tests", {"delivery_id": "d1"}, 409)
        self.assertEqual(response.json()["detail"]["current_version"], 9)
        self.assertEqual(self.service.calls, [])

    def test_unknown_resolution_only_requests_server_checks_with_reason_and_version(self):
        url = "/api/collaboration/engineering/jobs/job_fixture/resolve"
        response = self.client.post(url, json={"expected_version": 3, "reason": "Inspect the recorded managed processes."}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.service.calls, [("resolve_unknown", "job_fixture", {
            "expected_version": 3, "reason": "Inspect the recorded managed processes.",
            "actor": "local_owner", "idempotency_key": "engineering-fixture",
        })])
        self.assertEqual(response.json()["data"]["job"]["status"], "state_unknown")
        self.assertEqual(response.json()["data"]["engineering"]["engineering_result"], "unverified")

    def test_unknown_resolution_rejects_client_process_proof_and_missing_auth(self):
        url = "/api/collaboration/engineering/jobs/job_fixture/resolve"
        body = {"expected_version": 3, "reason": "Inspect this job."}
        self.assertEqual(self.client.post(url, json=body).status_code, 403)
        for changes in [{"verified_stopped": True}, {"pid": 1234}, {"decision": "retry"}, {"actor": "owner"},
                        {"reason": "  "}, {"expected_version": True}]:
            with self.subTest(changes=changes):
                response = self.client.post(url, json={**body, **changes}, headers=self.headers)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.service.calls, [])

    def test_unknown_resolution_cannot_bypass_a_queued_or_live_child(self):
        with patch.object(self.service, "resolve_unknown", side_effect=CollaborationError(
            "process_check_required", "The child is still queued or alive; retain the unknown outcome.", 409
        )):
            response = self.client.post("/api/collaboration/engineering/jobs/job_fixture/resolve", json={
                "expected_version": 3, "reason": "Request a real server check."
            }, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "process_check_required")
        self.assertEqual(self.service.calls, [])


@unittest.skipUnless(WEB_AVAILABLE, "optional FastAPI/httpx dependencies are not installed")
class EngineeringQueueIntegrationTests(unittest.TestCase):
    def test_actual_service_persists_one_preparation_without_executing_or_creating_workspace(self):
        from collaboration.engineering_service import EngineeringService
        from collaboration.engineering_store import EngineeringStore

        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            root = Path(temporary)
            store = EngineeringStore(root)
            sequence = 0

            def write():
                nonlocal sequence
                sequence += 1
                return {"actor": "local_owner", "idempotency_key": f"prepare-api-{sequence}"}

            project = store.create_project({"name": "Engineering API fixture"}, **write())["data"]["project"]
            goal = store.create_goal_revision(project["project_id"], {"content": {
                "objective": "Check persistent queue only.", "success_criteria": ["Do not run a worker."]
            }}, expected_version=project["version"], **write())["data"]
            project = store.decide_revision("goal", goal["goal_revision"]["goal_revision_id"], "approve",
                                            expected_version=goal["project"]["version"], **write())["data"]["project"]
            task = store.create_task(project["project_id"], {"title": "Queued preparation only"}, **write())["data"]["task"]
            plan = store.create_plan_revision(task["task_id"], {"content": {
                "objective": "Use the registered isolated sample.", "allowed_paths": ["strategy.py"],
                "acceptance_criteria": ["Retain fixed-delivery evidence."],
            }}, expected_version=task["version"], **write())["data"]
            task = store.decide_revision("plan", plan["plan_revision"]["plan_revision_id"], "approve",
                                         expected_version=plan["task"]["version"], **write())["data"]["task"]
            service = EngineeringService(store, root)
            app = FastAPI()
            app.include_router(collaboration.router, prefix="/api/collaboration")
            app.include_router(engineering.router, prefix="/api/collaboration/engineering")
            app.dependency_overrides[engineering.get_engineering_service] = lambda: service
            with patch.object(service, "profiles", return_value=[]), TestClient(
                app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)
            ) as client:
                csrf = client.get("/api/collaboration/session").json()["csrf_token"]
                headers = {"X-Phoenix-CSRF": csrf, "Idempotency-Key": "one-preparation"}
                url = f"/api/collaboration/engineering/tasks/{task['task_id']}"
                initial = client.get(url).json()
                self.assertEqual(initial["version"], 0)
                self.assertEqual(initial["task_version"], task["version"])
                body = {"expected_version": initial["version"], "action": "prepare_workspace",
                        "payload": {"adapter_id": "recoverable_sample_v1"}}
                response = client.post(url + "/commands", json=body, headers=headers)
                self.assertEqual(response.status_code, 202, response.text)
                first_job = response.json()["data"]["job"]
                self.assertEqual(first_job["status"], "queued")
                self.assertIs(first_job["executed"], False)
                replay = client.post(url + "/commands", json=body, headers=headers)
                self.assertEqual(replay.status_code, 202, replay.text)
                self.assertTrue(replay.json()["replayed"])
                self.assertEqual(replay.json()["data"]["job"]["job_id"], first_job["job_id"])
                conflict = client.post(url + "/commands", json=body, headers={**headers, "Idempotency-Key": "new-key-old-version"})
                self.assertEqual(conflict.status_code, 409, conflict.text)
                self.assertEqual(conflict.json()["detail"]["code"], "version_conflict")
                reopened = EngineeringStore(root).get_engineering(task["task_id"])
                self.assertEqual(len(reopened["jobs"]), 1)
                self.assertEqual(reopened["deliveries"], [])
                self.assertEqual(reopened["runs"], [])
                self.assertIsNone(reopened["workspace"])
                self.assertEqual(reopened["engineering_result"], "unverified")
                self.assertIs(reopened["release_authorized"], False)
                self.assertEqual(store.get_task(task["task_id"])["version"], task["version"])


if __name__ == "__main__":
    unittest.main()
