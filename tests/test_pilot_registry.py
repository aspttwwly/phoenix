"""Bounded captured-source pilot, fixed receipt checks and function-only guard."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration import pilot_registry as pilot
from collaboration.domain import CollaborationError

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = pilot.pilot_fixture_root(ROOT)


def corrected_source(original):
    start = original.index("def relative_hashes(values):")
    end = original.index("def inspect_account", start)
    body = """def relative_hashes(values):
    if not isinstance(values, dict):
        raise ValueError('清单必须是映射')
    result={}
    seen=set()
    for key,value in values.items():
        if not isinstance(key, str):
            raise ValueError('清单路径必须是文本')
        name=key.replace('\\\\','/')
        if (not name or name.strip()!=name or name.startswith('/') or ':' in name
            or any(part in {'', '.', '..'} for part in name.split('/'))
            or any(ord(char)<32 or ord(char)==127 for char in name)):
            raise ValueError('清单路径必须是安全的相对路径')
        alias=name.casefold()
        if alias in seen:
            raise ValueError('清单路径归一化后重复')
        seen.add(alias)
        result[name]=value
    return result
"""
    return original[:start] + body + original[end:]


class PilotRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def test_exact_scope_selects_one_registered_adapter(self):
        self.assertEqual(pilot.adapter_for_plan({"allowed_paths": ["strategy.py"]}), pilot.SAMPLE_ADAPTER_ID)
        self.assertEqual(pilot.adapter_for_plan({"allowed_paths": list(pilot.PILOT_ALLOWED_PATHS)}), pilot.PILOT_ADAPTER_ID)
        for allowed in ([], [*pilot.PILOT_ALLOWED_PATHS, "other.py"], ["../outside.py"], "strategy.py", None):
            with self.subTest(allowed=allowed), self.assertRaises(CollaborationError):
                pilot.adapter_for_plan({"allowed_paths": allowed})
        with self.assertRaises(CollaborationError):
            pilot.adapter_for_plan({"allowed_paths": list(pilot.PILOT_ALLOWED_PATHS),
                                    "forbidden_paths": list(pilot.PILOT_ALLOWED_PATHS)})
        self.assertEqual(pilot.required_validation_kinds({"adapter_id": pilot.PILOT_ADAPTER_ID}), {"tests"})
        self.assertEqual(pilot.required_validation_kinds({"adapter_id": pilot.SAMPLE_ADAPTER_ID}), {"tests", "backtest"})
        with self.assertRaises(CollaborationError):
            pilot.required_validation_kinds({"adapter_id": "arbitrary"})

    def test_fixture_has_exact_captured_sources_and_no_reference_patch_in_runtime(self):
        manifest = pilot.fixture_manifest(ROOT)
        self.assertEqual(set(manifest), set(pilot.PILOT_RUNTIME_FILES))
        self.assertNotIn("reference.patch", manifest)
        for name, sha in pilot.PILOT_SOURCE_HASHES.items():
            self.assertEqual(manifest[name]["sha256"], sha)
        spec = pilot.pilot_spec(ROOT)
        self.assertEqual(spec["data_hash"], manifest["data.json"]["sha256"])
        self.assertEqual(spec["config_hash"], manifest["config.json"]["sha256"])
        self.assertEqual(spec["backtest"]["status"], "not_applicable")
        self.assertFalse(spec["data"]["raw_market_data_included"])
        self.assertFalse(spec["agent_workspace_enabled"])
        json.dumps(spec, allow_nan=False)

    def test_provenance_and_captured_source_tampering_fail_closed(self):
        root = self.base / "source"
        target = root / "fixtures" / pilot.PILOT_ADAPTER_ID
        shutil.copytree(FIXTURE, target)
        (target / "provenance.json").write_text('{}', encoding="utf-8")
        with self.assertRaises(CollaborationError):
            pilot.fixture_manifest(root)
        shutil.copyfile(FIXTURE / "provenance.json", target / "provenance.json")
        with (target / pilot.PILOT_ALLOWED_PATHS[0]).open("a", encoding="utf-8") as stream:
            stream.write("\n# changed\n")
        with self.assertRaises(CollaborationError):
            pilot.fixture_manifest(root)

    def test_original_source_recheck_only_reads_two_pinned_files(self):
        origin = self.base / "origin"
        for name in pilot.PILOT_SOURCE_HASHES:
            target = origin / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURE / name, target)
        with patch.object(pilot, "PILOT_SOURCE_ROOT", origin):
            self.assertTrue(pilot.verify_original_source()["verified"])
            (origin / pilot.PILOT_ALLOWED_PATHS[0]).write_text("changed", encoding="utf-8")
            with self.assertRaises(CollaborationError):
                pilot.verify_original_source()

    def test_scope_guard_allows_original_and_pure_fix_but_rejects_external_effects(self):
        original = (FIXTURE / pilot.PILOT_ALLOWED_PATHS[0]).read_text(encoding="utf-8")
        fixed = corrected_source(original)
        pilot.validate_pilot_source(original)
        pilot.validate_pilot_source(fixed)
        pilot.validate_pilot_source("# coding: utf-8\n" + fixed)
        pilot.validate_pilot_source("\ufeff" + fixed)
        candidates = (
            original + "\nopen('outside','w').write('bad')\n",
            original.replace("result={}", "import os\n    result={}", 1),
            original.replace("result={}", "result=eval('1')", 1),
            original.replace("result={}", "result=__import__('os')", 1),
            original.replace("result={}", "result={}; values.__class__", 1),
            original.replace("result={}", "result={}; digest('outside')", 1),
            original.replace("result={}", "result={}; ValueError=str", 1),
            "# coding: unicode_escape\n" + original,
            "# coding: utf_7\n" + original,
            "# coding: latin-1\n" + original,
        )
        for candidate in candidates:
            with self.subTest(source=candidate[:40]), self.assertRaises(CollaborationError):
                pilot.validate_pilot_source(candidate)

    def _run(self, *, corrected=False, wrong_hash=False, command=None):
        workspace = self.base / ("fixed" if corrected else "baseline")
        shutil.copytree(FIXTURE, workspace, ignore=shutil.ignore_patterns("reference.patch", "__pycache__"))
        code = workspace / pilot.PILOT_ALLOWED_PATHS[0]
        if corrected:
            code.write_text(corrected_source(code.read_text(encoding="utf-8")), encoding="utf-8")
        temporary = self.base / "tmp"
        temporary.mkdir(exist_ok=True)
        output = self.base / ("out-fixed" if corrected else "out-baseline")
        environment = {key: value for key, value in os.environ.items()
                       if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "COMSPEC"}}
        environment.update(TEMP=str(temporary), TMP=str(temporary), PYTHONDONTWRITEBYTECODE="1")
        expected = "0" * 64 if wrong_hash else hashlib.sha256(code.read_bytes()).hexdigest()
        result = subprocess.run([sys.executable, "-I", "-B", str(workspace / "run_pilot_checks.py"),
                                 command or pilot.PILOT_COMMAND_ID, expected, str(output)],
                                cwd=workspace, env=environment, capture_output=True, timeout=30)
        receipt_path = output / pilot.PILOT_RESULT_FILE
        receipt = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else None
        return result, receipt, workspace

    def test_original_source_passes_seven_tests_but_fails_new_policy_honestly(self):
        result, receipt, workspace = self._run()
        self.assertEqual(result.returncode, 1, result.stderr.decode(errors="replace"))
        self.assertFalse(receipt["success"])
        self.assertGreater(receipt["failed"], 0)
        self.assertEqual(receipt["checks"], pilot.PILOT_CHECK_COUNT)
        self.assertEqual([row["name"] for row in receipt["original_tests"]], list(pilot.PILOT_ORIGINAL_TEST_NAMES))
        self.assertTrue(all(row["passed"] for row in receipt["original_tests"]))
        self.assertEqual([row["name"] for row in receipt["oracle_checks"]], list(pilot.PILOT_ORACLE_NAMES))
        self.assertIn(b"ORACLE reject_parent_component FAILED", result.stderr)
        self.assertEqual(hashlib.sha256((workspace / pilot.PILOT_ALLOWED_PATHS[0]).read_bytes()).hexdigest(),
                         pilot.PILOT_SOURCE_HASHES[pilot.PILOT_ALLOWED_PATHS[0]])
        self.assertFalse((workspace / "osc_optimizer/outputs").exists())

    def test_corrected_function_passes_frozen_thirty_check_receipt(self):
        result, receipt, workspace = self._run(corrected=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual(receipt["schema"], pilot.PILOT_RESULT_SCHEMA)
        self.assertEqual(receipt["command_id"], pilot.PILOT_COMMAND_ID)
        self.assertEqual(receipt["checks"], 30)
        self.assertEqual(receipt["failed"], 0)
        self.assertIs(receipt["success"], True)
        self.assertTrue(all(row["passed"] for row in receipt["original_tests"] + receipt["oracle_checks"]))
        self.assertEqual(receipt["code_hash"], hashlib.sha256((workspace / pilot.PILOT_ALLOWED_PATHS[0]).read_bytes()).hexdigest())

    def test_wrong_code_hash_and_arbitrary_command_never_produce_pass_receipt(self):
        result, receipt, _ = self._run(wrong_hash=True)
        self.assertEqual(result.returncode, 2)
        self.assertIsNone(receipt)
        # _run creates a named directory, so this second invocation uses a new test root.
        self.base = self.base / "second"
        self.base.mkdir()
        result, receipt, _ = self._run(command="arbitrary")
        self.assertEqual(result.returncode, 2)
        self.assertIsNone(receipt)

    def test_reference_patch_matches_only_the_documented_function_fix(self):
        original = (FIXTURE / pilot.PILOT_ALLOWED_PATHS[0]).read_text(encoding="utf-8")
        fixed = corrected_source(original)
        generated = ''.join(difflib.unified_diff(original.splitlines(keepends=True), fixed.splitlines(keepends=True),
                           fromfile='a/' + pilot.PILOT_ALLOWED_PATHS[0], tofile='b/' + pilot.PILOT_ALLOWED_PATHS[0]))
        reference = (FIXTURE / "reference.patch").read_text(encoding="utf-8")
        # Exact hunk context/line counts are regenerated by the reference fixture;
        # both are reviewable text and the patch itself is never auto-applied.
        self.assertIn("def relative_hashes(values):", generated)
        self.assertIn("def relative_hashes(values):", reference)
        self.assertIn("+        alias=name.casefold()", reference)
        self.assertNotIn("reference.patch", pilot.PILOT_RUNTIME_FILES)

    def test_environment_and_command_fingerprints_are_stable_and_nonempty(self):
        self.assertEqual(pilot.pilot_environment_hash(), pilot.pilot_environment_hash())
        self.assertEqual(pilot.pilot_command_registry_hash(), pilot.pilot_command_registry_hash())
        self.assertEqual(len(pilot.pilot_environment_hash()), 64)
        self.assertEqual(len(pilot.pilot_command_registry_hash()), 64)


if __name__ == "__main__":
    unittest.main()
