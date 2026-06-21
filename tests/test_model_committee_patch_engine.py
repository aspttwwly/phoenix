import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from model_committee_patch import ControlledPatchWorkflow
from model_committee_patch_engine import PatchMaterializer, extract_function_patch_candidates


class PatchMaterializerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        subprocess.run(["git", "init"], cwd=self.root, check=True, capture_output=True, text=True)
        self.workflow = ControlledPatchWorkflow(self.root)
        self.materializer = PatchMaterializer(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_file(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_function_patch_materializes_valid_local_diff(self) -> None:
        self.write_file(
            "strategy.py",
            "def score(value):\n"
            "    return value + 1\n"
            "\n"
            "def untouched():\n"
            "    return 'same'\n",
        )
        payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "strategy.py",
                    "symbol": "score",
                    "kind": "function_replace",
                    "replacement": "def score(value):\n    return value + 2\n",
                }
            ],
        }

        result = self.materializer.materialize_function_patch(payload, allowed_paths=["strategy.py"])

        self.assertTrue(result.ok, result.message)
        self.assertIn("diff --git a/strategy.py b/strategy.py", result.diff)
        check = self.workflow.check_patch(result.diff, allowed_paths=["strategy.py"])
        self.assertTrue(check.ok, check.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["strategy.py"])
        self.assertTrue(apply.ok, apply.message)
        self.assertIn("return value + 2", (self.root / "strategy.py").read_text(encoding="utf-8"))
        self.assertIn("def untouched", (self.root / "strategy.py").read_text(encoding="utf-8"))

    def test_method_replacement_adds_target_class_indentation_when_needed(self) -> None:
        self.write_file(
            "strategy.py",
            "class Runner:\n"
            "    def run(self):\n"
            "        return 'old'\n",
        )
        payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "strategy.py",
                    "symbol": "Runner.run",
                    "replacement": "def run(self):\n    return 'new'\n",
                }
            ],
        }

        result = self.materializer.materialize_function_patch(payload, allowed_paths=["strategy.py"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["strategy.py"])
        self.assertTrue(apply.ok, apply.message)
        text = (self.root / "strategy.py").read_text(encoding="utf-8")
        self.assertIn("    def run(self):", text)
        self.assertIn("        return 'new'", text)

    def test_syntax_error_in_replacement_is_blocked_before_diff_apply(self) -> None:
        self.write_file("broken.py", "def target():\n    return 1\n")
        payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "broken.py",
                    "symbol": "target",
                    "replacement": "def target(:\n    return 2\n",
                }
            ],
        }

        result = self.materializer.materialize_function_patch(payload, allowed_paths=["broken.py"])

        self.assertFalse(result.ok)
        self.assertIn("invalid Python syntax", result.message)
        self.assertFalse(result.diff)

    def test_function_patch_respects_allowed_paths(self) -> None:
        self.write_file("a.py", "def target():\n    return 1\n")
        payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "a.py",
                    "symbol": "target",
                    "replacement": "def target():\n    return 2\n",
                }
            ],
        }

        result = self.materializer.materialize_function_patch(payload, allowed_paths=["other.py"])

        self.assertFalse(result.ok)
        self.assertIn("outside selected editable set", result.message)

    def test_extract_function_patch_candidates_reads_fenced_json(self) -> None:
        payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "a.py",
                    "symbol": "target",
                    "replacement_lines": ["def target():", "    return 2"],
                }
            ],
        }
        text = "Notes\n```json\n" + json.dumps(payload) + "\n```\n"

        candidates = extract_function_patch_candidates(text)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["edits"][0]["symbol"], "target")


if __name__ == "__main__":
    unittest.main()
