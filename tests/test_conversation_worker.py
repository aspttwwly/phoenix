import json
import tempfile
import unittest
from pathlib import Path

from collaboration.conversation_store import ConversationStore
from collaboration.worker import ConversationWorker
from runners.base import RunnerResult


class ConversationWorkerTests(unittest.TestCase):
    def setUp(self):
        self.source = Path(__file__).resolve().parents[1]
        temporary_root = self.source / ".model_committee_backups/p2_test_tmp"
        temporary_root.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=temporary_root)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = ConversationStore(self.root)
        self.sequence = 0
        project = self.store.create_project({"name": "Worker fixture"}, **self.write())["data"]["project"]
        goal = self.store.create_goal_revision(project["project_id"], {"content": {
            "objective": "Discuss a synthetic fixture only.", "success_criteria": ["Keep role context separate."],
            "constraints": ["No tool execution."],
        }}, expected_version=project["version"], **self.write())["data"]
        project = self.store.decide_revision("goal", goal["goal_revision"]["goal_revision_id"], "approve",
                                            expected_version=goal["project"]["version"], **self.write())["data"]["project"]
        self.task_id = self.store.create_task(project["project_id"], {"title": "Conversation fixture"}, **self.write())["data"]["task"]["task_id"]
        self.profile = {
            "profile_id": "fixture", "runner": "fixture", "model": "fixture-model", "provider": "fixture-provider",
            "roles": ["planner", "acceptor"], "capabilities": {"read_only": "supported"},
            "fingerprint": "f" * 64, "enabled": True,
        }
        snapshot = {key: value for key, value in self.profile.items() if key != "enabled"}
        self.session = self.store.create_agent_session(self.task_id, "planner", snapshot,
                                                       expected_version=self.version(), **self.write())["data"]["session"]

    def write(self):
        self.sequence += 1
        return {"actor": "local_owner", "idempotency_key": f"fixture-{self.sequence}"}

    def version(self):
        return self.store.get_task(self.task_id)["version"]

    def enqueue(self, text):
        return self.store.enqueue_message(self.task_id, self.session["session_id"], text,
                                          expected_version=self.version(), **self.write())["data"]["job"]

    def worker(self, factory):
        return ConversationWorker(self.store, self.source, runner_factory=factory,
                                  profile_loader=lambda _: [self.profile])

    def test_queued_second_turn_obtains_first_response_and_exact_native_session(self):
        first, second = self.enqueue("Remember the fixture code MAPLE."), self.enqueue("What was my fixture code?")
        requests = []

        class Runner:
            def run(inner_self, request, emit, cancelled):
                requests.append(request)
                self.assertFalse(cancelled())
                self.assertTrue(request.work_dir.is_relative_to(self.root))
                self.assertNotEqual(request.work_dir, self.source)
                emit({"type": "run.started"})
                return RunnerResult("completed", text="MAPLE", native_session_id="fixture-native",
                                    actual_model="fixture-model", provider="fixture-provider")

        worker = self.worker(lambda *_: Runner())
        self.assertTrue(worker.run_once())
        self.assertTrue(worker.run_once())
        self.assertFalse(worker.run_once())
        self.assertIsNone(requests[0].native_session_id)
        self.assertEqual(requests[1].native_session_id, "fixture-native")
        self.assertIn({"role": "assistant", "content": "MAPLE"}, requests[1].messages)
        self.assertEqual(self.store.get_conversation_job(first["job_id"])["status"], "completed")
        self.assertEqual(self.store.get_conversation_job(second["job_id"])["status"], "completed")
        task = self.store.get_task(self.task_id)
        self.assertEqual(task["status"], "planning")
        self.assertEqual(task["engineering_result"], "unverified")
        self.assertFalse(task["release_authorized"])

    def test_lost_external_result_stays_unknown_and_is_never_automatically_replayed(self):
        job = self.enqueue("One bounded synthetic discussion.")
        calls = []

        class BrokenRunner:
            def run(inner_self, request, emit, cancelled):
                calls.append(request.run_id)
                raise ConnectionError("Synthetic lost result.")

        worker = self.worker(lambda *_: BrokenRunner())
        self.assertTrue(worker.run_once())
        interrupted = self.store.get_conversation_job(job["job_id"])
        self.assertEqual(interrupted["status"], "dispatch_unknown")
        self.assertIsNone(interrupted["executed"])
        self.store = ConversationStore(self.root)
        self.store.recover_interrupted()
        self.assertFalse(self.worker(lambda *_: BrokenRunner()).run_once())
        self.assertEqual(len(calls), 1)
        budget = self.store.get_conversation(self.task_id)["budget"]
        self.assertEqual(budget["runs_used"], 1)
        self.assertGreater(budget["reserved_seconds"], 0)

    def test_profile_change_after_queue_fails_before_external_dispatch(self):
        job = self.enqueue("Use the approved discussion profile.")
        self.profile["fingerprint"] = "e" * 64
        called = []
        self.worker(lambda *_: called.append(True)).run_once()
        result = self.store.get_conversation_job(job["job_id"])
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["executed"])
        self.assertEqual(called, [])

    def test_cancel_race_at_dispatch_boundary_never_calls_runner(self):
        job = self.enqueue("This queued request will be cancelled.")
        original = self.store.mark_dispatched
        calls = []

        def cancel_before_dispatch(job_id, process_info=None):
            self.store.cancel_job(job_id, expected_version=self.version(), **self.write())
            return original(job_id, process_info)

        self.store.mark_dispatched = cancel_before_dispatch

        class Runner:
            def run(inner_self, *args):
                calls.append(True)
                return RunnerResult("completed", text="Must never be reached.")

        self.worker(lambda *_: Runner()).run_once()
        result = self.store.get_conversation_job(job["job_id"])
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(result["executed"])
        self.assertEqual(calls, [])

    def test_split_output_is_not_persisted_before_whole_response_redaction(self):
        job = self.enqueue("Exercise output redaction with fake credentials.")

        class Runner:
            def run(inner_self, request, emit, cancelled):
                emit({"type": "assistant_delta", "text": "Authorization: Bearer split-"})
                emit({"type": "assistant_delta", "text": "fixture-secret"})
                return RunnerResult("completed", text="Authorization: Bearer split-fixture-secret")

        self.worker(lambda *_: Runner()).run_once()
        result = self.store.get_conversation_job(job["job_id"])
        self.assertEqual(result["status"], "completed")
        with self.store._connection() as connection:
            stored = "\n".join(connection.iterdump())
        self.assertNotIn("split-fixture-secret", stored)
        self.assertNotIn("fixture-secret", stored)
        self.assertIn("[REDACTED]", json.dumps(self.store.get_conversation(self.task_id)))


if __name__ == "__main__":
    unittest.main()
