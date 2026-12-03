"""Short EX02 backup paths retain the existing apply/rollback contract."""

import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from model_committee_patch import ControlledPatchWorkflow

ROOT = Path(__file__).resolve().parents[1]
PATCH = """diff --git a/execute.py b/execute.py
--- a/execute.py
+++ b/execute.py
@@ -1 +1 @@
-value = 1
+value = 2
"""


def utf16(path):
    return len(str(path).encode("utf-16-le")) // 2


class Ex02BackupPathTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="t_", dir=ROOT)
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)

    def make_workspace(self, path):
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--quiet"], cwd=path, check=True, capture_output=True)
        (path / "execute.py").write_text("value = 1\n", encoding="utf-8")
        return path

    def test_compact_apply_backup_and_rollback_use_short_actual_paths(self):
        workspace = self.make_workspace(
            self.root / "collaboration_data" / "engineering_workspaces" / ("ews_" + "a" * 24)
        )
        workflow = ControlledPatchWorkflow(workspace, compact_backups=True)
        result = workflow.apply_patch(PATCH, approved=True, allowed_paths=["execute.py"])
        self.assertTrue(result.ok, result.message)
        backup = Path(result.backup_dir)
        self.assertRegex(backup.name, r"^b_[0-9a-f]{16}$")
        self.assertEqual((workspace / "execute.py").read_text(encoding="utf-8"), "value = 2\n")
        self.assertTrue(all(utf16(p) <= 180 for p in backup.rglob("*")))
        self.assertEqual((backup / "files" / "execute.py").read_text(encoding="utf-8"), "value = 1\n")
        rollback = ControlledPatchWorkflow(workspace).rollback(backup)
        self.assertTrue(rollback.ok, rollback.message)
        self.assertEqual((workspace / "execute.py").read_text(encoding="utf-8"), "value = 1\n")

    def test_default_historical_name_and_cross_policy_rollback_are_compatible(self):
        workspace = self.make_workspace(self.root)
        historical = ControlledPatchWorkflow(workspace)
        result = historical.apply_patch(PATCH, approved=True, allowed_paths=["execute.py"])
        self.assertTrue(result.ok, result.message)
        self.assertRegex(Path(result.backup_dir).name, r"^[0-9]{8}_[0-9]{6}_[0-9a-f]{32}$")
        rollback = ControlledPatchWorkflow(workspace, compact_backups=True).rollback(result.backup_dir)
        self.assertTrue(rollback.ok, rollback.message)
        self.assertEqual((workspace / "execute.py").read_text(encoding="utf-8"), "value = 1\n")

    def test_collision_does_not_overwrite_an_existing_backup(self):
        workspace = self.make_workspace(self.root)
        workflow = ControlledPatchWorkflow(workspace, compact_backups=True)
        collision = uuid.UUID("a" * 32)
        fresh = uuid.UUID("b" * 32)
        prior = workflow.backup_root / ("b_" + collision.hex[:16])
        prior.mkdir(parents=True)
        marker = prior / "manifest.json"
        marker.write_text("existing backup", encoding="utf-8")
        with patch("model_committee_patch.uuid.uuid4", side_effect=[collision, fresh]):
            backup = Path(workflow.create_backup(["execute.py"]))
        self.assertEqual(backup.name, "b_" + fresh.hex[:16])
        self.assertEqual(marker.read_text(encoding="utf-8"), "existing backup")

    def test_repeated_collisions_stop_without_changing_source_or_prior_backup(self):
        workspace = self.make_workspace(self.root)
        workflow = ControlledPatchWorkflow(workspace, compact_backups=True)
        collision = uuid.UUID("a" * 32)
        prior = workflow.backup_root / ("b_" + collision.hex[:16])
        prior.mkdir(parents=True)
        marker = prior / "manifest.json"
        marker.write_text("existing backup", encoding="utf-8")
        with patch("model_committee_patch.uuid.uuid4", return_value=collision) as generate:
            with self.assertRaises(FileExistsError):
                workflow.create_backup(["execute.py"])
        self.assertEqual(generate.call_count, 8)
        self.assertEqual(marker.read_text(encoding="utf-8"), "existing backup")
        self.assertEqual((workspace / "execute.py").read_text(encoding="utf-8"), "value = 1\n")


if __name__ == "__main__":
    unittest.main()
