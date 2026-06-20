import subprocess
import tempfile
import unittest
from pathlib import Path

from model_committee_patch import ControlledPatchWorkflow


class ControlledPatchWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        subprocess.run(["git", "init"], cwd=self.root, check=True, capture_output=True, text=True)
        self.workflow = ControlledPatchWorkflow(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_file(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_check_blocks_files_outside_selected_set(self) -> None:
        self.write_file("a.py", "print('a')\n")
        self.write_file("b.py", "print('b')\n")
        patch = """diff --git a/b.py b/b.py
--- a/b.py
+++ b/b.py
@@ -1 +1 @@
-print('b')
+print('changed')
"""
        result = self.workflow.check_patch(patch, allowed_paths=["a.py"])
        self.assertFalse(result.ok)
        self.assertIn("outside selected editable set", result.message)

    def test_apply_requires_approval(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        result = self.workflow.apply_patch(patch, approved=False, allowed_paths=["a.py"])
        self.assertFalse(result.ok)
        self.assertIn("not approved", result.message)

    def test_apply_and_rollback_new_file(self) -> None:
        patch = """diff --git a/new_file.py b/new_file.py
new file mode 100644
--- /dev/null
+++ b/new_file.py
@@ -0,0 +1 @@
+print('new')
"""
        result = self.workflow.apply_patch(patch, approved=True, allowed_paths=["new_file.py"])
        self.assertTrue(result.ok, result.message)
        self.assertTrue((self.root / "new_file.py").exists())

        rollback = self.workflow.rollback(result.backup_dir)
        self.assertTrue(rollback.ok, rollback.message)
        self.assertFalse((self.root / "new_file.py").exists())

    def test_apply_and_rollback_deleted_file(self) -> None:
        self.write_file("old_file.py", "print('old')\n")
        patch = """diff --git a/old_file.py b/old_file.py
deleted file mode 100644
--- a/old_file.py
+++ /dev/null
@@ -1 +0,0 @@
-print('old')
"""
        result = self.workflow.apply_patch(patch, approved=True, allowed_paths=["old_file.py"])
        self.assertTrue(result.ok, result.message)
        self.assertFalse((self.root / "old_file.py").exists())

        rollback = self.workflow.rollback(result.backup_dir)
        self.assertTrue(rollback.ok, rollback.message)
        self.assertEqual((self.root / "old_file.py").read_text(encoding="utf-8"), "print('old')\n")

    def test_apply_and_rollback_changed_file(self) -> None:
        self.write_file("changed.py", "value = 1\n")
        patch = """diff --git a/changed.py b/changed.py
--- a/changed.py
+++ b/changed.py
@@ -1 +1 @@
-value = 1
+value = 2
"""
        result = self.workflow.apply_patch(patch, approved=True, allowed_paths=["changed.py"])
        self.assertTrue(result.ok, result.message)
        self.assertEqual((self.root / "changed.py").read_text(encoding="utf-8"), "value = 2\n")

        rollback = self.workflow.rollback(result.backup_dir)
        self.assertTrue(rollback.ok, rollback.message)
        self.assertEqual((self.root / "changed.py").read_text(encoding="utf-8"), "value = 1\n")

    def test_verify_reports_compile_failure(self) -> None:
        self.write_file("broken.py", "def nope(:\n")
        result = self.workflow.verify(["broken.py"])
        self.assertFalse(result["ok"])
        self.assertIn("py_compile", result["command"])
        self.assertTrue(result["stderr"])

    def test_custom_verify_command_does_not_use_shell_chaining(self) -> None:
        result = self.workflow.verify([], "python -c \"print('ok')\" && python -c \"raise SystemExit(7)\"")
        self.assertTrue(result["ok"], result["stderr"])
        self.assertIn("ok", result["stdout"])

    def test_session_records_events(self) -> None:
        session_id = self.workflow.start_session("fix thing", selected_paths=["a.py"])
        session_dir = Path(self.workflow.record_event(session_id, "checked", {"ok": True}))
        self.assertTrue((session_dir / "session.json").exists())
        self.assertTrue((session_dir / "events.jsonl").exists())
        self.assertTrue((session_dir / "summary.md").exists())


if __name__ == "__main__":
    unittest.main()
