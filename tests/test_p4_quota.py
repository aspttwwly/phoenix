"""Owned-loopback quota failures; never contacts a provider or consumes quota."""

import dataclasses
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from collaboration.conversation_store import ConversationStore
from collaboration.worker import ConversationWorker
from runners.api import ApiChatRunner
from runners.base import RunnerRequest

SOURCE = Path(__file__).resolve().parents[1]
FIXTURE_KEY = "p4-owned-loopback-fixture-not-an-account-key"
PRIVATE_DETAIL = "fixture-quota-error-body-must-never-be-persisted"


class QuotaServer:
    def __init__(self):
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(size))
                owner.requests.append({"path": self.path, "model": payload.get("model"),
                                       "fixture_auth": self.headers.get("Authorization") == "Bearer " + FIXTURE_KEY})
                body = json.dumps({"error": {"type": "insufficient_quota", "code": "insufficient_quota",
                                  "message": PRIVATE_DETAIL + ": Bearer " + FIXTURE_KEY}}).encode()
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Retry-After", "0")  # A header is not authorization to retry.
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = None

    def __enter__(self):
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}/v1"


class P4QuotaTests(unittest.TestCase):
    def setUp(self):
        parent = SOURCE / ".model_committee_backups/p4_quota_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sequence = 0

    def write(self):
        self.sequence += 1
        return {"actor": "local_owner", "idempotency_key": f"quota-fixture-{self.sequence}"}

    @staticmethod
    def profile(server):
        return {"profile_id": "p4-quota-fixture", "runner": "api_chat", "model": "fixture-model",
                "provider": "fixture-provider", "roles": ["planner"], "enabled": True,
                "base_url": server.url, "fingerprint": "f" * 64,
                "capabilities": {"read_only": "supported"},
                "credential_ref": {"kind": "environment", "name": "PHOENIX_P4_QUOTA_FIXTURE_KEY"}}

    def test_http_429_insufficient_quota_is_one_request_generic_and_not_a_completion(self):
        with QuotaServer() as server, patch.dict(os.environ, {"PHOENIX_P4_QUOTA_FIXTURE_KEY": FIXTURE_KEY}):
            profile = self.profile(server)
            request = RunnerRequest(run_id="run_quota", task_id="task_quota", session_id="session_quota",
                                    role="planner", profile=profile, native_session_id=None,
                                    prompt="Synthetic discussion only", messages=[{"role": "user", "content": "Synthetic"}],
                                    work_dir=self.root / "collaboration_data/agent_workspaces/session_quota",
                                    timeout_seconds=5, data_root=self.root)
            events = []
            result = ApiChatRunner(profile, self.root).run(request, events.append, lambda: False)
            self.assertEqual(len(server.requests), 1)
            self.assertTrue(server.requests[0]["fixture_auth"])
            self.assertEqual(server.requests[0]["path"], "/v1/chat/completions")
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.text, "")
            self.assertIsNone(result.usage)
            self.assertIn("额度不足", result.error)
            self.assertIn("未自动重试", result.error)
            output = json.dumps({"result": dataclasses.asdict(result), "events": events}, ensure_ascii=False)
            for value in [FIXTURE_KEY, PRIVATE_DETAIL, server.url]:
                self.assertNotIn(value, output)

    def test_worker_persists_quota_failure_and_cumulative_budget_without_replay_after_restart(self):
        store = ConversationStore(self.root)
        project = store.create_project({"name": "Quota failure drill"}, **self.write())["data"]["project"]
        goal = store.create_goal_revision(project["project_id"], {"content": {
            "objective": "Exercise a local HTTP quota rejection", "success_criteria": ["No automatic retry"],
            "constraints": ["Owned loopback fixture only"]}}, expected_version=project["version"], **self.write())["data"]
        project = store.decide_revision("goal", goal["goal_revision"]["goal_revision_id"], "approve",
                                      expected_version=goal["project"]["version"], **self.write())["data"]["project"]
        task = store.create_task(project["project_id"], {"title": "Local quota response"}, **self.write())["data"]["task"]
        with QuotaServer() as server, patch.dict(os.environ, {"PHOENIX_P4_QUOTA_FIXTURE_KEY": FIXTURE_KEY}):
            profile = self.profile(server)
            snapshot = {key: profile[key] for key in ("profile_id", "runner", "model", "provider", "roles", "capabilities", "fingerprint")}
            session = store.create_agent_session(task["task_id"], "planner", snapshot,
                        expected_version=task["version"], **self.write())["data"]["session"]
            version = store.get_task(task["task_id"])["version"]
            job = store.enqueue_message(task["task_id"], session["session_id"], "One bounded fixture request.",
                        expected_version=version, **self.write())["data"]["job"]
            def factory(active_profile, source_root):
                return ApiChatRunner(active_profile, source_root)
            worker = ConversationWorker(store, SOURCE, runner_factory=factory, profile_loader=lambda _: [profile])
            self.assertTrue(worker.run_once())
            failed = store.get_conversation_job(job["job_id"])
            self.assertEqual(failed["status"], "failed")
            self.assertIn("额度不足", failed["run"]["error"])
            self.assertEqual(len(server.requests), 1)
            before = store.get_conversation(task["task_id"])
            self.assertEqual(before["budget"]["runs_used"], 1)
            self.assertEqual(before["budget"]["remaining_runs"], 19)
            self.assertGreater(before["budget"]["seconds_used"], 0)
            self.assertLess(before["budget"]["remaining_seconds"], before["budget"]["max_total_seconds"])
            reopened = ConversationStore(self.root)
            reopened.recover_interrupted()
            restarted = ConversationWorker(reopened, SOURCE, runner_factory=factory, profile_loader=lambda _: [profile])
            self.assertFalse(restarted.run_once())
            after = reopened.get_conversation(task["task_id"])
            self.assertEqual(before["budget"], after["budget"])
            self.assertEqual(len(after["jobs"]), 1)
            self.assertEqual(len(after["runs"]), 1)
            self.assertEqual(len(server.requests), 1)
            with reopened._connection() as connection:
                saved = "\n".join(connection.iterdump())
            for private in [FIXTURE_KEY, PRIVATE_DETAIL]:
                self.assertNotIn(private, saved)
            self.assertEqual(reopened.get_task(task["task_id"])["engineering_result"], "unverified")


if __name__ == "__main__":
    unittest.main()
