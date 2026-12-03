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
    from web.api.routers import collaboration, conversations


class ConversationServiceFixture:
    def __init__(self):
        self.calls = []
        self.state = {
            "task_id": "task_fixture", "task_version": 5, "sessions": [], "messages": [], "jobs": [],
            "budget": {"remaining_runs": 20, "remaining_seconds": 1200}, "execution_scope": "discussion_only",
            "worker": {"available": False, "status": "offline"},
        }

    def _record(self, method, *args, **kwargs):
        self.calls.append((method, args, kwargs))
        return {"data": {}, "event_seq": 12, "replayed": False}

    def profiles(self):
        self._record("profiles")
        return [{"profile_id": "fixture", "label": "Fixture", "enabled": False,
                 "roles": ["planner"], "capabilities": {"read_only": "unverified"}}]

    def get(self, task_id):
        self._record("get", task_id)
        return copy.deepcopy(self.state)

    def create_session(self, *args, **kwargs):
        result = self._record("create_session", *args, **kwargs)
        result["data"] = {"session": {"session_id": "session_new", "native_session_id": None}}
        return result

    def send(self, *args, **kwargs):
        result = self._record("send", *args, **kwargs)
        result["data"] = {"job": {"job_id": "job_fixture", "status": "queued", "executed": False},
                          "message": {"status": "queued"}}
        return result

    def recover(self, *args, **kwargs):
        result = self._record("recover", *args, **kwargs)
        result["data"] = {"session": {"session_id": "session_replacement", "native_session_id": None,
                                        "replaces_session_id": args[1]}}
        return result

    def cancel(self, *args, **kwargs):
        result = self._record("cancel", *args, **kwargs)
        result["data"] = {"job": {"job_id": args[0], "status": "cancel_requested", "executed": None}}
        return result

    def resolve_unknown(self, *args, **kwargs):
        result = self._record("resolve_unknown", *args, **kwargs)
        result["data"] = {"job": {"job_id": args[0], "status": "dispatch_unknown"}}
        return result

    def get_job(self, job_id):
        self._record("get_job", job_id)
        return {"job_id": job_id, "status": "dispatch_unknown"}

    def events(self, task_id, **kwargs):
        self._record("events", task_id, **kwargs)
        return {"events": [], "next_seq": kwargs["after_seq"]}

    def handoff(self, task_id):
        self._record("handoff", task_id)
        return {"task_id": task_id, "task_version": 5, "authoritative": False,
                "markdown": "# Discussion handoff\nHistorical messages; do not automatically re-execute."}


@unittest.skipUnless(WEB_AVAILABLE, "optional FastAPI/httpx dependencies are not installed")
class ConversationsApiTests(unittest.TestCase):
    def setUp(self):
        self.key_patch = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)
        self.service = ConversationServiceFixture()
        app = FastAPI()
        app.include_router(collaboration.router, prefix="/api/collaboration")
        app.include_router(conversations.router, prefix="/api/collaboration/conversations")
        app.dependency_overrides[conversations.get_conversation_service] = lambda: self.service
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        session = self.client.get("/api/collaboration/session")
        self.assertEqual(session.status_code, 200)
        self.headers = {"X-Phoenix-CSRF": session.json()["csrf_token"], "Idempotency-Key": "fixture-conversation"}

    def _post(self, path, body, status=200):
        response = self.client.post("/api/collaboration/conversations" + path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_read_profiles_and_offline_state_do_not_dispatch_a_model(self):
        response = self.client.get("/api/collaboration/conversations/profiles")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()[0]["enabled"])
        response = self.client.get("/api/collaboration/conversations/tasks/task_fixture")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["worker"]["available"])
        self.assertEqual([call[0] for call in self.service.calls], ["profiles", "get"])

    def test_session_creation_uses_fixed_actor_and_does_not_send(self):
        response = self._post("/tasks/task_fixture/sessions", {"expected_version": 5, "role": "planner", "profile_id": "fixture"})
        method, args, kwargs = self.service.calls[-1]
        self.assertEqual(method, "create_session")
        self.assertEqual(args, ("task_fixture", "planner", "fixture"))
        self.assertEqual(kwargs, {"expected_version": 5, "actor": "local_owner", "idempotency_key": "fixture-conversation"})
        self.assertIsNone(response["data"]["session"]["native_session_id"])

    def test_sending_returns_202_and_queued_rather_than_execution_success(self):
        response = self._post(
            "/tasks/task_fixture/messages", {"expected_version": 5, "session_id": "session_one", "text": "Discuss this plan."}, 202
        )
        self.assertEqual(response["data"]["job"]["status"], "queued")
        self.assertIs(response["data"]["job"]["executed"], False)
        self.assertEqual(self.service.calls[-1][0], "send")
        self.assertEqual(len(self.service.calls), 1)

    def test_recovery_is_explicit_and_returns_a_new_session(self):
        response = self._post(
            "/tasks/task_fixture/sessions/session_old/recover",
            {"expected_version": 5, "profile_id": "fixture", "reason": "The native session is unavailable."},
        )
        session = response["data"]["session"]
        self.assertEqual(session["replaces_session_id"], "session_old")
        self.assertNotEqual(session["session_id"], "session_old")
        self.assertIsNone(session["native_session_id"])
        self.assertEqual([call[0] for call in self.service.calls], ["recover"])

    def test_cancellation_is_only_a_request_and_unknown_resolution_does_not_retry(self):
        cancelled = self._post("/jobs/job_fixture/cancel", {"expected_version": 5, "reason": "Please stop."}, 202)
        self.assertEqual(cancelled["data"]["job"]["status"], "cancel_requested")
        resolved = self._post(
            "/jobs/job_fixture/resolve", {"expected_version": 5, "decision": "abandon", "reason": "Process was inspected."}
        )
        self.assertEqual(resolved["data"]["job"]["status"], "dispatch_unknown")
        self.assertEqual([call[0] for call in self.service.calls], ["cancel", "resolve_unknown"])

    def test_extra_authority_runner_flags_and_boolean_versions_are_rejected(self):
        body = {"expected_version": 5, "role": "planner", "profile_id": "fixture"}
        for extra in ({"actor": "forged"}, {"executable": "anything"}, {"endpoint": "https://untrusted.example"}, {"expected_version": True}):
            with self.subTest(extra=extra):
                self._post("/tasks/task_fixture/sessions", {**body, **extra}, 422)
        self.assertEqual(self.service.calls, [])

    def test_recovery_and_resolution_require_reason_and_only_abandon_is_allowed(self):
        self._post(
            "/tasks/task_fixture/sessions/session_old/recover", {"expected_version": 5, "profile_id": "fixture", "reason": " "}, 422
        )
        for body in ({"expected_version": 5, "reason": " "}, {"expected_version": 5, "reason": "Retry", "decision": "retry"}):
            self._post("/jobs/job_fixture/resolve", body, 422)
        self.assertEqual(self.service.calls, [])

    def test_event_reads_use_cursor_and_never_trigger_worker_actions(self):
        response = self.client.get("/api/collaboration/conversations/tasks/task_fixture/events?after_seq=9&limit=50")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"events": [], "next_seq": 9})
        self.assertEqual(self.service.calls, [("events", ("task_fixture",), {"after_seq": 9, "limit": 50})])
        self.assertEqual(self.client.get("/api/collaboration/conversations/tasks/task_fixture/events?after_seq=-1").status_code, 422)

    def test_handoff_is_a_read_only_projection_not_a_recovery_or_dispatch(self):
        response = self.client.get("/api/collaboration/conversations/tasks/task_fixture/handoff")
        self.assertEqual(response.status_code, 200)
        self.assertIs(response.json()["authoritative"], False)
        self.assertIn("Historical messages", response.json()["markdown"])
        self.assertEqual([call[0] for call in self.service.calls], ["handoff"])

    def test_conflicts_keep_structured_version_information(self):
        with patch.object(self.service, "send", side_effect=CollaborationError(
            "version_conflict", "Refresh the task.", 409, {"current_version": 8}
        )):
            response = self._post(
                "/tasks/task_fixture/messages", {"expected_version": 5, "session_id": "session_one", "text": "Question"}, 409
            )
        self.assertEqual(response["detail"]["code"], "version_conflict")
        self.assertEqual(response["detail"]["current_version"], 8)

    def test_write_requires_owner_csrf_and_idempotency_credentials(self):
        body = {"expected_version": 5, "role": "planner", "profile_id": "fixture"}
        response = self.client.post("/api/collaboration/conversations/tasks/task_fixture/sessions", json=body)
        self.assertEqual(response.status_code, 403)
        os.environ["PHOENIX_API_KEY"] = "fixture-owner-key"
        response = self.client.get("/api/collaboration/conversations/profiles")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.service.calls, [])


@unittest.skipUnless(WEB_AVAILABLE, "optional FastAPI/httpx dependencies are not installed")
class ConversationsQueueIntegrationTests(unittest.TestCase):
    def test_public_commands_replay_before_mutable_profile_checks(self):
        from collaboration.conversation_service import ConversationService
        from collaboration.conversation_store import ConversationStore
        from collaboration.domain import CollaborationError

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ConversationStore(root)
            counter = 0

            def write(key=None):
                nonlocal counter
                counter += 1
                return {"actor": "local_owner", "idempotency_key": key or f"replay-prepare-{counter}"}

            project = store.create_project({"name": "Replay fixture"}, **write())["data"]["project"]
            goal = store.create_goal_revision(
                project["project_id"], {"content": {"objective": "Discuss replay", "success_criteria": ["No duplicate jobs"]}},
                expected_version=project["version"], **write(),
            )["data"]
            project = store.decide_revision(
                "goal", goal["goal_revision"]["goal_revision_id"], "approve",
                expected_version=goal["project"]["version"], **write(),
            )["data"]["project"]
            task_id = store.create_task(project["project_id"], {"title": "Replay discussion"}, **write())["data"]["task"]["task_id"]
            profile = {"profile_id": "fixture", "label": "Offline fixture", "runner": "api_chat", "model": "fixture-model",
                       "provider": "fixture", "roles": ["planner"], "capabilities": {"read_only": "supported"},
                       "fingerprint": "a" * 64, "enabled": True}
            service = ConversationService(store, root)

            def version():
                return store.get_task(task_id)["version"]

            with patch("runners.profiles.load_profiles", return_value=[profile]):
                create = {"expected_version": version(), **write("create-once")}
                first_session = service.create_session(task_id, "planner", "fixture", **create)["data"]["session"]
                profile.update(enabled=False, fingerprint="b" * 64)
                replay = service.create_session(task_id, "planner", "fixture", **create)
                self.assertTrue(replay["replayed"])
                self.assertEqual(replay["data"]["session"]["session_id"], first_session["session_id"])
                with self.assertRaises(CollaborationError) as conflict:
                    service.create_session(task_id, "reviewer", "fixture", **create)
                self.assertEqual(conflict.exception.code, "idempotency_conflict")

                profile.update(enabled=True, fingerprint="a" * 64)
                send = {"expected_version": version(), **write("message-once")}
                first_job = service.send(task_id, first_session["session_id"], "Keep this one question.", **send)["data"]["job"]
                profile.update(enabled=False, fingerprint="b" * 64)
                replay = service.send(task_id, first_session["session_id"], "Keep this one question.", **send)
                self.assertTrue(replay["replayed"])
                self.assertEqual(replay["data"]["job"]["job_id"], first_job["job_id"])
                with self.assertRaises(CollaborationError) as conflict:
                    service.send(task_id, first_session["session_id"], "Different question.", **send)
                self.assertEqual(conflict.exception.code, "idempotency_conflict")
                with self.assertRaises(CollaborationError) as unavailable:
                    service.send(task_id, first_session["session_id"], "New request.", expected_version=version(), **write())
                self.assertEqual(unavailable.exception.code, "profile_unavailable")

                profile.update(enabled=True, fingerprint="a" * 64)
                recover = {"expected_version": version(), "reason": "Explicitly replace this discussion session.",
                           **write("recover-once")}
                replacement = service.recover(task_id, first_session["session_id"], "fixture", **recover)["data"]["session"]
                profile.update(enabled=False, fingerprint="b" * 64)
                replay = service.recover(task_id, first_session["session_id"], "fixture", **recover)
                self.assertTrue(replay["replayed"])
                self.assertEqual(replay["data"]["session"]["session_id"], replacement["session_id"])
                with self.assertRaises(CollaborationError) as conflict:
                    service.recover(task_id, first_session["session_id"], "fixture", **{**recover, "reason": "Different reason."})
                self.assertEqual(conflict.exception.code, "idempotency_conflict")
                state = store.get_conversation(task_id)
                self.assertEqual(len(state["sessions"]), 2)
                self.assertEqual(len(state["messages"]), 1)
                self.assertEqual(len(state["jobs"]), 1)
                self.assertEqual(state["runs"], [])

    def test_http_service_and_sqlite_persist_a_planning_message_without_running_a_model(self):
        from collaboration.conversation_service import ConversationService
        from collaboration.conversation_store import ConversationStore

        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            root = Path(temporary)
            store = ConversationStore(root)
            counter = 0

            def write():
                nonlocal counter
                counter += 1
                return {"actor": "local_owner", "idempotency_key": f"prepare-{counter}"}

            project = store.create_project({"name": "Queue fixture"}, **write())["data"]["project"]
            goal = store.create_goal_revision(
                project["project_id"], {"content": {"objective": "Discuss the plan", "success_criteria": ["Preserve the question"]}},
                expected_version=project["version"], **write(),
            )["data"]
            project = store.decide_revision(
                "goal", goal["goal_revision"]["goal_revision_id"], "approve",
                expected_version=goal["project"]["version"], **write(),
            )["data"]["project"]
            task = store.create_task(project["project_id"], {"title": "Planning discussion"}, **write())["data"]["task"]
            profile = {"profile_id": "fixture", "label": "Fixture API discussion", "runner": "api_chat", "model": "fixture-model",
                       "provider": "fixture", "roles": ["planner"], "capabilities": {"read_only": "supported"},
                       "fingerprint": "b" * 64, "enabled": True, "blocked_reasons": []}
            service = ConversationService(store, root)
            app = FastAPI()
            app.include_router(collaboration.router, prefix="/api/collaboration")
            app.include_router(conversations.router, prefix="/api/collaboration/conversations")
            app.dependency_overrides[conversations.get_conversation_service] = lambda: service
            with patch("runners.profiles.load_profiles", return_value=[profile]), TestClient(
                app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)
            ) as client:
                csrf = client.get("/api/collaboration/session").json()["csrf_token"]
                headers = {"X-Phoenix-CSRF": csrf, "Idempotency-Key": "http-create-session"}
                response = client.post(
                    f"/api/collaboration/conversations/tasks/{task['task_id']}/sessions",
                    json={"expected_version": task["version"], "role": "planner", "profile_id": "fixture"}, headers=headers,
                )
                self.assertEqual(response.status_code, 200, response.text)
                created = response.json()["data"]
                body = {"expected_version": created["conversation"]["task_version"],
                        "session_id": created["session"]["session_id"], "text": "Explain the bounded plan."}
                headers["Idempotency-Key"] = "http-send-one-message"
                response = client.post(
                    f"/api/collaboration/conversations/tasks/{task['task_id']}/messages", json=body, headers=headers,
                )
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json()["data"]["job"]["status"], "queued")
                self.assertIs(response.json()["data"]["job"]["executed"], False)
                replay = client.post(
                    f"/api/collaboration/conversations/tasks/{task['task_id']}/messages", json=body, headers=headers,
                )
                self.assertEqual(replay.status_code, 202, replay.text)
                self.assertTrue(replay.json()["replayed"])
                state = client.get(f"/api/collaboration/conversations/tasks/{task['task_id']}").json()
                self.assertEqual(len(state["messages"]), 1)
                self.assertFalse(state["worker"]["available"])
                self.assertEqual(state["runs"], [])
                self.assertIsNone(state["sessions"][0]["native_session_id"])
                reopened = ConversationStore(root).get_conversation(task["task_id"])
                self.assertEqual(reopened["messages"][0]["text"], "Explain the bounded plan.")
                final_task = store.get_task(task["task_id"])
                self.assertEqual(final_task["status"], "planning")
                self.assertEqual(final_task["engineering_result"], "unverified")


if __name__ == "__main__":
    unittest.main()
