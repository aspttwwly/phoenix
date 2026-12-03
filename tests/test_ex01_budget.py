"""The EX01 per-turn allowance never creates new cumulative budget or retries."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.domain import canonical_json
from scripts import ex01_budget as budget_cli
from scripts import ex01_step
from tests.test_ex01_step import StoreClient


class Ex01BudgetTests(unittest.TestCase):
    def setUp(self):
        parent = ex01_step.ROOT / ".model_committee_backups/ex01_budget_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / ".model_committee_backups/ex01"
        self.client = StoreClient(self.data)
        self.store = self.client.store
        self.receipt = {}

        def save(value):
            ex01_step.atomic_json(self.data / "ex01-seed.json", value)

        ex01_step.seed(self.client, self.receipt, save, baseline={"original_acceptance": "rework"})
        ex01_step.dispatch(self.client, "approve-goal", self.receipt, save)
        ex01_step.dispatch(self.client, "create-task", self.receipt, save)
        ex01_step.dispatch(self.client, "approve-plan", self.receipt, save)
        self.task_id = self.receipt["task_id"]
        self.receipt_path = self.data / "ex01-seed.json"
        self.before = {"task_id": self.task_id, "max_runs": 20, "max_total_seconds": 1200,
                       "per_run_seconds": 120, "runs_used": 3, "seconds_used": 123.75,
                       "reserved_seconds": 240.0, "version": 17,
                       "policy": "claimed_attempts_and_conservative_unknown_reservations"}
        with self.store._connection() as connection:
            connection.execute("INSERT INTO conversation_budgets VALUES(?,?)", (self.task_id, canonical_json(self.before)))
        self.patch_root = patch.object(budget_cli, "ROOT", self.root)
        self.patch_data = patch.object(budget_cli, "DATA", self.data)
        self.patch_root.start()
        self.patch_data.start()
        self.addCleanup(self.patch_root.stop)
        self.addCleanup(self.patch_data.stop)

    def configure(self, key="budget-240"):
        return budget_cli.configure_budget(reason="Explicitly extend one turn; cumulative accounting remains frozen.", key=key)

    def current_budget(self):
        with self.store._connection() as connection:
            return self.store._budget(connection, self.task_id)

    def config_events(self):
        return [item for item in self.store.list_events(task_id=self.task_id)["events"]
                if item["event_type"] == "conversation.budget_configured"]

    def discussion_job(self):
        snapshot = {"profile_id": "offline", "runner": "api_chat", "model": "offline-model", "provider": "offline",
                    "roles": ["implementer"], "capabilities": {"read_only": "supported"}, "fingerprint": "f" * 64}
        session = self.store.create_agent_session(self.task_id, "implementer", snapshot,
                    expected_version=self.store.get_task(self.task_id)["version"], actor="local_owner", idempotency_key="session")["data"]["session"]
        return self.store.enqueue_message(self.task_id, session["session_id"], "offline job, never dispatched",
                    expected_version=self.store.get_task(self.task_id)["version"], actor="local_owner", idempotency_key="message")["data"]["job"]

    def engineering_job(self):
        state = self.store.get_engineering(self.task_id)
        return self.store.command(self.task_id, "prepare_workspace", {"adapter_id": "mr_ex01_v1"},
                    expected_version=state["version"], actor="local_owner", idempotency_key="prepare")["data"]["job"]

    def test_only_per_run_and_monotonic_version_change_with_event_and_snapshot(self):
        result = self.configure()
        after = self.current_budget()
        self.assertEqual(after["per_run_seconds"], 240)
        self.assertEqual(after["version"], 18)
        for field in self.before.keys() - {"per_run_seconds", "version"}:
            self.assertEqual(after[field], self.before[field], field)
        self.assertEqual(result["data"]["before"], self.before)
        self.assertEqual(result["data"]["after"], after)
        self.assertFalse(result["data"]["dispatch_performed"])
        self.assertEqual(len(self.config_events()), 1)
        self.assertTrue(Path(result["evidence"]).is_relative_to(self.data / "manual_steps"))
        self.assertEqual(json.loads(Path(result["evidence"]).read_text())["data"]["after"], after)

    def test_same_key_replays_without_budget_reset_or_second_event(self):
        first = self.configure()
        replay = self.configure()
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["data"], first["data"])
        self.assertEqual(self.current_budget()["version"], 18)
        self.assertEqual(len(self.config_events()), 1)

    def test_queued_discussion_and_engineering_stages_each_block_configuration(self):
        job = self.discussion_job()
        with self.assertRaises(ValueError):
            self.configure()
        self.assertEqual(self.current_budget(), self.before)
        with self.store._connection() as connection:
            job.update(status="cancelled", active=False)
            self.store._put(connection, "conversation_jobs", job)
        self.engineering_job()
        with self.assertRaises(ValueError):
            self.configure()
        self.assertEqual(self.current_budget(), self.before)
        self.assertEqual(self.config_events(), [])

    def test_unresolved_unknown_blocks_and_resolved_unknown_keeps_full_reservation(self):
        job = self.discussion_job()
        with self.store._connection() as connection:
            job.update(status="dispatch_unknown", active=False)
            self.store._put(connection, "conversation_jobs", job)
        with self.assertRaises(ValueError):
            self.configure()
        with self.store._connection() as connection:
            job.update(resolved_at="offline-fixture", resolution="abandoned_after_manual_check")
            self.store._put(connection, "conversation_jobs", job)
        self.configure()
        self.assertEqual(self.current_budget()["reserved_seconds"], 240.0)
        self.assertEqual(self.current_budget()["runs_used"], 3)

    def test_unresolved_engineering_unknown_blocks_even_without_active_flag(self):
        job = self.engineering_job()
        with self.store._connection() as connection:
            job.update(status="state_unknown")
            self.store._save_job(connection, job)
        with self.assertRaises(ValueError):
            self.configure()
        self.assertEqual(self.current_budget(), self.before)

    def test_missing_budget_or_wrong_receipt_cannot_create_a_fresh_allowance(self):
        invalid = copy.deepcopy(self.receipt)
        invalid["plan_revision_id"] = "plan_other"
        self.receipt_path.write_text(json.dumps(invalid))
        with self.assertRaises(ValueError):
            self.configure()
        self.receipt_path.write_text(json.dumps(self.receipt))
        with self.store._connection() as connection:
            connection.execute("DELETE FROM conversation_budgets WHERE task_id=?", (self.task_id,))
        with self.assertRaises(ValueError):
            self.configure()
        with self.store._connection() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM conversation_budgets WHERE task_id=?", (self.task_id,)).fetchone())
        self.assertEqual(self.config_events(), [])

    def test_daily_root_and_changed_cumulative_limit_are_rejected(self):
        with patch.object(budget_cli, "DATA", self.root):
            with self.assertRaises(ValueError):
                self.configure()
        changed = copy.deepcopy(self.before)
        changed["max_total_seconds"] = 2400
        with self.store._connection() as connection:
            connection.execute("UPDATE conversation_budgets SET data_json=? WHERE task_id=?", (canonical_json(changed), self.task_id))
        with self.assertRaises(ValueError):
            self.configure()
        self.assertEqual(self.current_budget(), changed)


if __name__ == "__main__":
    unittest.main()
