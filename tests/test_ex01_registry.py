"""EX01 scope, pinned inputs and honest fixed-check outcomes."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration import ex01_registry as registry
from collaboration.domain import CollaborationError


class Ex01RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.original = (registry.fixture_root()/registry.ALLOWED_PATHS[0]).read_text(encoding="utf-8")

    def test_captured_sources_are_pinned_and_research_is_not_applicable(self):
        manifest = registry.fixture_manifest()
        self.assertEqual(set(manifest), set(registry.RUNTIME_FILES))
        for name, expected in registry.SOURCE_HASHES.items():
            self.assertEqual(manifest[name]["sha256"], expected)
        spec = registry.spec()
        self.assertEqual(spec["allowed_paths"], list(registry.ALLOWED_PATHS))
        self.assertEqual(spec["backtest"]["status"], "not_applicable")
        self.assertFalse(spec["data"]["raw_market_data_included"])
        self.assertFalse(spec["agent_workspace_enabled"])
        self.assertEqual(spec["known_remaining_issues"][:2], ["EX02", "EX03"])

    def test_changed_dependency_or_provenance_is_rejected(self):
        alternate = self.base/"source"
        copied = alternate/"fixtures"/registry.ADAPTER_ID
        shutil.copytree(registry.fixture_root(), copied)
        engine = copied/"osc_optimizer/src/osc_optimizer/mr_structure/engine.py"
        engine.write_bytes(engine.read_bytes()+b"\n# altered\n")
        with self.assertRaises(CollaborationError):
            registry.fixture_manifest(alternate)
        shutil.copyfile(registry.fixture_root()/"osc_optimizer/src/osc_optimizer/mr_structure/engine.py",engine)
        (copied/"provenance.json").write_text("{}",encoding="utf-8")
        with self.assertRaises(CollaborationError):
            registry.fixture_manifest(alternate)

    def test_original_source_check_is_read_only_and_detects_drift(self):
        source = self.base/"original"
        for name in registry.SOURCE_HASHES:
            path = source/name
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(registry.fixture_root()/name,path)
        with patch.object(registry,"SOURCE_ROOT",source):
            self.assertTrue(registry.verify_original_source()["read_only"])
            path = source/registry.ALLOWED_PATHS[0]
            path.write_bytes(path.read_bytes()+b"\n")
            with self.assertRaises(CollaborationError):
                registry.verify_original_source()

    def test_original_and_body_only_changes_pass_scope_guard(self):
        registry.validate_source(self.original)
        registry.validate_source(self.original.replace("exits first, then queued entries", "approved EX01 body",1))
        registry.validate_source("# coding: utf-8\n"+self.original)

    def test_scope_guard_rejects_imports_external_effects_and_noneditable_changes(self):
        candidates = (
            self.original.replace("events: list[dict] = []","import os\n    events: list[dict] = []",1),
            self.original.replace("events: list[dict] = []","open('outside','w')\n    events: list[dict] = []",1),
            self.original.replace("events: list[dict] = []","events: list[dict] = []; ctx.__class__",1),
            self.original.replace("events: list[dict] = []","events: list[dict] = []; eval('1')",1),
            self.original.replace("EPS = 1e-9","EPS = 1.0",1),
            self.original.replace("def run_day(state: AccountState, day: str, ctx: Context)","def run_day(state: AccountState, day: str, ctx: Context, extra=None)",1),
            self.original+"\nprint('changed')\n",
            "# coding: unicode_escape\n"+self.original,
        )
        for candidate in candidates:
            with self.subTest(source=candidate[:30]), self.assertRaises(CollaborationError):
                registry.validate_source(candidate)

    def run_harness(self, *, expected=None, command=None):
        output = self.base/"output"
        result = subprocess.run([sys.executable,"-I","-B",str(registry.fixture_root()/"run_pilot_checks.py"),
            command or registry.COMMAND_ID,expected or registry.SOURCE_HASHES[registry.ALLOWED_PATHS[0]],str(output)],
            capture_output=True,timeout=30)
        path = output/registry.RESULT_FILE
        receipt = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        return result,receipt

    def test_baseline_keeps_adjacent_regressions_and_fails_ex01_invariants(self):
        result,receipt = self.run_harness()
        self.assertEqual(result.returncode,1,result.stderr.decode(errors="replace"))
        self.assertEqual(receipt["checks"],registry.CHECK_COUNT)
        self.assertEqual(receipt["failed"],5)
        self.assertFalse(receipt["success"])
        self.assertTrue(all(item["passed"] for item in receipt["original_tests"]))
        self.assertEqual([item["name"] for item in receipt["original_tests"]],list(registry.ORIGINAL_TEST_NAMES))
        self.assertEqual([item["name"] for item in receipt["oracle_checks"]],list(registry.ORACLE_NAMES))
        failed = {item["name"] for item in receipt["oracle_checks"] if not item["passed"]}
        self.assertIn("ex01_high_cannot_fund_open",failed)
        self.assertIn("entry_precedes_intraday_sale",failed)
        self.assertIn("phase_order_matches_causality",failed)
        self.assertEqual(receipt["code_hash"],hashlib.sha256(self.original.encode("utf-8")).hexdigest())

    def test_wrong_hash_and_command_never_produce_success_receipt(self):
        for command, expected in (("unregistered",None),(None,"0"*64)):
            result,receipt = self.run_harness(command=command,expected=expected)
            self.assertEqual(result.returncode,2)
            self.assertIsNone(receipt)

    def test_command_and_environment_identity_include_adapter(self):
        self.assertEqual(len(registry.environment_hash()),64)
        self.assertEqual(len(registry.command_registry_hash()),64)
        from collaboration.pilot_registry import pilot_command_registry_hash, pilot_environment_hash
        self.assertNotEqual(registry.environment_hash(),pilot_environment_hash())
        self.assertNotEqual(registry.command_registry_hash(),pilot_command_registry_hash())


if __name__ == "__main__":
    unittest.main()
