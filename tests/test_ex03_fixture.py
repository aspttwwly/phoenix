"""Frozen EX03 witnesses preserve the accepted parent and all 41 old invariants."""
from __future__ import annotations

import ast
import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "ex03"
PARENT_FIXTURE = ROOT / "fixtures" / "ex02"
PARENT_HASH = "8ba7ed694502eb31d17d168a44da5ae4e6182ad17c501932d172f4d0e37a764b"


def source(name="run_pilot_checks.py", directory=FIXTURE):
    return (directory / name).read_text(encoding="utf-8-sig")


def function(tree, name):
    return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)


def old_assertions(text):
    tree, result = ast.parse(text), {}
    for name in ("main", "factor_checks"):
        for node in ast.walk(function(tree, name)):
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if (isinstance(target, ast.Name) and target.id in ("original_results", "oracle_results")
                    and isinstance(node.value, ast.Dict)):
                for key, value in zip(node.value.keys, node.value.values):
                    result[key.value] = ast.dump(value, include_attributes=False)
            if (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                    and target.value.id == "results" and isinstance(target.slice, ast.Constant)):
                result[target.slice.value] = ast.dump(node.value, include_attributes=False)
    return result


class UnbindFixture(ast.NodeTransformer):
    """Remove only explicitly permitted positive-fixture binding additions."""

    def visit_Call(self, node):
        node = self.generic_visit(node)
        if isinstance(node.func, ast.Name) and node.func.id == "bound_intent":
            if len(node.args) != 1:
                raise AssertionError("Fixture binding must add only one row argument")
            node.func = ast.Name(id="dict", ctx=ast.Load())
            node.args = []
        return node


class Ex03FixtureTests(unittest.TestCase):
    def test_captured_sources_pin_the_exact_accepted_ex02_parent(self):
        provenance = json.loads(source("provenance.json"))
        expected = {
            "execute.py": PARENT_HASH,
            "contracts.py": "b998acba0d8892c11b239f6dfa146b01fd579dc696ff2fdf8c3b1f5c5cdb7c3c",
            "engine.py": "f8923ee5e776aa383ca04f431903662415173a813e538f177da93af4ea9376f4",
        }
        self.assertEqual(provenance["source_files"], expected)
        self.assertEqual(provenance["parent_adapter_id"], "mr_ex02_v1")
        self.assertEqual(provenance["parent_delivery_id"], "edel_1e7c499d636b48ab84e7d3cd81793011")
        self.assertEqual(provenance["parent_acceptance_id"], "acceptance_d2428b96efe54d599d271c21b9178fc3")
        for name, digest in expected.items():
            self.assertEqual(hashlib.sha256((FIXTURE / name).read_bytes()).hexdigest(), digest)
        self.assertEqual(len(list(FIXTURE.iterdir())), 7)
        self.assertTrue(all(path.is_file() and not path.is_symlink() for path in FIXTURE.iterdir()))

    def test_real_design_text_is_frozen_before_implementation(self):
        config, provenance = json.loads(source("config.json")), json.loads(source("provenance.json"))
        self.assertIs(config["draft"], False)
        self.assertIs(config["backtest_applicable"], False)
        self.assertEqual(config["editable_function"], "run_day")
        design = config["design"]
        self.assertEqual(design["job_id"], "cjob_9e79011b70b9407d9cfcdb17b0597033")
        self.assertEqual(design["text_sha256"], hashlib.sha256(design["text"].encode("utf-8")).hexdigest())
        self.assertEqual(design["text_sha256"], "f1012752cff22aa42cba4d57ee4ccb4304c72d4615f907ebf569c91526794d0e")
        self.assertEqual(provenance["design"], {key: value for key, value in design.items() if key != "text"})

    def test_all_41_inherited_boolean_assertions_are_identical(self):
        old = old_assertions(source(directory=PARENT_FIXTURE))
        current = old_assertions(source())
        self.assertEqual(len(old), 41)
        self.assertEqual(current, old)
        digest = hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()
        self.assertEqual(json.loads(source("provenance.json"))["inherited_assertion_ast_sha256"], digest)
        self.assertEqual(json.loads(source("config.json"))["regression_preservation"]["assertion_ast_sha256"], digest)

    def test_inherited_setup_changes_only_add_binding_metadata(self):
        old, current = ast.parse(source(directory=PARENT_FIXTURE)), ast.parse(source())
        self.assertEqual(
            ast.dump(function(old, "factor_checks"), include_attributes=False),
            ast.dump(UnbindFixture().visit(copy.deepcopy(function(current, "factor_checks"))), include_attributes=False),
        )
        old_scenario = function(function(old, "main"), "scenario")
        current_scenario = function(function(current, "main"), "scenario")
        self.assertEqual(ast.dump(old_scenario, include_attributes=False),
                         ast.dump(UnbindFixture().visit(copy.deepcopy(current_scenario)), include_attributes=False))
        additions = [node for node in ast.walk(current) if isinstance(node, ast.Call)
                     and isinstance(node.func, ast.Name) and node.func.id == "bound_intent"]
        # Four original positive setups plus the separate EX03 witness factory.
        self.assertEqual(len(additions), 5)

    def test_registry_names_cover_every_frozen_check(self):
        from collaboration import ex03_registry as registry

        tree = ast.parse(source())
        declared = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                        and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "EX03_ORACLES")
        names = ast.literal_eval(declared)
        self.assertEqual(names, registry.EX03_ORACLE_NAMES)
        self.assertEqual(len(names), 22)
        self.assertEqual(registry.CHECK_COUNT, 63)

    def test_parent_baseline_keeps_all_regressions_and_reproduces_ex03(self):
        with tempfile.TemporaryDirectory(prefix="ex3_", dir=ROOT / "proof") as output:
            result = subprocess.run([sys.executable, "-I", "-B", str(FIXTURE / "run_pilot_checks.py"),
                                     "mr_ex03_checks_v1", PARENT_HASH, output],
                                    capture_output=True, timeout=30, check=False)
            payload = json.loads((Path(output) / "pilot_result.json").read_text(encoding="utf-8"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(payload["checks"], 63)
        inherited = payload["original_tests"] + payload["oracle_checks"][:26]
        self.assertEqual(len(inherited), 41)
        self.assertTrue(all(item["passed"] for item in inherited))
        self.assertEqual(payload["failed"], 15)
        self.assertFalse(payload["success"])
        self.assertEqual(payload["code_hash"], PARENT_HASH)
        new = {item["name"]: item["passed"] for item in payload["oracle_checks"][26:]}
        self.assertFalse(new["ex03_changed_package_rejects_before_trade"])
        self.assertFalse(new["ex03_legacy_missing_binding_rejects"])
        self.assertFalse(new["ex03_wrong_package_month_revision_keeps_plan"])

    def test_unknown_command_and_code_hash_cannot_get_a_success_receipt(self):
        with tempfile.TemporaryDirectory(prefix="ex3_", dir=ROOT / "proof") as output:
            for command, digest in (("mr_ex02_checks_v1", PARENT_HASH), ("mr_ex03_checks_v1", "0" * 64)):
                result = subprocess.run([sys.executable, "-I", "-B", str(FIXTURE / "run_pilot_checks.py"),
                                         command, digest, output], capture_output=True, timeout=30, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertFalse((Path(output) / "pilot_result.json").exists())


if __name__ == "__main__":
    unittest.main()
