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
        self.assertEqual(result.analysis["file_count"], 1)

    def test_analyze_patch_summarizes_multi_file_diff(self) -> None:
        self.write_file("a.py", "value = 1\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1,2 @@
-value = 1
+value = 2
+print(value)
diff --git a/new.py b/new.py
new file mode 100644
--- /dev/null
+++ b/new.py
@@ -0,0 +1 @@
+print('new')
"""
        analysis = self.workflow.analyze_patch(patch, allowed_paths=["a.py", "new.py"])

        self.assertEqual(analysis["file_count"], 2)
        self.assertEqual(analysis["total_additions"], 3)
        self.assertEqual(analysis["total_deletions"], 1)
        statuses = {item["path"]: item["status"] for item in analysis["files"]}
        self.assertEqual(statuses["a.py"], "modified")
        self.assertEqual(statuses["new.py"], "added")

    def test_check_blocks_private_config_files(self) -> None:
        self.write_file("committee_config.json", "{}\n")
        patch = """diff --git a/committee_config.json b/committee_config.json
--- a/committee_config.json
+++ b/committee_config.json
@@ -1 +1 @@
-{}
+{"api_key": "nope"}
"""
        result = self.workflow.check_patch(patch, allowed_paths=["committee_config.json"])

        self.assertFalse(result.ok)
        self.assertIn("private or configuration file", result.message)
        self.assertTrue(result.analysis["warnings"])

    def test_analyze_patch_warns_on_risky_added_lines(self) -> None:
        self.write_file("danger.py", "print('ok')\n")
        patch = """diff --git a/danger.py b/danger.py
--- a/danger.py
+++ b/danger.py
@@ -1 +1,2 @@
 print('ok')
+os.system('rm -rf temp')
"""
        result = self.workflow.check_patch(patch, allowed_paths=["danger.py"])

        self.assertTrue(result.ok, result.message)
        warnings = "\n".join(result.analysis["warnings"])
        self.assertIn("os.system", warnings)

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
        result = self.workflow.verify([], 'python -c "print(\'ok\')" && python -c "raise SystemExit(7)"')
        self.assertTrue(result["ok"], result["stderr"])
        self.assertIn("ok", result["stdout"])

    def test_session_records_events(self) -> None:
        session_id = self.workflow.start_session("fix thing", selected_paths=["a.py"])
        session_dir = Path(self.workflow.record_event(session_id, "checked", {"ok": True}))
        self.assertTrue((session_dir / "session.json").exists())
        self.assertTrue((session_dir / "events.jsonl").exists())
        self.assertTrue((session_dir / "summary.md").exists())

    def test_patch_manifest_requires_approval_to_apply(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        manifest = self.workflow.build_patch_manifest(patch, requirement="change a", allowed_paths=["a.py"])

        self.assertTrue(manifest["check"]["ok"])
        self.assertFalse(manifest["approved"])
        self.assertFalse(manifest["can_apply"])
        self.assertEqual(manifest["approval_state"], "awaiting_user_approval")

    def test_patch_manifest_is_apply_ready_after_approval(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        manifest = self.workflow.build_patch_manifest(
            patch, requirement="change a", allowed_paths=["a.py"], approved=True
        )

        self.assertTrue(manifest["check"]["ok"])
        self.assertTrue(manifest["approved"])
        self.assertTrue(manifest["can_apply"])
        self.assertEqual(manifest["risk_level"], "low")

    def test_patch_manifest_risk_level_high_when_check_blocked(self) -> None:
        self.write_file("committee_config.json", "{}\n")
        patch = """diff --git a/committee_config.json b/committee_config.json
--- a/committee_config.json
+++ b/committee_config.json
@@ -1 +1 @@
-{}
+{"api_key": "nope"}
"""
        manifest = self.workflow.build_patch_manifest(
            patch,
            requirement="unsafe config change",
            allowed_paths=["committee_config.json"],
            approved=True,
        )

        self.assertFalse(manifest["check"]["ok"])
        self.assertFalse(manifest["can_apply"])
        self.assertEqual(manifest["risk_level"], "high")
        self.assertTrue(manifest["risk_reasons"])

    def test_patch_manifest_written_to_session(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        session_id = self.workflow.start_session("change a", selected_paths=["a.py"])
        manifest = self.workflow.build_patch_manifest(patch, requirement="change a", allowed_paths=["a.py"])
        paths = self.workflow.write_patch_manifest(session_id, manifest)

        self.assertTrue(Path(paths["manifest_path"]).exists())
        self.assertTrue(Path(paths["summary_path"]).exists())
        self.assertIn("Patch Manifest", Path(paths["summary_path"]).read_text(encoding="utf-8"))

    def test_patch_manifest_verification_plan_for_python_files(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        manifest = self.workflow.build_patch_manifest(patch, requirement="change a", allowed_paths=["a.py"])
        commands = [step["command"] for step in manifest["verification_plan"]]

        self.assertTrue(any("py_compile" in command for command in commands))

    def test_patch_pipeline_plan_tracks_review_and_approval_state(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        manifest = self.workflow.build_patch_manifest(patch, requirement="change a", allowed_paths=["a.py"])

        pipeline = self.workflow.build_patch_pipeline_plan(
            manifest,
            review_status="requested",
            work_order={"work_order_id": "wo-1", "target_version": "v1.8", "active_stage": "v1.8"},
        )

        statuses = {stage["name"]: stage["status"] for stage in pipeline["stages"]}
        self.assertEqual(pipeline["schema"], "phoenix_patch_pipeline_v1")
        self.assertEqual(pipeline["work_order"]["work_order_id"], "wo-1")
        self.assertEqual(statuses["check_diff"], "done")
        self.assertEqual(statuses["review"], "requested")
        self.assertEqual(statuses["approval"], "waiting")
        self.assertEqual(statuses["apply_patch"], "waiting")
        self.assertIn("Complete committee review", pipeline["next_action"])

    def test_patch_pipeline_plan_ready_for_verify_after_apply(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        manifest = self.workflow.build_patch_manifest(
            patch, requirement="change a", allowed_paths=["a.py"], approved=True
        )
        apply_result = {"ok": True, "message": "Patch applied.", "backup_dir": "backup", "touched_files": ["a.py"]}

        pipeline = self.workflow.build_patch_pipeline_plan(
            manifest,
            review_status="completed",
            apply_result=apply_result,
        )

        statuses = {stage["name"]: stage["status"] for stage in pipeline["stages"]}
        self.assertEqual(statuses["apply_patch"], "done")
        self.assertEqual(statuses["verify"], "ready")
        self.assertEqual(statuses["rollback"], "available")
        self.assertIn("Run verification", pipeline["next_action"])

    def test_patch_pipeline_plan_written_to_session(self) -> None:
        self.write_file("a.py", "print('a')\n")
        patch = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1 +1 @@
-print('a')
+print('changed')
"""
        session_id = self.workflow.start_session("change a", selected_paths=["a.py"])
        manifest = self.workflow.build_patch_manifest(patch, requirement="change a", allowed_paths=["a.py"])
        pipeline = self.workflow.build_patch_pipeline_plan(manifest, review_status="requested")

        paths = self.workflow.write_patch_pipeline_plan(session_id, pipeline)

        self.assertTrue(Path(paths["pipeline_path"]).exists())
        self.assertTrue(Path(paths["summary_path"]).exists())
        self.assertIn("Patch Pipeline", Path(paths["summary_path"]).read_text(encoding="utf-8"))

    def test_verification_failure_sample_written_to_session(self) -> None:
        session_id = self.workflow.start_session("repair failed verify", selected_paths=["broken.py"])
        verify_result = {
            "ok": False,
            "command": "python -m py_compile <touched .py files>",
            "stdout": "",
            "stderr": "SyntaxError: invalid syntax",
        }
        sample = self.workflow.build_verification_failure_sample(
            verify_result,
            touched_files=["broken.py"],
            requirement="Fix broken syntax.",
            work_order={"work_order_id": "wo-verify"},
        )

        paths = self.workflow.write_verification_failure_sample(session_id, sample)

        self.assertTrue(Path(paths["failure_path"]).exists())
        self.assertTrue(Path(paths["summary_path"]).exists())
        written = Path(paths["failure_path"]).read_text(encoding="utf-8")
        self.assertIn("phoenix_verification_failure_v1", written)
        self.assertIn("SyntaxError", written)
        self.assertIn("failure_files", written)


if __name__ == "__main__":
    unittest.main()
