import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - only relevant outside the maintained runtime.
    yaml = None

from model_committee_patch import ControlledPatchWorkflow
from model_committee_patch_engine import (
    PatchEngineRouter,
    PatchMaterializer,
    extract_function_patch_candidates,
    extract_structured_patch_candidates,
)


class PatchMaterializerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        subprocess.run(["git", "init"], cwd=self.root, check=True, capture_output=True, text=True)
        self.workflow = ControlledPatchWorkflow(self.root)
        self.materializer = PatchMaterializer(self.root)
        self.router = PatchEngineRouter(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_file(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_function_patch_materializes_valid_local_diff(self) -> None:
        self.write_file(
            "strategy.py",
            "def score(value):\n    return value + 1\n\ndef untouched():\n    return 'same'\n",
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
            "class Runner:\n    def run(self):\n        return 'old'\n",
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

    def test_extract_candidates_ignore_committee_report_task_examples(self) -> None:
        prompt_example = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "relative/path.py",
                    "symbol": "example",
                    "replacement": "def example():\n    pass\n",
                }
            ],
        }
        actual_payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "strategy.py",
                    "symbol": "target",
                    "replacement": "def target():\n    return 2\n",
                }
            ],
        }
        text = (
            "# Phoenix Committee Report\n\n"
            "## Task\n\n"
            "Return this example format, but do not copy it:\n"
            "```json\n" + json.dumps(prompt_example) + "\n```\n\n"
            "## Committee Outputs\n\n"
            "### model / Code Reviewer\n\n"
            "```json\n" + json.dumps(actual_payload) + "\n```\n"
        )

        candidates = extract_function_patch_candidates(text)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["edits"][0]["file"], "strategy.py")

    def test_extract_candidates_do_not_materialize_report_prompt_example_only(self) -> None:
        prompt_example = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "relative/path.py",
                    "symbol": "example",
                    "replacement": "def example():\n    pass\n",
                }
            ],
        }
        text = (
            "# Phoenix Committee Report\n\n"
            "## Task\n\n"
            "Prompt example:\n"
            "```json\n" + json.dumps(prompt_example) + "\n```\n\n"
            "## Committee Outputs\n\n"
            "No patch payload was returned.\n"
        )

        candidates = extract_function_patch_candidates(text)

        self.assertEqual(candidates, [])

    def test_extract_candidates_use_latest_committee_outputs_in_nested_reports(self) -> None:
        nested_payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "nested_plan.py",
                    "symbol": "old",
                    "replacement": "def old():\n    return 1\n",
                }
            ],
        }
        prompt_example = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "relative/path.py",
                    "symbol": "example",
                    "replacement": "def example():\n    pass\n",
                }
            ],
        }
        actual_payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "strategy.py",
                    "symbol": "target",
                    "replacement": "def target():\n    return 2\n",
                }
            ],
        }
        text = (
            "# Phoenix Committee Report\n\n"
            "## Task\n\n"
            "Controller plan confirmed by the user:\n"
            "# Phoenix Committee Report\n\n"
            "## Committee Outputs\n\n"
            "```json\n" + json.dumps(nested_payload) + "\n```\n\n"
            "Patch format example:\n"
            "```json\n" + json.dumps(prompt_example) + "\n```\n\n"
            "## Committee Outputs\n\n"
            "```json\n" + json.dumps(actual_payload) + "\n```\n"
        )

        candidates = extract_function_patch_candidates(text)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["edits"][0]["file"], "strategy.py")

    def test_router_materializes_first_valid_structured_payload_from_text(self) -> None:
        self.write_file("strategy.py", "def target():\n    return 1\n")
        bad_payload = {"schema": "phoenix_unknown_patch_v1", "edits": []}
        good_payload = {
            "schema": "phoenix_function_patch_v1",
            "edits": [
                {
                    "file": "strategy.py",
                    "symbol": "target",
                    "replacement": "def target():\n    return 2\n",
                }
            ],
        }
        text = (
            "First candidate:\n```json\n"
            + json.dumps(bad_payload)
            + "\n```\nSecond candidate:\n```json\n"
            + json.dumps(good_payload)
            + "\n```\n"
        )

        result = self.router.materialize_from_text(text, allowed_paths=["strategy.py"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "function_replace")
        self.assertEqual(result.source_index, 1)
        self.assertEqual(result.candidate_count, 2)
        self.assertEqual(len(result.attempts or []), 2)
        self.assertIn("return 2", result.diff)

    def test_router_reports_no_structured_payload_before_diff_fallback(self) -> None:
        result = self.router.materialize_from_text("```diff\nnot structured\n```", allowed_paths=["a.py"])

        self.assertFalse(result.ok)
        self.assertEqual(result.candidate_count, 0)
        self.assertIn("No structured patch payload", result.message)

    def test_structured_edit_replace_materializes_valid_local_diff(self) -> None:
        self.write_file("config.py", "LIMIT = 10\nNAME = 'old'\n")
        payload = {
            "schema": "phoenix_structured_edit_v1",
            "edits": [
                {
                    "file": "config.py",
                    "operation": "replace",
                    "target": "LIMIT = 10\n",
                    "replacement": "LIMIT = 12\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["config.py"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "structured_edit_json")
        check = self.workflow.check_patch(result.diff, allowed_paths=["config.py"])
        self.assertTrue(check.ok, check.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["config.py"])
        self.assertTrue(apply.ok, apply.message)
        self.assertIn("LIMIT = 12", (self.root / "config.py").read_text(encoding="utf-8"))

    def test_structured_edit_insert_and_delete_apply_in_order(self) -> None:
        self.write_file("notes.txt", "alpha\nbeta\ngamma\n")
        payload = {
            "schema": "phoenix_structured_edit_v1",
            "edits": [
                {
                    "file": "notes.txt",
                    "operation": "insert_after",
                    "anchor": "alpha\n",
                    "insert": "inserted\n",
                },
                {
                    "file": "notes.txt",
                    "operation": "delete",
                    "target": "beta\n",
                },
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["notes.txt"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["notes.txt"])
        self.assertTrue(apply.ok, apply.message)
        self.assertEqual((self.root / "notes.txt").read_text(encoding="utf-8"), "alpha\ninserted\ngamma\n")

    def test_structured_edit_requires_occurrence_for_ambiguous_target(self) -> None:
        self.write_file("dupe.txt", "flag = false\nflag = false\n")
        payload = {
            "schema": "phoenix_structured_edit_v1",
            "edits": [
                {
                    "file": "dupe.txt",
                    "operation": "replace",
                    "target": "flag = false\n",
                    "replacement": "flag = true\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["dupe.txt"])

        self.assertFalse(result.ok)
        self.assertIn("ambiguous", result.message)

    def test_structured_edit_occurrence_selects_specific_match(self) -> None:
        self.write_file("dupe.txt", "flag = false\nflag = false\n")
        payload = {
            "schema": "phoenix_structured_edit_v1",
            "edits": [
                {
                    "file": "dupe.txt",
                    "operation": "replace",
                    "target": "flag = false\n",
                    "replacement": "flag = true\n",
                    "occurrence": 2,
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["dupe.txt"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["dupe.txt"])
        self.assertTrue(apply.ok, apply.message)
        self.assertEqual((self.root / "dupe.txt").read_text(encoding="utf-8"), "flag = false\nflag = true\n")

    def test_structured_edit_blocks_invalid_python_before_diff(self) -> None:
        self.write_file("script.py", "def target():\n    return 1\n")
        payload = {
            "schema": "phoenix_structured_edit_v1",
            "edits": [
                {
                    "file": "script.py",
                    "operation": "replace",
                    "target": "    return 1\n",
                    "replacement": "    return (\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["script.py"])

        self.assertFalse(result.ok)
        self.assertIn("invalid Python syntax", result.message)
        self.assertFalse(result.diff)

    def test_structured_edit_blocks_files_outside_allowed_paths(self) -> None:
        self.write_file("a.txt", "alpha\n")
        payload = {
            "schema": "phoenix_structured_edit_v1",
            "edits": [
                {
                    "file": "a.txt",
                    "operation": "replace",
                    "target": "alpha\n",
                    "replacement": "beta\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["other.txt"])

        self.assertFalse(result.ok)
        self.assertIn("outside selected editable set", result.message)

    def test_router_materializes_structured_edit_from_text(self) -> None:
        self.write_file("a.txt", "alpha\n")
        payload = {
            "schema": "phoenix_structured_edit_v1",
            "edits": [
                {
                    "file": "a.txt",
                    "operation": "insert_before",
                    "anchor": "alpha\n",
                    "insert": "zero\n",
                }
            ],
        }
        text = "```json\n" + json.dumps(payload) + "\n```\n"

        result = self.router.materialize_from_text(text, allowed_paths=["a.txt"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "structured_edit_json")
        self.assertIn("+zero", result.diff)

    def test_config_edit_sets_json_value_with_parser(self) -> None:
        self.write_file(
            "settings.json",
            json.dumps({"models": {"deepseek": {"timeout": 30}}, "features": ["patch"]}, indent=2) + "\n",
        )
        payload = {
            "schema": "phoenix_config_edit_v1",
            "edits": [
                {
                    "file": "settings.json",
                    "kind": "config_parser_edit",
                    "operation": "set",
                    "path": ["models", "deepseek", "timeout"],
                    "expected": 30,
                    "value": 45,
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["settings.json"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "config_parser_edit")
        check = self.workflow.check_patch(result.diff, allowed_paths=["settings.json"])
        self.assertTrue(check.ok, check.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["settings.json"])
        self.assertTrue(apply.ok, apply.message)
        data = json.loads((self.root / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(data["models"]["deepseek"]["timeout"], 45)

    def test_config_edit_create_missing_append_and_delete_json(self) -> None:
        self.write_file("settings.json", json.dumps({"features": ["patch"], "legacy": True}, indent=2) + "\n")
        payload = {
            "schema": "phoenix_config_edit_v1",
            "edits": [
                {
                    "file": "settings.json",
                    "operation": "set",
                    "path": ["routing", "enabled"],
                    "value": True,
                    "create_missing": True,
                },
                {
                    "file": "settings.json",
                    "operation": "append",
                    "path": ["features"],
                    "value": "config_parser",
                },
                {
                    "file": "settings.json",
                    "operation": "delete",
                    "path": ["legacy"],
                },
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["settings.json"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["settings.json"])
        self.assertTrue(apply.ok, apply.message)
        data = json.loads((self.root / "settings.json").read_text(encoding="utf-8"))
        self.assertTrue(data["routing"]["enabled"])
        self.assertEqual(data["features"], ["patch", "config_parser"])
        self.assertNotIn("legacy", data)

    def test_config_edit_expected_mismatch_blocks_before_diff(self) -> None:
        self.write_file("settings.json", json.dumps({"timeout": 30}, indent=2) + "\n")
        payload = {
            "schema": "phoenix_config_edit_v1",
            "edits": [
                {
                    "file": "settings.json",
                    "operation": "set",
                    "path": ["timeout"],
                    "expected": 20,
                    "value": 45,
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["settings.json"])

        self.assertFalse(result.ok)
        self.assertIn("expected value mismatch", result.message)
        self.assertFalse(result.diff)

    @unittest.skipIf(yaml is None, "PyYAML is required for YAML parser edit tests.")
    def test_config_edit_yaml_set_and_append_with_parser(self) -> None:
        self.write_file(
            "settings.yaml",
            "models:\n  - name: deepseek\n    enabled: false\nflags:\n  - patch\n",
        )
        payload = {
            "schema": "phoenix_config_edit_v1",
            "edits": [
                {
                    "file": "settings.yaml",
                    "operation": "set",
                    "path": ["models", 0, "enabled"],
                    "expected": False,
                    "value": True,
                },
                {
                    "file": "settings.yaml",
                    "operation": "append",
                    "path": ["flags"],
                    "value": "config_parser",
                },
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["settings.yaml"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["settings.yaml"])
        self.assertTrue(apply.ok, apply.message)
        data = yaml.safe_load((self.root / "settings.yaml").read_text(encoding="utf-8"))
        self.assertTrue(data["models"][0]["enabled"])
        self.assertEqual(data["flags"], ["patch", "config_parser"])

    def test_config_edit_blocks_unsupported_file_type(self) -> None:
        self.write_file("settings.toml", "timeout = 30\n")
        payload = {
            "schema": "phoenix_config_edit_v1",
            "edits": [
                {
                    "file": "settings.toml",
                    "operation": "set",
                    "path": ["timeout"],
                    "value": 45,
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["settings.toml"])

        self.assertFalse(result.ok)
        self.assertIn("only supports .json, .yaml, and .yml", result.message)

    def test_router_materializes_config_edit_from_text(self) -> None:
        self.write_file("settings.json", json.dumps({"timeout": 30}, indent=2) + "\n")
        payload = {
            "schema": "phoenix_config_edit_v1",
            "edits": [
                {
                    "file": "settings.json",
                    "operation": "set",
                    "path": "timeout",
                    "value": 45,
                }
            ],
        }
        text = "```json\n" + json.dumps(payload) + "\n```\n"

        result = self.router.materialize_from_text(text, allowed_paths=["settings.json"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "config_parser_edit")
        self.assertIn('+  "timeout": 45', result.diff)

    def test_text_block_replaces_markdown_section(self) -> None:
        self.write_file(
            "README.md",
            "# Title\n\nIntro.\n\n## Usage\n\nOld usage.\n\n## Notes\n\nKeep this.\n",
        )
        payload = {
            "schema": "phoenix_text_block_edit_v1",
            "edits": [
                {
                    "file": "README.md",
                    "kind": "text_block_edit",
                    "operation": "replace_section",
                    "heading": "## Usage",
                    "replacement": "## Usage\n\nNew usage.\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["README.md"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "text_block_edit")
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["README.md"])
        self.assertTrue(apply.ok, apply.message)
        text = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertIn("New usage.", text)
        self.assertIn("## Notes\n\nKeep this.", text)

    def test_text_block_replaces_marker_body_and_preserves_markers(self) -> None:
        self.write_file(
            "notes.txt",
            "Alpha\n<!-- START phoenix -->\nold body\n<!-- END phoenix -->\nOmega\n",
        )
        payload = {
            "schema": "phoenix_text_block_edit_v1",
            "edits": [
                {
                    "file": "notes.txt",
                    "operation": "replace_between_markers",
                    "start_marker": "<!-- START phoenix -->",
                    "end_marker": "<!-- END phoenix -->",
                    "replacement": "new body\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["notes.txt"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["notes.txt"])
        self.assertTrue(apply.ok, apply.message)
        self.assertEqual(
            (self.root / "notes.txt").read_text(encoding="utf-8"),
            "Alpha\n<!-- START phoenix -->\nnew body\n<!-- END phoenix -->\nOmega\n",
        )

    def test_text_block_requires_occurrence_for_repeated_heading(self) -> None:
        self.write_file(
            "README.md",
            "# One\n\n## Item\nA\n\n# Two\n\n## Item\nB\n",
        )
        payload = {
            "schema": "phoenix_text_block_edit_v1",
            "edits": [
                {
                    "file": "README.md",
                    "operation": "replace_section",
                    "heading": "## Item",
                    "replacement": "## Item\nC\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["README.md"])

        self.assertFalse(result.ok)
        self.assertIn("ambiguous", result.message)

    def test_text_block_occurrence_selects_repeated_heading(self) -> None:
        self.write_file(
            "README.md",
            "# One\n\n## Item\nA\n\n# Two\n\n## Item\nB\n",
        )
        payload = {
            "schema": "phoenix_text_block_edit_v1",
            "edits": [
                {
                    "file": "README.md",
                    "operation": "replace_section",
                    "heading": "## Item",
                    "occurrence": 2,
                    "replacement": "## Item\nC\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["README.md"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["README.md"])
        self.assertTrue(apply.ok, apply.message)
        text = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Item\nA\n", text)
        self.assertIn("## Item\nC\n", text)
        self.assertNotIn("## Item\nB\n", text)

    def test_text_block_blocks_unsupported_file_type(self) -> None:
        self.write_file("script.py", "print('hello')\n")
        payload = {
            "schema": "phoenix_text_block_edit_v1",
            "edits": [
                {
                    "file": "script.py",
                    "operation": "replace_block",
                    "target": "print('hello')\n",
                    "replacement": "print('bye')\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["script.py"])

        self.assertFalse(result.ok)
        self.assertIn("only supports plain document files", result.message)

    def test_router_materializes_text_block_from_text(self) -> None:
        self.write_file("README.md", "# Title\n\nOld body.\n")
        payload = {
            "schema": "phoenix_text_block_edit_v1",
            "edits": [
                {
                    "file": "README.md",
                    "operation": "replace_block",
                    "target": "Old body.\n",
                    "replacement": "New body.\n",
                }
            ],
        }
        text = "```json\n" + json.dumps(payload) + "\n```\n"

        result = self.router.materialize_from_text(text, allowed_paths=["README.md"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "text_block_edit")
        self.assertIn("+New body.", result.diff)

    def test_whole_file_replace_materializes_valid_python_file(self) -> None:
        self.write_file("script.py", "def run():\n    return 'old'\n")
        before = (self.root / "script.py").read_bytes().decode("utf-8")
        payload = {
            "schema": "phoenix_whole_file_replace_v1",
            "edits": [
                {
                    "file": "script.py",
                    "kind": "whole_file_replace",
                    "expected_sha256": hashlib.sha256(before.encode("utf-8")).hexdigest(),
                    "content": "def run():\n    return 'new'\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["script.py"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "whole_file_replace")
        self.assertIn("def run", result.diff)
        check = self.workflow.check_patch(result.diff, allowed_paths=["script.py"])
        self.assertTrue(check.ok, check.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["script.py"])
        self.assertTrue(apply.ok, apply.message)
        self.assertIn("return 'new'", (self.root / "script.py").read_text(encoding="utf-8"))

    def test_whole_file_replace_can_create_file_when_explicit(self) -> None:
        payload = {
            "schema": "phoenix_whole_file_replace_v1",
            "edits": [
                {
                    "file": "generated.txt",
                    "operation": "replace_file",
                    "allow_create": True,
                    "content_lines": ["line one", "line two"],
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["generated.txt"])

        self.assertTrue(result.ok, result.message)
        self.assertIn("new file mode 100644", result.diff)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["generated.txt"])
        self.assertTrue(apply.ok, apply.message)
        self.assertEqual((self.root / "generated.txt").read_text(encoding="utf-8"), "line one\nline two\n")

    def test_whole_file_replace_blocks_missing_file_without_allow_create(self) -> None:
        payload = {
            "schema": "phoenix_whole_file_replace_v1",
            "edits": [
                {
                    "file": "missing.txt",
                    "content": "new\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["missing.txt"])

        self.assertFalse(result.ok)
        self.assertIn("does not exist without allow_create", result.message)
        self.assertFalse(result.diff)

    def test_whole_file_replace_blocks_invalid_python_before_diff(self) -> None:
        self.write_file("script.py", "def run():\n    return 'old'\n")
        payload = {
            "schema": "phoenix_whole_file_replace_v1",
            "edits": [
                {
                    "file": "script.py",
                    "content": "def run(:\n    return 'new'\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["script.py"])

        self.assertFalse(result.ok)
        self.assertIn("invalid generated text", result.message)
        self.assertFalse(result.diff)

    def test_whole_file_replace_blocks_expected_hash_mismatch(self) -> None:
        self.write_file("script.py", "def run():\n    return 'old'\n")
        payload = {
            "schema": "phoenix_whole_file_replace_v1",
            "edits": [
                {
                    "file": "script.py",
                    "expected_sha256": "0" * 64,
                    "content": "def run():\n    return 'new'\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["script.py"])

        self.assertFalse(result.ok)
        self.assertIn("expected_sha256 mismatch", result.message)

    def test_whole_file_replace_blocks_files_outside_allowed_paths(self) -> None:
        self.write_file("script.py", "def run():\n    return 'old'\n")
        payload = {
            "schema": "phoenix_whole_file_replace_v1",
            "edits": [
                {
                    "file": "script.py",
                    "content": "def run():\n    return 'new'\n",
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["other.py"])

        self.assertFalse(result.ok)
        self.assertIn("outside selected editable set", result.message)

    def test_router_materializes_whole_file_replace_from_text(self) -> None:
        self.write_file("README.md", "# Old\n")
        payload = {
            "schema": "phoenix_whole_file_replace_v1",
            "edits": [
                {
                    "file": "README.md",
                    "content": "# New\n\nGenerated body.\n",
                }
            ],
        }
        text = "```json\n" + json.dumps(payload) + "\n```\n"

        result = self.router.materialize_from_text(text, allowed_paths=["README.md"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "whole_file_replace")
        self.assertIn("+Generated body.", result.diff)

    def test_patch_task_queue_materializes_multi_file_stages(self) -> None:
        self.write_file("settings.json", json.dumps({"timeout": 30}, indent=2) + "\n")
        self.write_file("README.md", "# Title\n\n## Usage\n\nOld usage.\n")
        payload = {
            "schema": "phoenix_patch_task_queue_v1",
            "stages": [
                {
                    "stage_id": "config",
                    "description": "Update config first.",
                    "payload": {
                        "schema": "phoenix_config_edit_v1",
                        "edits": [
                            {
                                "file": "settings.json",
                                "operation": "set",
                                "path": ["timeout"],
                                "expected": 30,
                                "value": 45,
                            }
                        ],
                    },
                },
                {
                    "stage_id": "docs",
                    "description": "Update docs after config.",
                    "payload": {
                        "schema": "phoenix_text_block_edit_v1",
                        "edits": [
                            {
                                "file": "README.md",
                                "operation": "replace_section",
                                "heading": "## Usage",
                                "replacement": "## Usage\n\nNew usage.\n",
                            }
                        ],
                    },
                },
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["settings.json", "README.md"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "patch_task_queue")
        self.assertEqual([item["stage_id"] for item in result.attempts or []], ["config", "docs"])
        check = self.workflow.check_patch(result.diff, allowed_paths=["settings.json", "README.md"])
        self.assertTrue(check.ok, check.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["settings.json", "README.md"])
        self.assertTrue(apply.ok, apply.message)
        self.assertEqual(json.loads((self.root / "settings.json").read_text(encoding="utf-8"))["timeout"], 45)
        self.assertIn("New usage.", (self.root / "README.md").read_text(encoding="utf-8"))

    def test_patch_task_queue_stage_can_edit_prior_stage_new_file(self) -> None:
        payload = {
            "schema": "phoenix_patch_task_queue_v1",
            "stages": [
                {
                    "stage_id": "create",
                    "payload": {
                        "schema": "phoenix_whole_file_replace_v1",
                        "edits": [
                            {
                                "file": "generated.txt",
                                "allow_create": True,
                                "content": "alpha\nbeta\n",
                            }
                        ],
                    },
                },
                {
                    "stage_id": "refine",
                    "payload": {
                        "schema": "phoenix_structured_edit_v1",
                        "edits": [
                            {
                                "file": "generated.txt",
                                "operation": "replace",
                                "target": "beta\n",
                                "replacement": "gamma\n",
                            }
                        ],
                    },
                },
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["generated.txt"])

        self.assertTrue(result.ok, result.message)
        apply = self.workflow.apply_patch(result.diff, approved=True, allowed_paths=["generated.txt"])
        self.assertTrue(apply.ok, apply.message)
        self.assertEqual((self.root / "generated.txt").read_text(encoding="utf-8"), "alpha\ngamma\n")

    def test_patch_task_queue_blocks_failed_stage(self) -> None:
        self.write_file("settings.json", json.dumps({"timeout": 30}, indent=2) + "\n")
        payload = {
            "schema": "phoenix_patch_task_queue_v1",
            "stages": [
                {
                    "stage_id": "config",
                    "payload": {
                        "schema": "phoenix_config_edit_v1",
                        "edits": [
                            {
                                "file": "settings.json",
                                "operation": "set",
                                "path": ["timeout"],
                                "expected": 99,
                                "value": 45,
                            }
                        ],
                    },
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["settings.json"])

        self.assertFalse(result.ok)
        self.assertIn("stage failed: config", result.message)
        self.assertFalse(result.diff)

    def test_patch_task_queue_blocks_files_outside_allowed_paths(self) -> None:
        self.write_file("settings.json", json.dumps({"timeout": 30}, indent=2) + "\n")
        payload = {
            "schema": "phoenix_patch_task_queue_v1",
            "stages": [
                {
                    "stage_id": "config",
                    "payload": {
                        "schema": "phoenix_config_edit_v1",
                        "edits": [
                            {
                                "file": "settings.json",
                                "operation": "set",
                                "path": ["timeout"],
                                "value": 45,
                            }
                        ],
                    },
                }
            ],
        }

        result = self.router.materialize_payload(payload, allowed_paths=["other.json"])

        self.assertFalse(result.ok)
        self.assertIn("outside selected editable set", result.message)

    def test_router_materializes_patch_task_queue_from_text(self) -> None:
        self.write_file("README.md", "# Old\n")
        payload = {
            "schema": "phoenix_patch_task_queue_v1",
            "stages": [
                {
                    "stage_id": "rewrite",
                    "payload": {
                        "schema": "phoenix_whole_file_replace_v1",
                        "edits": [
                            {
                                "file": "README.md",
                                "content": "# New\n\nGenerated body.\n",
                            }
                        ],
                    },
                }
            ],
        }
        text = "```json\n" + json.dumps(payload) + "\n```\n"

        result = self.router.materialize_from_text(text, allowed_paths=["README.md"])

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.strategy, "patch_task_queue")
        self.assertIn("+Generated body.", result.diff)

    def test_structured_candidate_extractor_keeps_unsupported_schema_for_router_diagnostics(self) -> None:
        payload = {"schema": "phoenix_unknown_patch_v1", "edits": []}
        text = "```json\n" + json.dumps(payload) + "\n```\n"

        structured = extract_structured_patch_candidates(text)
        function_only = extract_function_patch_candidates(text)

        self.assertEqual(len(structured), 1)
        self.assertEqual(structured[0]["schema"], "phoenix_unknown_patch_v1")
        self.assertEqual(function_only, [])


if __name__ == "__main__":
    unittest.main()
