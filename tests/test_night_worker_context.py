"""Production discussion-process wiring, using independent store connections."""

import json
import unittest
from unittest.mock import patch

import test_engineering_store as domain_fixtures
import test_p5_model_context as pilot_fixtures
import test_pilot_registry as source_fixtures

from collaboration import worker as worker_module
from collaboration.domain import CollaborationError
from collaboration.engineering_model_jobs import EngineeringModelJobs
from collaboration.engineering_store import EngineeringStore
from collaboration.worker import ConversationWorker
from collaboration.worker_runtime import process_identity
from runners.base import RunnerResult
from scripts.p5_prepare_pilot import ROOT


class NightWorkerContextTests(unittest.TestCase):
    setUp = pilot_fixtures.PilotModelContextTests.setUp
    proposal_job = pilot_fixtures.PilotModelContextTests.proposal_job

    def production_store(self):
        captured = {}

        class CaptureStartup:
            def __init__(inner, store, source_root):
                captured.update(store=store, source_root=source_root)

            def request_stop(inner, *_args):
                pass

            def run(inner, *, once=False):
                self.assertTrue(once)
                return 0

        with patch.object(worker_module, "ConversationWorker", CaptureStartup), patch.object(
            worker_module.signal, "signal"
        ), patch("sys.argv", ["conversation-worker", "--root", str(self.root), "--source-root", str(ROOT), "--once"]):
            with self.assertRaises(SystemExit) as ended:
                worker_module.main()
        self.assertEqual(ended.exception.code, 0)
        self.assertIsInstance(captured["store"], EngineeringStore)
        self.assertIsNot(captured["store"], self.store)
        self.assertEqual(captured["store"].project_root, self.store.project_root)
        return captured["store"]

    def test_production_cli_store_delivers_complete_engineering_packet_without_applying(self):
        store = self.production_store()
        job, profile = self.proposal_job()
        requests = []
        replacement = source_fixtures.corrected_source(self.original)
        raw = json.dumps({"schema": "phoenix_engineering_proposal_v1", "base_delivery_id": self.delivery["delivery_id"],
                          "base_tree_hash": self.delivery["tree_hash"], "replacement_source": replacement,
                          "summary": "Explicit offline wiring fixture, not supplier output", "linked_finding_ids": []})

        class RecordedRunner:
            def run(inner, request, emit, cancelled):
                requests.append(request)
                self.assertFalse(cancelled())
                self.assertGreater(len(request.prompt), 48_000)
                self.assertIn(self.original, json.loads(request.messages[-1]["content"].split("\nBEGIN_EVIDENCE_JSON\n", 1)[1].rsplit("\nEND_EVIDENCE_JSON", 1)[0])["files"].values())
                emit({"type": "run.started", "actual_model": profile["model"], "provider": profile["provider"]})
                return RunnerResult("completed", text=raw, actual_model=profile["model"], provider=profile["provider"], exit_code=0)

        worker = ConversationWorker(store, ROOT, runner_factory=lambda *_args: RecordedRunner(),
                                    profile_loader=lambda _root: [{**profile, "enabled": True}])

        def emit(event):
            self.store.append_engineering_event(job["job_id"], event)
            if event.get("type") == "conversation.child_queued":
                self.assertTrue(worker.run_once())

        with patch("runners.profiles.load_profiles", return_value=[{**profile, "enabled": True}]):
            result = EngineeringModelJobs(self.store, ROOT, timeout_seconds=2).execute(job, emit=emit)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertEqual(len(requests), 1)
        finished = self.store.finish_engineering_job(job["job_id"], result)
        self.assertEqual(finished["status"], "succeeded", finished)
        state = self.store.get_engineering(self.task_id)
        self.assertEqual(state["proposals"][0]["status"], "pending")
        self.assertEqual(state["current_delivery_id"], self.delivery["delivery_id"])
        self.assertEqual((self.manager._record(self.workspace)[0] / self.code_path).read_text(encoding="utf-8"), self.original)

    def test_independent_production_store_keeps_ordinary_and_forged_messages_bounded(self):
        store = self.production_store()
        profile = domain_fixtures.EngineeringStoreTests.profile()
        for index, actor in enumerate(("local_owner", "engineering-worker:ejob_absent")):
            session = store.create_agent_session(self.task_id, ("planner", "reviewer")[index], profile,
                expected_version=store.get_task(self.task_id)["version"], actor="local_owner", idempotency_key=f"night-session-{index}")["data"]["session"]
            child = store.enqueue_message(self.task_id, session["session_id"], "bounded data\n" * 5000,
                expected_version=store.get_task(self.task_id)["version"], actor=actor, idempotency_key=f"night-message-{index}")["data"]["job"]
            with self.assertRaises(CollaborationError) as failed:
                store.build_work_package(child["job_id"])
            self.assertEqual(failed.exception.code, "context_too_large")

    def test_independent_store_requires_the_running_parents_actual_lease(self):
        store = self.production_store()
        parent, profile = self.proposal_job()
        session = store.create_agent_session(self.task_id, "implementer", profile,
            expected_version=store.get_task(self.task_id)["version"], actor="local_owner", idempotency_key="night-real-parent-session")["data"]["session"]
        child = store.enqueue_message(self.task_id, session["session_id"], "bounded packet\n" * 4000,
            expected_version=store.get_task(self.task_id)["version"], actor="engineering-worker:" + parent["job_id"], idempotency_key="night-real-parent-child")["data"]["job"]
        with self.assertRaises(CollaborationError) as failed:
            store.build_work_package(child["job_id"])
        self.assertEqual(failed.exception.code, "context_too_large")
        lease = self.store.acquire_lease(self.task_id, parent["job_id"], "engineering_model", process_identity())
        try:
            package = store.build_work_package(child["job_id"])
            self.assertGreater(len(package["prompt"]), 48_000)
            self.assertEqual(package["execution_scope"], "discussion_only")
            self.assertEqual(package["messages"][-1]["content"], ("bounded packet\n" * 4000).strip())
        finally:
            self.store.release_lease(lease, confirmed_stopped=True)


if __name__ == "__main__":
    unittest.main()
