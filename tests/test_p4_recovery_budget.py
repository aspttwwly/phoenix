"""P4 task budgets and fail-closed process reconciliation; no provider calls."""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import test_conversation_store as conversation_fixtures
import test_engineering_store as engineering_fixtures

from collaboration.conversation_service import ConversationService
from collaboration.domain import CollaborationError, canonical_json
from collaboration.engineering_budget import read_budget
from collaboration.engineering_model_jobs import child_process_checks
from collaboration.engineering_store import EngineeringStore
from collaboration.engineering_worker import EngineeringWorker
from collaboration.worker_runtime import process_identity, recorded_process_check


class EngineeringBudgetTests(unittest.TestCase):
    def setUp(self):
        self.fixture = engineering_fixtures.EngineeringStoreTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store, self.root = self.fixture.store, self.fixture.root
        self.task_id = self.fixture.task["task_id"]

    def budget(self):
        return self.store.get_engineering(self.task_id)["budget"]

    def limits(self, **changes):
        with self.store._connection() as connection:
            budget = read_budget(connection, self.task_id, persist=True)
            budget.update(changes)
            connection.execute("UPDATE engineering_budgets SET data_json=? WHERE task_id=?", (canonical_json(budget), self.task_id))

    def prepare_job(self):
        self.fixture.command("prepare_workspace")
        return self.fixture.claim()

    def finish_failed(self, job, elapsed=1.25):
        self.fixture.release(job)
        return self.store.finish_engineering_job(job["job_id"], {
            "status": "failed", "executed": False, "tree_stopped": True, "artifacts": [],
            "elapsed_seconds": elapsed,
        })

    def test_reads_do_not_initialize_or_reset_budget_records(self):
        self.assertEqual(self.budget()["runs_used"], 0)
        self.assertEqual(self.budget()["remaining_seconds"], 3600)
        with self.store._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM engineering_budgets").fetchone()[0], 0)

    def test_claim_reserves_before_execution_and_restart_never_replays(self):
        job = self.prepare_job()
        self.assertEqual(job["timeout_seconds"], 360)
        self.assertEqual(self.budget()["runs_used"], 1)
        self.assertEqual(self.budget()["reserved_seconds"], 360)
        restarted = EngineeringStore(self.root)
        self.assertEqual(restarted.get_engineering(self.task_id)["budget"], self.budget())
        restarted.recover_engineering_jobs()
        self.assertIsNone(restarted.claim_engineering_job("new-worker"))
        self.assertEqual(restarted.get_engineering_job(job["job_id"])["status"], "state_unknown")
        self.assertEqual(restarted.get_engineering(self.task_id)["budget"]["reserved_seconds"], 360)

    def test_known_terminal_measurement_is_counted_once(self):
        job = self.prepare_job()
        self.finish_failed(job, 12.5)
        self.assertEqual(self.budget()["runs_used"], 1)
        self.assertEqual(self.budget()["reserved_seconds"], 0)
        self.assertEqual(self.budget()["seconds_used"], 12.5)
        self.store.finish_engineering_job(job["job_id"], {
            "status": "failed", "executed": False, "tree_stopped": True, "artifacts": [], "elapsed_seconds": 90,
        })
        self.assertEqual(self.budget()["seconds_used"], 12.5)

    def test_missing_or_nonfinite_measurement_does_not_invent_a_refund(self):
        for elapsed in (None, float("nan"), float("inf"), -1, True):
            with self.subTest(elapsed=elapsed):
                # The accounting helper rejects fabricated measurements even
                # though public transport normally excludes NaN/Infinity.
                from collaboration.engineering_budget import settle_stage
                with self.store._connection() as connection:
                    connection.execute("DELETE FROM engineering_budgets")
                    from collaboration.engineering_budget import reserve_stage
                    reservation = reserve_stage(connection, self.task_id, "run_tests")
                    job = {"task_id": self.task_id, **reservation}
                    settle_stage(connection, job, {"elapsed_seconds": elapsed}, known_terminal=True)
                    self.assertEqual(read_budget(connection, self.task_id)["reserved_seconds"], 360)
                    self.assertEqual(read_budget(connection, self.task_id)["seconds_used"], 0)

    def test_manual_unknown_resolution_does_not_refund_or_reset(self):
        job = self.prepare_job()
        self.store.recover_engineering_jobs()
        self.store.resolve_unknown_job(job["job_id"], {"verified_stopped": True, "checked_processes": []},
            "Inspect and abandon this particular attempt", expected_version=self.fixture.snapshot()["version"], **self.fixture.write())
        after = EngineeringStore(self.root).get_engineering(self.task_id)["budget"]
        self.assertEqual(after["runs_used"], 1)
        self.assertEqual(after["reserved_seconds"], 360)
        self.assertEqual(after["seconds_used"], 0)
        self.assertEqual(self.store.get_engineering_job(job["job_id"])["status"], "state_unknown")

    def test_historical_runs_are_backfilled_instead_of_granting_fresh_budget(self):
        job = self.prepare_job()
        self.finish_failed(job, 17.75)
        with self.store._connection() as connection:
            connection.execute("DELETE FROM engineering_budgets")
        historical = EngineeringStore(self.root).get_engineering(self.task_id)["budget"]
        self.assertEqual(historical["runs_used"], 1)
        self.assertEqual(historical["seconds_used"], 17.75)
        self.assertTrue(historical["legacy_usage_backfilled"])

    def test_historical_unknown_even_after_abandonment_retains_full_reservation(self):
        job = self.prepare_job()
        self.store.recover_engineering_jobs()
        self.store.resolve_unknown_job(job["job_id"], {"verified_stopped": True, "checked_processes": []},
            "Do not refund an abandoned unknown attempt", expected_version=self.fixture.snapshot()["version"], **self.fixture.write())
        with self.store._connection() as connection:
            connection.execute("DELETE FROM engineering_budgets")
        historical = EngineeringStore(self.root).get_engineering(self.task_id)["budget"]
        self.assertEqual(historical["runs_used"], 1)
        self.assertEqual(historical["reserved_seconds"], 360)
        self.assertEqual(historical["remaining_seconds"], 3240)

    def test_attempt_limit_survives_reopen_and_closes_execution_actions(self):
        self.limits(max_runs=1)
        job = self.prepare_job()
        self.finish_failed(job)
        self.assertTrue(self.budget()["exhausted"])
        self.assertNotIn("prepare_workspace", self.fixture.snapshot()["allowed_actions"])
        self.fixture.command("prepare_workspace")
        restarted = EngineeringStore(self.root)
        self.assertIsNone(restarted.claim_engineering_job("after-restart"))
        self.assertEqual(restarted.get_engineering(self.task_id)["jobs"][-1]["reason"], "engineering_budget_exhausted")
        self.assertEqual(restarted.get_engineering(self.task_id)["budget"]["runs_used"], 1)

    def test_fractional_time_budget_never_starts_zero_timeout_job(self):
        self.limits(max_total_seconds=3, seconds_used=.5)
        job = self.prepare_job()
        self.assertEqual(job["timeout_seconds"], 2)
        self.finish_failed(job, 2.25)
        self.assertEqual(self.budget()["remaining_seconds"], .25)
        self.fixture.command("prepare_workspace")
        self.assertIsNone(self.fixture.claim())
        self.assertEqual(self.budget()["runs_used"], 1)

    def test_only_one_explicit_rollback_can_use_separate_recovery_allowance(self):
        original = self.fixture.prepare()
        self.fixture.changed_delivery(original)
        self.limits(max_runs=self.budget()["runs_used"])
        self.assertIn("rollback", self.fixture.snapshot()["allowed_actions"])
        self.fixture.command("rollback", {"delivery_id": original["delivery_id"], "reason": "Owner chooses a known backup"})
        job = self.fixture.claim()
        self.assertTrue(job["recovery_exempt"])
        self.assertEqual(job["timeout_seconds"], 360)
        self.finish_failed(job, .25)
        self.assertEqual(self.budget()["remaining_recovery_runs"], 0)
        self.assertEqual(self.budget()["recovery_seconds_used"], .25)
        self.assertNotIn("rollback", self.fixture.snapshot()["allowed_actions"])
        self.fixture.command("rollback", {"delivery_id": original["delivery_id"], "reason": "No second recovery allowance"})
        self.assertIsNone(EngineeringStore(self.root).claim_engineering_job("restart"))

    def test_claim_event_failure_rolls_back_budget_and_job_atomically(self):
        self.fixture.command("prepare_workspace")
        with patch.object(self.store, "_engineering_event", side_effect=RuntimeError("Cannot preserve intent")):
            with self.assertRaises(RuntimeError):
                self.fixture.claim()
        self.assertEqual(self.budget()["runs_used"], 0)
        self.assertEqual(self.fixture.snapshot()["jobs"][0]["status"], "queued")
        self.assertIsNotNone(self.fixture.claim())

    def test_malformed_budget_closes_execution_instead_of_resetting(self):
        with self.store._connection() as connection:
            connection.execute("INSERT INTO engineering_budgets VALUES(?,?)", (self.task_id, '{"runs_used":0}'))
        with self.assertRaises(CollaborationError) as failure:
            self.budget()
        self.assertEqual(failure.exception.code, "engineering_budget_invalid")

    def test_quarantined_restored_copy_cannot_claim_a_preexisting_queue(self):
        self.fixture.command("prepare_workspace")
        marker = self.root / "collaboration_data/recovery_state.json"
        marker.write_text(json.dumps({"schema": "phoenix_recovery_quarantine_v1", "restored_root": str(self.root),
            "manifest_sha256": "0" * 64, "state": "quarantined"}), encoding="utf-8")
        with self.assertRaises(CollaborationError) as failure:
            self.fixture.claim()
        self.assertEqual(failure.exception.code, "recovery_quarantined")
        self.assertEqual(self.fixture.snapshot()["jobs"][0]["status"], "queued")
        self.assertEqual(self.budget()["runs_used"], 0)

    def test_worker_measures_time_and_uses_the_reserved_stage_deadline(self):
        self.limits(per_run_seconds=1)
        self.fixture.command("prepare_workspace")
        worker = EngineeringWorker(self.store, Path(__file__).resolve().parents[1])
        def execute(job, *, emit, cancelled):
            self.assertEqual(job["timeout_seconds"], 1)
            self.assertFalse(cancelled())
            self.assertTrue(cancelled())
            return {"status": "blocked", "executed": False, "tree_stopped": True, "artifacts": []}
        with patch("collaboration.engineering_worker.time.monotonic", side_effect=[0, 0, 2, 2]), \
             patch("collaboration.engineering_executor.EngineeringExecutor") as executor:
            executor.return_value.execute.side_effect = execute
            self.assertTrue(worker.run_once())
        budget = self.budget()
        self.assertEqual(budget["runs_used"], 1)
        self.assertEqual(budget["reserved_seconds"], 0)
        self.assertEqual(budget["seconds_used"], 2)
        self.assertEqual(len(self.fixture.snapshot()["jobs"]), 1)


class ProcessReconciliationTests(unittest.TestCase):
    def test_unreadable_or_missing_identity_is_not_evidence_of_process_exit(self):
        recorded = {"pid": 123, "start_token": "10"}
        for observed in ({"pid": 123, "start_token": None, "exists": None}, {"pid": 123, "start_token": None, "exists": True}, {}):
            self.assertFalse(recorded_process_check(recorded, observed)["stopped"])
        self.assertFalse(recorded_process_check({"pid": "123"}, {})["stopped"])
        self.assertFalse(recorded_process_check({"pid": 123, "start_token": "[REDACTED]"}, {"pid": 123, "exists": True, "start_token": "11"})["stopped"])
        self.assertTrue(recorded_process_check({"pid": 123, "start_token": "[REDACTED]", "process_created_at": "10"}, {"pid": 123, "exists": True, "start_token": "11"})["stopped"])
        self.assertFalse(recorded_process_check(recorded, {"pid": 124, "exists": False, "start_token": None})["stopped"])
        with patch("collaboration.worker_runtime.process_identity", return_value={"pid": 123, "start_token": None, "exists": None}):
            self.assertEqual(EngineeringStore._live_processes([recorded]), [recorded])

    def test_positive_absence_and_proven_pid_reuse_are_distinct_from_unknown(self):
        recorded = {"pid": 123, "start_token": "10"}
        self.assertTrue(recorded_process_check(recorded, {"pid": 123, "exists": False, "start_token": None})["stopped"])
        self.assertTrue(recorded_process_check(recorded, {"pid": 123, "exists": True, "start_token": "11"})["stopped"])
        self.assertFalse(recorded_process_check({"pid": 123}, {"pid": 123, "exists": True, "start_token": "11"})["stopped"])
        own = process_identity()
        self.assertTrue(own["exists"])
        self.assertFalse(recorded_process_check(own)["stopped"])


class DiscussionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = conversation_fixtures.ConversationStoreTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store, self.root = self.fixture.store, self.fixture.root
        self.task_id = self.fixture.task["task_id"]
        self.session = self.fixture.session()
        self.service = ConversationService(self.store, Path(__file__).resolve().parents[1])

    def unknown(self, event=None):
        job = self.fixture.send(self.session)
        self.store.claim_next("fixture-worker")
        self.store.mark_dispatched(job["job_id"])
        if event:
            self.store.append_runner_event(job["job_id"], event)
        self.store.finish_job(job["job_id"], {"status": "dispatch_unknown", "error": "Lost result", "executed": None}, .1)
        return self.store.get_conversation_job(job["job_id"])

    def test_api_unknown_can_only_be_explicitly_abandoned_without_budget_refund(self):
        job = self.unknown()
        arguments = {"reason": "Inspect the interrupted API turn", "expected_version": self.fixture.version(), **self.fixture.write("p4-abandon")}
        with patch("collaboration.worker_runtime.worker_status", return_value={"available": False}):
            result = self.service.resolve_unknown(job["job_id"], **arguments)
        self.assertEqual(result["data"]["job"]["status"], "dispatch_unknown")
        self.assertTrue(result["data"]["job"]["process_check"]["verified_stopped"])
        self.assertEqual(result["data"]["conversation"]["budget"]["reserved_seconds"], 120)
        with patch("collaboration.worker_runtime.worker_status", side_effect=AssertionError("Committed reconciliation must replay first")):
            replay = self.service.resolve_unknown(job["job_id"], **arguments)
        self.assertTrue(replay["replayed"])

    def test_live_or_unqueryable_native_tree_cannot_be_abandoned_via_service(self):
        own = process_identity()
        job = self.unknown({"type": "process_started", "pid": os.getpid(), "process_created_at": own["start_token"]})
        with patch("collaboration.worker_runtime.worker_status", return_value={"available": False}):
            with self.assertRaises(CollaborationError) as failure:
                self.service.resolve_unknown(job["job_id"], reason="A live tree is not checked", expected_version=self.fixture.version(), **self.fixture.write())
        self.assertEqual(failure.exception.code, "native_process_unverified")
        self.assertTrue(self.store.get_conversation_job(job["job_id"])["active"])

    def test_unreadable_source_and_owner_do_not_fake_kill_on_close_proof(self):
        event = {"type": "process_started", "pid": 123456789, "process_created_at": "10",
            "tree_control": "windows_job_kill_on_close_v1", "assignment_before_resume": True,
            "tree_owner": {"pid": 123456788, "process_created_at": "20"}}
        job = self.unknown(event)
        with patch("collaboration.engineering_model_jobs.process_identity", side_effect=lambda pid: {"pid": pid, "start_token": None, "exists": None}):
            checks = child_process_checks(self.store, job)
        self.assertFalse(checks[0]["stopped"])
        self.assertFalse(checks[0]["kill_on_owner_exit_proof"])
        with patch("collaboration.engineering_model_jobs.process_identity", side_effect=lambda pid: {"pid": pid, "start_token": None, "exists": False}):
            checks = child_process_checks(self.store, job)
        self.assertTrue(checks[0]["stopped"])
        self.assertTrue(checks[0]["kill_on_owner_exit_proof"])

    def test_malformed_native_pid_stays_unverified_instead_of_disappearing_from_checks(self):
        job = self.unknown({"type": "process_started", "pid": "not-a-pid", "process_created_at": "10"})
        checks = child_process_checks(self.store, job)
        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0]["stopped"])
        with patch("collaboration.worker_runtime.worker_status", return_value={"available": False}):
            with self.assertRaises(CollaborationError):
                self.service.resolve_unknown(job["job_id"], reason="Missing PID proof", expected_version=self.fixture.version(), **self.fixture.write())

    def test_quarantined_restore_keeps_preexisting_discussion_job_queued(self):
        job = self.fixture.send(self.session)
        marker = self.root / "collaboration_data/recovery_state.json"
        marker.write_text(json.dumps({"schema": "phoenix_recovery_quarantine_v1", "restored_root": str(self.root),
            "manifest_sha256": "0" * 64, "state": "quarantined"}), encoding="utf-8")
        with self.assertRaises(CollaborationError) as failure:
            self.store.claim_next("worker-after-restore")
        self.assertEqual(failure.exception.code, "recovery_quarantined")
        self.assertEqual(self.store.get_conversation_job(job["job_id"])["status"], "queued")
        self.assertEqual(self.store.get_conversation(self.task_id)["budget"]["runs_used"], 0)
