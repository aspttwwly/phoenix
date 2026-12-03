"""Engineering/P2 bridge regressions with SQLite and an in-process fake runner only."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import test_engineering_store as store_fixtures

from collaboration.conversation_service import ConversationService
from collaboration.domain import CollaborationError
from collaboration.engineering_model_jobs import EngineeringModelJobs, child_process_checks, find_engineering_child
from collaboration.engineering_service import EngineeringService
from collaboration.worker import ConversationWorker
from collaboration.worker_runtime import process_identity
from runners.base import RunnerResult
from runners.process import run_process


class ReadOnlyFixtureWorkspace:
    """The workspace/command executor has separate real filesystem tests."""

    def __init__(self, store, delivery):
        self.store, self.delivery = store, delivery

    def verify_delivery(self, workspace, delivery):
        if delivery["delivery_bundle_hash"] != self.delivery["delivery_bundle_hash"]:
            raise AssertionError("The bridge substituted a different delivery.")
        if not Path(workspace["root"]).is_relative_to(self.store.root):
            raise AssertionError("Fixture workspace escaped its local data root.")
        return {"fixture_only": True}

    def build_delivery_context(self, workspace, delivery):
        self.verify_delivery(workspace, delivery)
        return {
            "delivery_id": delivery["delivery_id"],
            "delivery_bundle_hash": delivery["delivery_bundle_hash"],
            "files": {"strategy.py": (Path(workspace["root"]) / "strategy.py").read_text(encoding="utf-8")},
        }

    def verify_artifacts(self, artifacts):
        for artifact in artifacts:
            self.store._artifact(artifact)
        return True


class EngineeringModelJobsTests(unittest.TestCase):
    def setUp(self):
        # Compose the domain's synthetic evidence builder; do not inherit and rerun its test suite.
        self.fixture = store_fixtures.EngineeringStoreTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store = self.fixture.store
        self.task_id = self.fixture.task["task_id"]
        self.source = Path(__file__).resolve().parents[1]
        self.delivery = self.fixture.prepare()
        self.validation = self.fixture.validation(self.delivery)
        self.profile = {**self.fixture.profile(), "enabled": True}
        self.profile_patch = patch("runners.profiles.load_profiles", return_value=[self.profile])
        self.profile_patch.start()
        self.addCleanup(self.profile_patch.stop)
        self.requests = []
        self.bridge = EngineeringModelJobs(self.store, self.source, timeout_seconds=0.1)
        self.bridge.workspace = ReadOnlyFixtureWorkspace(self.store, self.delivery)
        self.service = EngineeringService(self.store, self.source)

    def task_version(self):
        return self.store.get_task(self.task_id)["version"]

    def session(self):
        return self.store.create_agent_session(
            self.task_id,
            "reviewer",
            self.fixture.profile(),
            expected_version=self.task_version(),
            **self.fixture.write(),
        )["data"]["session"]

    def review_job(self):
        self.fixture.command(
            "request_review",
            {"delivery_id": self.delivery["delivery_id"], "profile_id": self.profile["profile_id"]},
            server_context={"profile_snapshot": self.fixture.profile()},
        )
        return self.fixture.claim()

    def review_text(self):
        return json.dumps(
            {
                "schema": "phoenix_engineering_review_v1",
                "delivery_bundle_hash": self.delivery["delivery_bundle_hash"],
                "verdict": "rework",
                "summary": "The synthetic strategy still needs a bounded fix.",
                "findings": [
                    {
                        "finding_id": "model_fixture_finding",
                        "severity": "major",
                        "title": "Lag prices",
                        "path": "strategy.py",
                        "description": "Check the required lagged-price behavior.",
                        "expected_change": "Fix positions only.",
                        "evidence_refs": [self.validation["validation_id"]],
                    }
                ],
                "resolved_finding_ids": [],
                "evidence_refs": [self.validation["validation_id"]],
            }
        )

    def fake_worker(self, actual_model=None):
        outer = self

        class FakeRunner:
            def run(self, request, emit, cancelled):
                outer.requests.append(request)
                outer.assertFalse(cancelled())
                outer.assertEqual(request.role, "reviewer")
                outer.assertIn(outer.delivery["delivery_bundle_hash"], request.prompt)
                emit(
                    {
                        "type": "run.started",
                        "actual_model": actual_model or outer.profile["model"],
                        "provider": outer.profile["provider"],
                    }
                )
                return RunnerResult(
                    "completed",
                    text=outer.review_text(),
                    actual_model=actual_model or outer.profile["model"],
                    provider=outer.profile["provider"],
                    exit_code=0,
                )

        return ConversationWorker(
            self.store,
            self.source,
            runner_factory=lambda *_args: FakeRunner(),
            profile_loader=lambda _root: [self.profile],
        )

    def emit_and_run_child(self, job, worker):
        def emit(event):
            self.store.append_engineering_event(job["job_id"], event)
            if event.get("type") == "conversation.child_queued":
                self.assertTrue(worker.run_once())

        return emit

    def crashed_attachment(self):
        job = self.review_job()

        def crash_between_enqueue_and_attach(event):
            if event.get("type") == "conversation.child_queued":
                raise OSError("Fixture crash after P2 enqueue committed, before parent attachment.")
            self.store.append_engineering_event(job["job_id"], event)

        outcome = self.bridge.execute(job, emit=crash_between_enqueue_and_attach)
        self.assertEqual(outcome["status"], "state_unknown", outcome)
        self.store.finish_engineering_job(job["job_id"], outcome)
        return self.store.get_engineering_job(job["job_id"])

    def test_committed_child_receipt_closes_the_enqueue_attachment_crash_gap(self):
        job = self.crashed_attachment()
        self.assertFalse(job.get("conversation_job_id"))
        child = find_engineering_child(self.store, job)
        self.assertEqual(child["status"], "queued")
        self.assertEqual(len(self.store.get_conversation(self.task_id)["jobs"]), 1)
        self.assertIsNone(self.store.claim_engineering_job("new-worker"))
        self.assertEqual(self.requests, [])
        with patch("collaboration.engineering_service.worker_status", return_value={"available": False}):
            with self.assertRaises(CollaborationError) as error:
                self.service.resolve_unknown(
                    job["job_id"],
                    expected_version=self.fixture.snapshot()["version"],
                    reason="Inspect child before takeover.",
                    **self.fixture.write(),
                )
        self.assertEqual(error.exception.code, "child_not_stopped")
        self.assertFalse(self.store.get_engineering_job(job["job_id"]).get("resolved_at"))

    def test_queued_claimed_running_child_cannot_be_released_by_a_boolean_assertion(self):
        job = self.crashed_attachment()
        child = find_engineering_child(self.store, job)
        with self.assertRaises(TypeError):
            self.service.resolve_unknown(
                job["job_id"],
                expected_version=self.fixture.snapshot()["version"],
                reason="A client cannot assert process proof.",
                verified_stopped=True,
                **self.fixture.write(),
            )
        with (
            patch("collaboration.engineering_service.worker_status", return_value={"available": False}),
            patch("collaboration.worker_runtime.process_identity", return_value={"pid": 0, "start_token": None}),
        ):
            for stage in ("queued", "claimed", "running"):
                if stage == "claimed":
                    self.assertEqual(self.store.claim_next("fake-child-worker")["job_id"], child["job_id"])
                elif stage == "running":
                    self.store.mark_dispatched(child["job_id"])
                    self.store.append_runner_event(child["job_id"], {"type": "run.started"})
                with self.subTest(stage=stage), self.assertRaises(CollaborationError) as error:
                    self.service.resolve_unknown(
                        job["job_id"],
                        expected_version=self.fixture.snapshot()["version"],
                        reason="Request a real check.",
                        **self.fixture.write(),
                    )
                self.assertEqual(error.exception.code, "child_not_stopped")
        self.assertFalse(self.store.get_engineering_job(job["job_id"]).get("resolved_at"))

    def test_resolved_unknown_command_replays_before_changing_server_process_checks(self):
        job = self.crashed_attachment()
        self.assertTrue(self.fake_worker().run_once())
        arguments = {
            "expected_version": self.fixture.snapshot()["version"],
            "reason": "The completed advisory child is now checked.",
            **self.fixture.write("resolve-once"),
        }
        with patch("collaboration.engineering_service.worker_status", return_value={"available": False}):
            first = self.service.resolve_unknown(job["job_id"], **arguments)
        self.assertTrue(first["data"]["job"]["resolved_at"])
        with (
            patch(
                "collaboration.engineering_service.worker_status",
                side_effect=AssertionError("Do not repeat current-state checks."),
            ),
            patch(
                "collaboration.worker_runtime.process_identity",
                side_effect=AssertionError("Do not inspect a reused process for a committed request."),
            ),
        ):
            replay = self.service.resolve_unknown(job["job_id"], **arguments)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["data"]["job"]["job_id"], first["data"]["job"]["job_id"])
        self.assertEqual(len(self.store.get_conversation(self.task_id)["jobs"]), 1)

    def test_manually_resolved_child_with_a_real_live_recorded_pid_still_blocks_takeover(self):
        identity = process_identity()
        if not identity.get("start_token"):
            self.skipTest("This host cannot verify the current process identity.")
        job = self.crashed_attachment()
        child = find_engineering_child(self.store, job)
        self.store.claim_next("fixture-native-child")
        self.store.mark_dispatched(child["job_id"])
        self.store.append_runner_event(
            child["job_id"],
            {
                "type": "process_started",
                "pid": os.getpid(),
                "start_token": identity["start_token"],
            },
        )
        self.store.finish_job(
            child["job_id"],
            {"status": "dispatch_unknown", "executed": None, "error": "Fixture native result was lost."},
            0.1,
        )
        self.store.resolve_unknown(
            child["job_id"],
            reason="Manual P2 abandonment does not prove that a process stopped.",
            expected_version=self.task_version(),
            **self.fixture.write(),
        )
        sealed_child = self.store.get_conversation_job(child["job_id"])
        self.assertEqual(sealed_child["status"], "dispatch_unknown")
        self.assertTrue(sealed_child["resolved_at"])
        self.assertIs(sealed_child["active"], False)
        with patch("collaboration.engineering_service.worker_status", return_value={"available": False}):
            with self.assertRaises(CollaborationError) as error:
                self.service.resolve_unknown(
                    job["job_id"],
                    expected_version=self.fixture.snapshot()["version"],
                    reason="The server must still inspect the actual native process.",
                    **self.fixture.write(),
                )
        self.assertEqual(error.exception.code, "child_process_alive")
        self.assertFalse(self.store.get_engineering_job(job["job_id"]).get("resolved_at"))
        self.assertIsNone(self.store.claim_engineering_job("no-takeover"))

    def test_dead_native_parent_without_tree_stop_proof_does_not_release_unknown_job(self):
        job = self.crashed_attachment()
        child = find_engineering_child(self.store, job)
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", "pass"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        process.wait(timeout=5)
        self.assertIsNone(process_identity(process.pid).get("start_token"))
        self.store.claim_next("legacy-fixture-child")
        self.store.mark_dispatched(child["job_id"])
        self.store.append_runner_event(child["job_id"], {"type": "process_started", "pid": process.pid})
        self.store.finish_job(
            child["job_id"], {"status": "dispatch_unknown", "error": "Legacy result has no persisted tree proof."}, 0.1
        )
        self.store.resolve_unknown(
            child["job_id"],
            reason="Human acknowledgement does not prove descendant termination.",
            expected_version=self.task_version(),
            **self.fixture.write(),
        )
        checks = child_process_checks(self.store, self.store.get_conversation_job(child["job_id"]))
        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0]["stopped"])
        with patch("collaboration.engineering_service.worker_status", return_value={"available": False}):
            with self.assertRaises(CollaborationError) as error:
                self.service.resolve_unknown(
                    job["job_id"],
                    expected_version=self.fixture.snapshot()["version"],
                    reason="The main PID died, but the tree is not verified.",
                    **self.fixture.write(),
                )
        self.assertEqual(error.exception.status_code, 409)
        self.assertFalse(self.store.get_engineering_job(job["job_id"]).get("resolved_at"))

    def test_real_persisted_tree_stop_proof_allows_explicit_unknown_reconciliation_without_replay(self):
        job = self.crashed_attachment()

        class LocalProcessRunner:
            def run(self, request, emit, cancelled):
                outcome = run_process(
                    [sys.executable, "-B", "-u", "-c", "print('local-proof-only',flush=True)"],
                    os.environ.copy(),
                    request,
                    "fixture",
                    lambda _line: True,
                    emit,
                    cancelled,
                )
                if outcome["status"] != "exited":
                    raise AssertionError(outcome)
                return RunnerResult(
                    "dispatch_unknown", error="Fixture response was lost after the local tree stopped.", exit_code=0
                )

        worker = ConversationWorker(
            self.store,
            self.source,
            runner_factory=lambda *_args: LocalProcessRunner(),
            profile_loader=lambda _root: [self.profile],
        )
        self.assertTrue(worker.run_once())
        child = find_engineering_child(self.store, job)
        self.assertEqual(child["status"], "dispatch_unknown")
        self.store.resolve_unknown(
            child["job_id"],
            reason="Explicitly abandon the unknown response after local checks.",
            expected_version=self.task_version(),
            **self.fixture.write(),
        )
        checks = child_process_checks(self.store, self.store.get_conversation_job(child["job_id"]))
        self.assertEqual(len(checks), 1)
        self.assertTrue(checks[0]["stopped"])
        self.assertTrue(checks[0]["tree_stop_proof"])
        self.assertFalse(checks[0]["kill_on_owner_exit_proof"])
        with patch("collaboration.engineering_service.worker_status", return_value={"available": False}):
            result = self.service.resolve_unknown(
                job["job_id"],
                expected_version=self.fixture.snapshot()["version"],
                reason="Reconcile using the persisted stopped-tree evidence.",
                **self.fixture.write(),
            )
        self.assertTrue(result["data"]["job"]["resolved_at"])
        self.assertEqual(result["data"]["job"]["status"], "state_unknown")
        self.assertEqual(result["data"]["engineering"]["engineering_result"], "unverified")
        self.assertEqual(len(self.store.get_conversation(self.task_id)["jobs"]), 1)
        self.assertIsNone(self.store.claim_engineering_job("no-automatic-replay"))

    def test_blocked_role_session_is_rejected_before_creating_any_engineering_child(self):
        session = self.session()
        service = ConversationService(self.store, self.source)
        service.send(
            self.task_id,
            session["session_id"],
            "Prior synthetic role discussion.",
            expected_version=self.task_version(),
            **self.fixture.write(),
        )
        self.assertTrue(self.fake_worker(actual_model="different-model").run_once())
        before = self.store.get_conversation(self.task_id)
        self.assertEqual(before["sessions"][0]["state"], "blocked")
        job = self.review_job()
        outcome = self.bridge.execute(job, emit=lambda event: self.store.append_engineering_event(job["job_id"], event))
        self.assertEqual(outcome["status"], "blocked", outcome)
        self.assertTrue(outcome["tree_stopped"])
        self.assertIsNone(find_engineering_child(self.store, job))
        self.assertEqual(len(self.store.get_conversation(self.task_id)["jobs"]), len(before["jobs"]))

    def test_replaced_session_is_never_used_in_place_of_the_current_active_role_session(self):
        old = self.session()
        current = self.store.create_agent_session(
            self.task_id,
            "reviewer",
            self.fixture.profile(),
            replace_session_id=old["session_id"],
            reason="Explicit fixture replacement.",
            expected_version=self.task_version(),
            **self.fixture.write(),
        )["data"]["session"]
        job = self.review_job()
        outcome = self.bridge.execute(job, emit=self.emit_and_run_child(job, self.fake_worker()))
        self.assertEqual(outcome["status"], "succeeded", outcome)
        child = find_engineering_child(self.store, job)
        self.assertEqual(child["session_id"], current["session_id"])
        self.assertNotEqual(child["session_id"], old["session_id"])
        self.assertEqual(self.requests[0].session_id, current["session_id"])

    def test_request_review_dispatches_only_its_advisory_child_and_never_chains_other_stages(self):
        job = self.review_job()
        actions_before = [item["action"] for item in self.fixture.snapshot()["jobs"]]
        outcome = self.bridge.execute(job, emit=self.emit_and_run_child(job, self.fake_worker()))
        self.assertEqual(outcome["status"], "succeeded", outcome)
        result = self.store.finish_engineering_job(job["job_id"], outcome)
        self.assertEqual(result["status"], "succeeded", result)
        state = self.fixture.snapshot()
        self.assertEqual([item["action"] for item in state["jobs"]], actions_before)
        self.assertIsNone(self.store.claim_engineering_job("next-worker"))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(state["reviews"]), 1)
        self.assertEqual(state["reviews"][0]["verdict"], "rework")
        self.assertEqual(state["proposals"], [])
        self.assertEqual(state["acceptances"], [])
        self.assertEqual(state["engineering_result"], "unverified")
        self.assertIs(state["release_authorized"], False)

    def test_an_api_child_with_a_completed_response_but_wrong_model_blocks_instead_of_passing(self):
        job = self.review_job()
        outcome = self.bridge.execute(
            job, emit=self.emit_and_run_child(job, self.fake_worker(actual_model="different-model"))
        )
        child = find_engineering_child(self.store, job)
        self.assertEqual(child["status"], "blocked")
        self.assertIs(child["active"], False)
        self.assertIsNotNone(child["run"]["finished_at"])
        self.assertEqual(child["run"]["exit_code"], 0)
        self.assertEqual(outcome["status"], "blocked", outcome)
        self.assertTrue(outcome["tree_stopped"])
        self.assertNotIn("review", outcome)


if __name__ == "__main__":
    unittest.main()
