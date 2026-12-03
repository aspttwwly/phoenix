import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from collaboration.domain import CollaborationError
from collaboration.legacy import import_legacy_plan
from collaboration.legacy_guard import LOCK_NAME, MARKER_NAME, LegacyPlanReadOnlyError, legacy_write_guard
from collaboration.store import CollaborationStore
from execution_gatekeeper import run_execution_gate_file
from patch_result_recorder import record_patch_result_file
from task_handoff_manager import claim_stage_file
from task_plan_generator import generate_task_plan
from task_plan_store import TaskPlanStore


class CollaborationLegacyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.legacy = TaskPlanStore(self.root)
        self.plan = generate_task_plan(
            user_task="Keep a versioned handoff.",
            committee_report="Manual migration fixture.",
            project_root=self.root,
        )
        self.saved = self.legacy.save_plan(self.plan)
        self.source = Path(self.saved.task_plan_path)
        self.original = self.source.read_bytes()
        self.store = CollaborationStore(self.root)
        result = self.store.create_project({"name": "Migration fixture"}, actor="owner", idempotency_key="project")
        self.project_id = result["data"]["project"]["project_id"]

    def migrate(self, key="import"):
        return import_legacy_plan(
            self.store, self.project_id, self.plan["task_id"], actor="owner", idempotency_key=key
        )

    def test_import_reopens_with_source_and_never_inherits_approval(self):
        result = self.migrate()
        task = result["data"]["task"]
        reopened = CollaborationStore(self.root).get_task(task["task_id"])
        self.assertEqual(reopened["engineering_result"], "unverified")
        self.assertIsNone(reopened["goal_revision_id"])
        self.assertIsNone(reopened["plan_revision_id"])
        self.assertFalse(reopened["execution_available"])
        self.assertEqual(self.source.read_bytes(), self.original)
        marker = json.loads((self.source.parent / MARKER_NAME).read_text())
        self.assertEqual(marker["status"], "authoritative")

    def test_repeated_import_does_not_create_another_task(self):
        first = self.migrate()
        replay = self.migrate()
        another_key = self.migrate("import-again")
        self.assertTrue(replay["replayed"])
        self.assertEqual(first["data"]["task"]["task_id"], another_key["data"]["task"]["task_id"])
        self.assertEqual(len(self.store.list_tasks(project_id=self.project_id)), 1)

    def test_old_writers_and_execution_are_blocked_after_import(self):
        self.migrate()
        for operation in (
            lambda: self.legacy.save_plan(self.plan),
            lambda: self.legacy.confirm_plan(self.source),
            lambda: claim_stage_file(self.source, stage_id="implementation", role="patch_lab"),
            lambda: record_patch_result_file(self.source, {}),
        ):
            with self.subTest(operation=operation), self.assertRaises(LegacyPlanReadOnlyError):
                operation()
        self.assertFalse(run_execution_gate_file(self.source).ok)
        record_patch_result_file(self.source, {}, write=False)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_database_still_blocks_old_writes_when_marker_is_missing(self):
        self.migrate()
        (self.source.parent / MARKER_NAME).unlink()
        with self.assertRaises(LegacyPlanReadOnlyError):
            self.legacy.save_plan(self.plan)

    def test_prepared_gui_apply_verify_and_rollback_cannot_bypass_migration(self):
        from gui.mixins.patch_lab import PatchLabMixin

        self.migrate()
        for path in (self.source, self.legacy.latest_path):
            for name in ("_patch_apply", "_patch_verify", "_patch_rollback"):
                with self.subTest(action=name, path=path):
                    ui = SimpleNamespace(
                        patch_task_plan_path=str(path),
                        _patch_workflow=Mock(),
                        _patch_set_status=Mock(),
                        _update_patch_run_progress=Mock(),
                    )
                    result = getattr(PatchLabMixin, name)(ui)
                    ui._patch_workflow.assert_not_called()
                    self.assertIn("不可写入", ui._patch_set_status.call_args.args[0])
                    if name == "_patch_verify":
                        self.assertFalse(result["executed"])

    def test_failed_import_stays_frozen_and_can_be_reconciled(self):
        with patch.object(self.store, "import_legacy_task", side_effect=RuntimeError("fixture interrupted")):
            with self.assertRaises(RuntimeError):
                self.migrate()
        self.assertTrue((self.source.parent / MARKER_NAME).exists())
        self.assertFalse((self.source.parent / LOCK_NAME).exists())
        with self.assertRaises(LegacyPlanReadOnlyError):
            self.legacy.save_plan(self.plan)
        self.migrate()
        self.assertEqual(len(self.store.list_tasks(project_id=self.project_id)), 1)

    def test_changed_source_or_foreign_project_requires_inspection(self):
        self.migrate()
        self.source.write_bytes(self.original + b"\n")
        with self.assertRaises(CollaborationError) as caught:
            self.migrate("changed")
        self.assertEqual(caught.exception.code, "migration_conflict")

    def test_legacy_read_is_allowed_and_lock_is_reentrant(self):
        with legacy_write_guard(self.source):
            with legacy_write_guard(self.source):
                self.assertTrue((self.source.parent / LOCK_NAME).exists())
        self.assertFalse((self.source.parent / LOCK_NAME).exists())
        self.migrate()
        self.assertEqual(self.legacy.load(self.plan["task_id"])["task_id"], self.plan["task_id"])

    def test_runtime_database_is_local_and_integrity_is_valid(self):
        self.migrate()
        with closing(sqlite3.connect(self.store.db_path)) as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")


if __name__ == "__main__":
    unittest.main()
