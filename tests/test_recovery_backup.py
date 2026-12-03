"""Recovery exercises use local fixtures only: no runners, services, or model calls."""

import json
import os
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.recovery_backup import (
    RecoveryBackupError,
    create_backup,
    database_fingerprint,
    file_sha256,
    restore_backup,
    verify_backup,
    verify_restored,
)


class RecoveryBackupTests(unittest.TestCase):
    def setUp(self):
        from test_engineering_store import EngineeringStoreTests

        self.fixture = EngineeringStoreTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.store = self.fixture.store
        self.output = self.root / "backups" / "first"
        self.restored = self.root / "restored"
        self.fixture.prepare()
        # Includes a Git-shaped recovery file and patch backup content, not just DB rows.
        workspace = Path(self.fixture.workspace["root"])
        (workspace / ".git" / "objects").mkdir(parents=True)
        (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (workspace / ".git" / "objects" / "fixed").write_bytes(b"private-git-object")
        patch_backup = workspace / ".model_committee_backups" / "patch1"
        patch_backup.mkdir(parents=True)
        (patch_backup / "strategy.py.backup").write_bytes((workspace / "strategy.py").read_bytes())
        self.evidence = self.store.root / "project_connections" / "fixture" / "report.json"
        self.evidence.parent.mkdir(parents=True)
        self.evidence.write_text('{"metric":1}', encoding="utf-8")
        descriptor = {"path": self.evidence.relative_to(self.root).as_posix(), "sha256": file_sha256(self.evidence), "source_sha256": "1" * 64, "size_bytes": self.evidence.stat().st_size}
        with self.store._connection() as connection:
            connection.execute("CREATE TABLE project_backup_fixture(id TEXT PRIMARY KEY,data_json TEXT NOT NULL)")
            connection.execute("INSERT INTO project_backup_fixture VALUES(?,?)", ("evidence", json.dumps({"artifacts": [descriptor]})))

    def backup(self, path=None):
        return create_backup(self.root, path or self.output, allowed_root=self.root)

    def restore(self, receipt):
        return restore_backup(self.output, self.restored, expected_manifest_sha256=receipt["manifest_sha256"], allowed_root=self.root)

    def assert_error(self, code, function, *args, **kwargs):
        with self.assertRaises(RecoveryBackupError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_full_backup_and_new_directory_restore_preserve_all_authority_and_evidence(self):
        with self.store._connection() as connection:
            before = database_fingerprint(connection)
        original_database = file_sha256(self.store.db_path)
        with (
            patch("collaboration.engineering_store.EngineeringStore.command", side_effect=AssertionError("No command")),
            patch("collaboration.conversation_store.ConversationStore.enqueue_message", side_effect=AssertionError("No model")),
        ):
            receipt = self.backup()
            restored = self.restore(receipt)
        self.assertTrue(receipt["complete"])
        self.assertEqual(file_sha256(self.store.db_path), original_database)
        self.assertEqual(restored["database_fingerprint"], before)
        self.assertEqual(restored["state"], "quarantined")
        self.assertFalse(restored["workers_enabled"])
        self.assertTrue(restored["manual_activation_required"])
        self.assertEqual(restored["path_mapping"], {"source_root": str(self.root), "restored_root": str(self.restored)})
        relative = Path(self.fixture.workspace["root"]).relative_to(self.root)
        self.assertEqual((self.restored / relative / ".git" / "objects" / "fixed").read_bytes(), b"private-git-object")
        self.assertEqual((self.restored / self.evidence.relative_to(self.root)).read_bytes(), self.evidence.read_bytes())
        with sqlite3.connect(self.restored / "collaboration_data" / "phoenix.sqlite3") as connection:
            aggregate = json.loads(connection.execute("SELECT data_json FROM engineering_tasks").fetchone()[0])
            self.assertEqual(aggregate["workspace"]["root"], self.fixture.workspace["root"])
        check = verify_restored(self.restored, allowed_root=self.root, expected_manifest_sha256=receipt["manifest_sha256"])
        self.assertEqual(check["referenced_evidence_count"], 1)
        self.assertFalse(check["authoritative_json_rewritten"])

    def test_backup_and_restore_never_overwrite_existing_directories(self):
        receipt = self.backup()
        self.assert_error("recovery_destination_exists", self.backup)
        self.restored.mkdir()
        marker = self.restored / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        self.assert_error("recovery_restore_destination_exists", self.restore, receipt)
        self.assertEqual(marker.read_text(), "keep")

    def test_external_manifest_pin_detects_manifest_replacement(self):
        receipt = self.backup()
        manifest = self.output / "manifest.json"
        value = json.loads(manifest.read_text(encoding="utf-8"))
        value["event_seq"] += 1
        manifest.write_text(json.dumps(value), encoding="utf-8")
        self.assert_error("recovery_manifest_changed", verify_backup, self.output, expected_manifest_sha256=receipt["manifest_sha256"], allowed_root=self.root)

    def test_even_a_repinned_malicious_manifest_cannot_traverse_paths(self):
        self.backup()
        manifest = self.output / "manifest.json"
        value = json.loads(manifest.read_text(encoding="utf-8"))
        value["files"]["payload/collaboration_data/../../escape.txt"] = {"sha256": "0" * 64, "size_bytes": 0}
        manifest.write_text(json.dumps(value), encoding="utf-8")
        self.assert_error("recovery_invalid_manifest_path", verify_backup, self.output, expected_manifest_sha256=file_sha256(manifest), allowed_root=self.root)
        self.assertFalse((self.root / "escape.txt").exists())

    def test_changed_extra_or_missing_backup_files_are_rejected(self):
        receipt = self.backup()
        extra = self.output / "payload" / "collaboration_data" / "unregistered.json"
        extra.write_text("{}", encoding="utf-8")
        self.assert_error("recovery_files_changed", verify_backup, self.output, expected_manifest_sha256=receipt["manifest_sha256"], allowed_root=self.root)
        extra.unlink()
        copied = self.output / "payload" / self.evidence.relative_to(self.root)
        copied.write_text("tampered", encoding="utf-8")
        self.assert_error("recovery_files_changed", self.restore, receipt)
        self.assertFalse(self.restored.exists())

    def test_restored_evidence_and_database_corruption_are_rejected(self):
        receipt = self.backup()
        self.restore(receipt)
        with sqlite3.connect(self.restored / "collaboration_data" / "phoenix.sqlite3") as connection:
            connection.execute("UPDATE tasks SET version=version+1")
        self.assert_error("recovery_database_invalid", verify_restored, self.restored, allowed_root=self.root, expected_manifest_sha256=receipt["manifest_sha256"])

    def test_queued_or_active_jobs_prevent_false_consistent_backup(self):
        self.fixture.command("run_tests", {"delivery_id": self.fixture.snapshot()["current_delivery_id"]})
        self.assert_error("recovery_not_quiescent", self.backup)
        self.fixture.claim()
        self.assert_error("recovery_not_quiescent", self.backup, self.root / "backup2")

    def test_historical_unknowns_survive_restore_without_becoming_queued(self):
        job = {"job_id": "unknown-original", "task_id": self.fixture.task["task_id"], "status": "state_unknown", "resolved_at": None, "execution_processes": []}
        with self.store._connection() as connection:
            connection.execute("INSERT INTO engineering_jobs VALUES(?,?,?,?)", (job["job_id"], job["task_id"], job["status"], json.dumps(job)))
        receipt = self.backup()
        result = self.restore(receipt)
        self.assertEqual(result["unknown_jobs"][0]["job_id"], "unknown-original")
        check = verify_restored(self.restored, allowed_root=self.root)
        self.assertEqual(check["queued_jobs"], [])
        self.assertEqual(check["active_jobs"], [])
        self.assertEqual(check["unknown_jobs"][0]["status"], "state_unknown")

    def test_changes_during_copy_are_detected_without_changing_source_authority(self):
        import collaboration.recovery_backup as module

        original = module._copy
        changed = False

        def copying(source, target, expected):
            nonlocal changed
            original(source, target, expected)
            if not changed:
                changed = True
                self.evidence.write_text('{"metric":2}', encoding="utf-8")

        with patch.object(module, "_copy", side_effect=copying):
            with self.assertRaises(RecoveryBackupError) as caught:
                self.backup()
            self.assertIn(caught.exception.code, {"recovery_source_changed", "recovery_copy_changed"})

    def test_a_missing_or_changed_referenced_evidence_file_is_not_backed_up_as_valid(self):
        self.evidence.write_text("changed", encoding="utf-8")
        self.assert_error("recovery_evidence_changed", self.backup)

    def test_private_restore_database_is_separate_from_redacted_shareable_handoff(self):
        secret = "sk-fixture-private-credential-123456789"
        with self.store._connection() as connection:
            connection.execute("INSERT INTO project_backup_fixture VALUES(?,?)", ("legacy-raw", json.dumps({"api_key": secret, "note": "Bearer " + secret})))
        receipt = self.backup()
        manifest = verify_backup(self.output, expected_manifest_sha256=receipt["manifest_sha256"], allowed_root=self.root)
        handoff = (self.output / "handoff.json").read_text(encoding="utf-8")
        self.assertNotIn(secret, handoff)
        self.assertIn("[REDACTED]", handoff)
        self.assertTrue(manifest["private_restore_archive"])
        self.assertFalse(manifest["handoff_authoritative"])

    def test_credential_files_and_hardlinked_files_are_refused(self):
        credential = self.store.root / "auth.json"
        credential.write_text('{"api_key":"fixture"}', encoding="utf-8")
        self.assert_error("recovery_credential_file", self.backup)
        credential.unlink()
        linked = self.store.root / "linked-report.json"
        try:
            os.link(self.evidence, linked)
        except OSError:
            self.skipTest("Hard links are unavailable on this filesystem")
        self.assert_error("recovery_hardlink", self.backup)

    def test_restore_verification_rejects_unregistered_managed_files(self):
        receipt = self.backup()
        self.restore(receipt)
        (self.restored / "collaboration_data" / "unexpected-config.json").write_text("{}", encoding="utf-8")
        self.assert_error("recovery_files_changed", verify_restored, self.restored, allowed_root=self.root, expected_manifest_sha256=receipt["manifest_sha256"])

    def test_support_permission_receipts_are_copied_without_credentials(self):
        code = self.root / "code"
        probes = code / "collaboration_data" / "runner_probes"
        probes.mkdir(parents=True)
        (probes / "codex-discussion.json").write_text('{"read_only":"supported"}', encoding="utf-8")
        receipt = create_backup(self.root, self.output, allowed_root=self.root, code_root=code)
        self.restore(receipt)
        self.assertEqual((self.restored / "collaboration_data" / "runner_probes" / "codex-discussion.json").read_bytes(), (probes / "codex-discussion.json").read_bytes())

    def test_unreadable_old_process_does_not_count_as_stopped(self):
        job = {"job_id": "unknown-process", "task_id": self.fixture.task["task_id"], "status": "state_unknown", "process_info": {"pid": 9012345, "start_token": "123"}}
        with self.store._connection() as connection:
            connection.execute("INSERT INTO engineering_jobs VALUES(?,?,?,?)", (job["job_id"], job["task_id"], job["status"], json.dumps(job)))
        with patch("collaboration.recovery_backup.process_identity", return_value={"pid": 9012345, "exists": None, "start_token": None}):
            self.assert_error("recovery_old_process_unverified", self.backup)

    def test_sqlite_guard_and_schema_tampering_is_detected_even_with_identical_rows(self):
        receipt = self.backup()
        self.restore(receipt)
        with sqlite3.connect(self.restored / "collaboration_data" / "phoenix.sqlite3") as connection:
            connection.execute("DROP TRIGGER immutable_events_update")
        self.assert_error("recovery_database_invalid", verify_restored, self.restored, allowed_root=self.root, expected_manifest_sha256=receipt["manifest_sha256"])

    def test_long_managed_filenames_are_preserved_without_changing_windows_settings(self):
        import collaboration.recovery_backup as module

        directory = self.store.root / "agent_workspaces" / "agent_long"
        while len(str(directory / "cache.bin")) < 245:
            directory /= "native_cache"
        module._io(directory).mkdir(parents=True)
        source = directory / "cache.bin"
        module._io(source).write_bytes(b"retained-native-cache")
        self.addCleanup(self._remove_long_file, module._io(source))
        receipt = self.backup()
        copied = self.output / "payload" / source.relative_to(self.root)
        self.addCleanup(self._remove_long_file, module._io(copied))
        self.assertEqual(module._io(copied).read_bytes(), b"retained-native-cache")
        self.restore(receipt)
        restored = self.restored / source.relative_to(self.root)
        self.addCleanup(self._remove_long_file, module._io(restored))
        self.assertEqual(module._io(restored).read_bytes(), b"retained-native-cache")

    @staticmethod
    def _remove_long_file(path):
        path.unlink(missing_ok=True)
        parent = path.parent
        while True:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


if __name__ == "__main__":
    unittest.main()
