"""History consolidation exercises local SQLite and evidence, never runners."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from collaboration.domain import CollaborationError
from collaboration.engineering_store import EngineeringStore
from collaboration.recovery_backup import create_backup, database_fingerprint, file_sha256
from collaboration.recovery_guard import map_recovery_path
from scripts.import_history import merge_history


class ImportHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.current = self.root / "current"
        self.source = self.root / "source"
        self.current_store = self.seed(self.current, "current")
        self.source_store = self.seed(self.source, "source")
        self.source_backup = self.root / "bs"
        self.current_backup = self.root / "bc"
        create_backup(self.source, self.source_backup, allowed_root=self.root)
        create_backup(self.current, self.current_backup, allowed_root=self.root)
        self.receipt = self.root / "import.json"

    def seed(self, root, label):
        store = EngineeringStore(root)
        project_id, task_id = "prj_" + label, "task_" + label
        evidence = store.root / "engineering_evidence" / label / "result.txt"
        evidence.parent.mkdir(parents=True)
        evidence.write_bytes((label + " fixed evidence\n").encode())
        workspace = store.root / "engineering_workspaces" / label
        workspace.mkdir(parents=True)
        (workspace / "source.py").write_text("VALUE = 1\n", encoding="utf-8")
        descriptor = {
            "artifact_id": "artifact_" + label,
            "kind": "fixture",
            "path": evidence.relative_to(root).as_posix(),
            "sha256": file_sha256(evidence),
            "size_bytes": evidence.stat().st_size,
        }
        # Deliberately noncanonical whitespace checks byte preservation.
        project = json.dumps({"project_id": project_id, "version": 1, "name": label}, indent=2)
        task = json.dumps({"task_id": task_id, "project_id": project_id, "version": 1,
                           "status": "completed", "title": label}, indent=2)
        with store._connection() as connection:
            connection.execute("INSERT INTO projects VALUES(?,?,?)", (project_id, 1, project))
            connection.execute("INSERT INTO tasks VALUES(?,?,?,?)", (task_id, project_id, 1, task))
            connection.execute(
                "INSERT INTO engineering_tasks VALUES(?,?,?)",
                (task_id, 1, json.dumps({"task_id": task_id, "state": "completed",
                                        "workspace": {"root": str(workspace)}})),
            )
            connection.execute(
                "INSERT INTO engineering_validations VALUES(?,?,?)",
                ("validation_" + label, task_id, json.dumps({"artifacts": [descriptor]})),
            )
            connection.execute(
                "INSERT INTO agent_sessions VALUES(?,?,?,?,?,?,?)",
                ("session_" + label, task_id, "planner", "active", "fixture", None,
                 json.dumps({"task_id": task_id, "handoff_source_event_seq": 1})),
            )
            connection.execute(
                "INSERT INTO events(event_id,event_type,created_at,actor,project_id,task_id,"
                "aggregate_type,aggregate_id,aggregate_version,idempotency_key,causation_id,"
                "correlation_id,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("event_" + label, "fixture.completed", "2026-10-28", "fixture", project_id,
                 task_id, "task", task_id, 1, "key_" + label, "key_" + label, task_id,
                 json.dumps({"source_event_range": {"first_seq": 1, "last_seq": 1}})),
            )
            connection.execute(
                "INSERT INTO idempotency VALUES(?,?,?,?,?)",
                ("fixture", "key_" + label, label + "_request_hash",
                 json.dumps({"event_seq": 1, "data": {"task": {"task_id": task_id}},
                             "replayed": False}), "2026-10-28"),
            )
        return store

    def fingerprint(self, root):
        with closing(sqlite3.connect(root / "collaboration_data" / "phoenix.sqlite3")) as connection:
            return database_fingerprint(connection)

    def rows(self, root, table):
        with closing(sqlite3.connect(root / "collaboration_data" / "phoenix.sqlite3")) as connection:
            return connection.execute('SELECT * FROM "' + table + '"').fetchall()

    def merge(self, *, apply=False, source_backup=None, target_backup=None):
        return merge_history(self.root, self.current,
                             [source_backup or self.source_backup], self.receipt,
                             apply=apply, target_backup=target_backup)

    def test_dry_run_has_no_database_file_or_receipt_mutation(self):
        before = self.fingerprint(self.current)
        result = self.merge(target_backup=self.current_backup)
        self.assertIsInstance(result, dict)
        self.assertEqual(self.fingerprint(self.current), before)
        self.assertFalse(self.receipt.exists())
        self.assertFalse((self.current / "collaboration_data/engineering_evidence/source").exists())

    def test_apply_preserves_json_sources_evidence_and_foreign_keys(self):
        source_before = self.fingerprint(self.source)
        current_task = self.rows(self.current, "tasks")[0]
        source_task = self.rows(self.source, "tasks")[0]
        original_event = self.rows(self.source, "events")[0]
        with (
            patch("collaboration.engineering_store.EngineeringStore.command", side_effect=AssertionError("No execution")),
            patch("collaboration.conversation_store.ConversationStore.enqueue_message", side_effect=AssertionError("No model")),
        ):
            self.merge(apply=True, target_backup=self.current_backup)
        self.assertEqual(self.fingerprint(self.source), source_before)
        self.assertEqual(self.rows(self.current, "tasks"), [current_task, source_task])
        imported_event = self.rows(self.current, "events")[1]
        self.assertGreater(imported_event[0], original_event[0])
        self.assertEqual(imported_event[1:], original_event[1:])
        self.assertEqual(self.rows(self.current, "agent_sessions")[1], self.rows(self.source, "agent_sessions")[0])
        for table in ("engineering_tasks", "engineering_validations"):
            self.assertEqual(self.rows(self.current, table)[1], self.rows(self.source, table)[0])
        idempotency = json.loads(self.rows(self.current, "idempotency")[1][3])
        self.assertEqual(idempotency["event_seq"], imported_event[0])
        expected = self.source / "collaboration_data/engineering_evidence/source/result.txt"
        copied = self.current / expected.relative_to(self.source)
        self.assertEqual(copied.read_bytes(), expected.read_bytes())
        with closing(sqlite3.connect(self.current_store.db_path)) as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertIn("event_sequences", receipt)
        self.assertEqual(receipt["event_sequences"][str(self.source)][str(original_event[0])], imported_event[0])
        state = json.loads((self.current / "collaboration_data/history_paths.json").read_text(encoding="utf-8"))
        self.assertTrue(any(item["source_root"] == str(self.source) for item in state["path_mappings"]))
        old_workspace = self.source / "collaboration_data/engineering_workspaces/source/source.py"
        new_workspace = self.current / old_workspace.relative_to(self.source)
        self.assertEqual(map_recovery_path(self.current, old_workspace), new_workspace)
        self.assertEqual(new_workspace.read_bytes(), old_workspace.read_bytes())

    def test_primary_key_collision_refuses_without_partial_copy_or_sql(self):
        before = self.fingerprint(self.current)
        with self.assertRaises((CollaborationError, ValueError)):
            merge_history(self.root, self.current, [self.current_backup], self.receipt, apply=True)
        self.assertEqual(self.fingerprint(self.current), before)
        self.assertFalse(self.receipt.exists())

    def test_nonarchived_source_is_rejected_without_import(self):
        with self.source_store._connection() as connection:
            record = json.loads(connection.execute("SELECT data_json FROM tasks").fetchone()[0])
            record["status"] = "ready"
            connection.execute("UPDATE tasks SET data_json=?", (json.dumps(record),))
        altered = self.root / "ba"
        create_backup(self.source, altered, allowed_root=self.root)
        before = self.fingerprint(self.current)
        with self.assertRaises((CollaborationError, ValueError)):
            self.merge(apply=True, source_backup=altered)
        self.assertEqual(self.fingerprint(self.current), before)

    def test_legacy_source_path_unique_key_is_checked_case_insensitively(self):
        for store, label, path in (
            (self.current_store, "current", "D:/History/Plan.json"),
            (self.source_store, "source", "d:/history/plan.JSON"),
        ):
            with store._connection() as connection:
                connection.execute("INSERT INTO legacy_imports VALUES(?,?,?,?,?,?)",
                                   (path, "task_" + label, "0" * 64, "imported",
                                    "import_" + label, "2026-10-28"))
        altered = self.root / "bl"
        create_backup(self.source, altered, allowed_root=self.root)
        before = self.fingerprint(self.current)
        with self.assertRaises((CollaborationError, ValueError)):
            self.merge(apply=True, source_backup=altered)
        self.assertEqual(self.fingerprint(self.current), before)
        self.assertFalse(self.receipt.exists())
        self.assertFalse((self.current / "collaboration_data/engineering_evidence/source").exists())

    def test_queued_target_is_rejected_without_import(self):
        with self.current_store._connection() as connection:
            connection.execute("INSERT INTO engineering_jobs VALUES(?,?,?,?)",
                               ("queued_job", "task_current", "queued",
                                json.dumps({"job_id": "queued_job", "task_id": "task_current", "status": "queued"})))
        before = self.fingerprint(self.current)
        with self.assertRaises((CollaborationError, ValueError)):
            self.merge(apply=True)
        self.assertEqual(self.fingerprint(self.current), before)
        self.assertFalse(self.receipt.exists())

    def test_file_collision_never_overwrites_existing_evidence(self):
        collision = self.current / "collaboration_data/engineering_evidence/source/result.txt"
        collision.parent.mkdir(parents=True)
        collision.write_bytes(b"current private evidence\n")
        before = self.fingerprint(self.current)
        with self.assertRaises((CollaborationError, ValueError)):
            self.merge(apply=True)
        self.assertEqual(collision.read_bytes(), b"current private evidence\n")
        self.assertEqual(self.fingerprint(self.current), before)
        self.assertFalse(self.receipt.exists())

    def test_repeat_import_is_refused_without_duplicate_history(self):
        self.merge(apply=True)
        before = self.fingerprint(self.current)
        with self.assertRaises((CollaborationError, ValueError)):
            self.merge(apply=True)
        self.assertEqual(self.fingerprint(self.current), before)

    def test_imported_task_and_both_job_routes_are_read_only(self):
        with self.source_store._connection() as connection:
            connection.execute("INSERT INTO engineering_jobs VALUES(?,?,?,?)",
                               ("old_engineering_job", "task_source", "state_unknown",
                                json.dumps({"job_id": "old_engineering_job", "task_id": "task_source",
                                            "status": "state_unknown"})))
            connection.execute("INSERT INTO conversation_messages VALUES(?,?,?,?,?,?)",
                               ("old_message", "task_source", "session_source", "user", "completed", "{}"))
            connection.execute("INSERT INTO conversation_jobs VALUES(?,?,?,?,?,?,?)",
                               ("old_conversation_job", "task_source", "session_source", "old_message",
                                "completed", 0, json.dumps({"job_id": "old_conversation_job",
                                                           "task_id": "task_source", "status": "completed"})))
        package = self.root / "br"
        create_backup(self.source, package, allowed_root=self.root)
        self.merge(apply=True, source_backup=package)
        before = self.fingerprint(self.current)
        operations = (
            lambda: self.current_store.command("task_source", "rollback", {}, expected_version=1,
                                                actor="fixture", idempotency_key="forbidden_task"),
            lambda: self.current_store.resolve_unknown_job(
                "old_engineering_job", {"verified_stopped": True, "checked_processes": []}, "Keep archive",
                expected_version=1, actor="fixture", idempotency_key="forbidden_engineering_job"),
            lambda: self.current_store.cancel_job("old_conversation_job", expected_version=1,
                                                  actor="fixture", idempotency_key="forbidden_conversation_job"),
        )
        for operation in operations:
            with self.subTest(operation=operation):
                with self.assertRaises(CollaborationError) as caught:
                    operation()
                self.assertEqual(caught.exception.code, "history_read_only")
        self.assertEqual(self.fingerprint(self.current), before)

    def test_old_nested_patch_backup_stays_in_package_not_live_workspace(self):
        relative = Path("engineering_workspaces/source/.model_committee_backups/old/files/source.py.backup")
        old_backup = self.source_store.root / relative
        old_backup.parent.mkdir(parents=True)
        old_backup.write_bytes(b"complete historical patch backup\n")
        package = self.root / "bp"
        create_backup(self.source, package, allowed_root=self.root)
        result = self.merge(apply=True, source_backup=package)
        self.assertFalse((self.current_store.root / relative).exists())
        preserved = package / "payload/collaboration_data" / relative
        self.assertEqual(preserved.read_bytes(), old_backup.read_bytes())
        archived = result["sources"][0]["archive_only_files"]
        self.assertEqual(archived[relative.as_posix()]["sha256"], file_sha256(old_backup))


if __name__ == "__main__":
    unittest.main()
