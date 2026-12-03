import json
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.p3_export_evidence import backup_reconstruction, export_evidence, sha256


class P3EvidenceExportTests(unittest.TestCase):
    def setUp(self):
        # Reuse the domain fixture locally without exposing its TestCase as an
        # additional discovery target in this module.
        from test_engineering_store import EngineeringStoreTests

        self.fixture = EngineeringStoreTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.sample = self.root / "sample.json"
        self.sample.write_text(
            json.dumps(
                {
                    "task_id": self.fixture.task["task_id"],
                    "approval_note": "Development-agent fixture under user authorization; not personal human clicks.",
                }
            ),
            encoding="utf-8",
        )
        self.output = self.root / "docs" / "verification" / "P3_20261027"

    def export(self):
        return export_evidence(self.root, sample_path=self.sample, data_root=self.root, output_root=self.output)

    def test_export_is_read_only_and_incomplete_workflow_is_not_reported_as_passed(self):
        self.fixture.prepare()
        database = self.fixture.store.db_path
        before = sha256(database)
        with (
            patch(
                "collaboration.store.CollaborationStore.__init__",
                side_effect=AssertionError("No schema-writing constructor"),
            ),
            patch(
                "collaboration.engineering_store.EngineeringStore.command",
                side_effect=AssertionError("No engineering dispatch"),
            ),
            patch(
                "collaboration.conversation_store.ConversationStore.enqueue_message",
                side_effect=AssertionError("No model dispatch"),
            ),
        ):
            summary = self.export()
        self.assertEqual(sha256(database), before)
        self.assertFalse(summary["workflow_closed"])
        self.assertFalse(summary["successful"])
        self.assertTrue(summary["all_steps_manual"])
        self.assertFalse(summary["user_personally_approved_each_step"])
        self.assertEqual(summary["errors"], [])
        self.assertTrue(summary["assertions"]["sqlite_restore_rows_equal"]["passed"])
        self.assertTrue(summary["assertions"]["restored_parent_child_fingerprints"]["passed"])
        path = self.root / summary["output_directory"]
        handoff = json.loads((path / "handoff.json").read_text(encoding="utf-8"))
        self.assertEqual(handoff["event_seq"], summary["event_seq"])
        self.assertTrue((path / "phoenix.sqlite3").is_file())

    def test_tampered_artifact_is_a_machine_error_not_exported_as_verified(self):
        delivery = self.fixture.prepare()
        validation = self.fixture.validation(delivery)
        (self.root / validation["stdout"]["path"]).write_text("changed evidence", encoding="utf-8")
        summary = self.export()
        self.assertFalse(summary["successful"])
        self.assertTrue(any(item["code"].startswith("artifact:") for item in summary["errors"]))

    def test_worker_created_stage_is_not_mislabeled_as_an_owner_command(self):
        self.fixture.prepare()
        with self.fixture.store._connection() as connection:
            row = connection.execute("SELECT job_id,data_json FROM engineering_jobs").fetchone()
            job = json.loads(row["data_json"])
            job["created_by"] = "worker:implicit-next-stage"
            connection.execute(
                "UPDATE engineering_jobs SET data_json=? WHERE job_id=?", (json.dumps(job), row["job_id"])
            )
        summary = self.export()
        self.assertFalse(summary["all_steps_manual"])
        self.assertTrue(any(item["code"] == "all_steps_manual" for item in summary["errors"]))

    def test_patch_backup_reconstructs_parent_manifest_without_running_rollback(self):
        parent = self.fixture.prepare()
        source = (Path(self.fixture.workspace["root"]) / "strategy.py").read_bytes()
        delivery = self.fixture.changed_delivery(parent)
        backup = Path(self.fixture.workspace["root"]) / ".model_committee_backups" / "export-test"
        backup.mkdir(parents=True)
        original = backup / "strategy.py.backup"
        original.write_bytes(source)
        (backup / "manifest.json").write_text(
            json.dumps([{"relative_path": "strategy.py", "existed": True, "backup_path": str(original)}]),
            encoding="utf-8",
        )
        delivery.update(
            {
                "backup_dir": str(backup),
                "backup_files": {item.name: sha256(item) for item in backup.iterdir()},
                "base_tree_hash": parent["tree_hash"],
            }
        )
        output = self.root / "backup-export"
        result = backup_reconstruction(delivery, {parent["delivery_id"]: parent}, self.fixture.store, output)
        self.assertTrue(result["verified"])
        self.assertEqual(result["reconstructed_tree_hash"], parent["tree_hash"])
        original.write_text("tampered backup", encoding="utf-8")
        with self.assertRaises(ValueError):
            backup_reconstruction(delivery, {parent["delivery_id"]: parent}, self.fixture.store, output)


if __name__ == "__main__":
    unittest.main()
