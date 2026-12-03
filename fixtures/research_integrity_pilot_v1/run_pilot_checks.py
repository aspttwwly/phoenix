"""Frozen stdlib-only engineering checks; never invokes research audit/main."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import re
import sys
import traceback
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CODE = ROOT / "osc_optimizer/scripts/research_evidence_integrity.py"
TESTS = ROOT / "osc_optimizer/tests/test_research_evidence_integrity.py"
COMMAND = "research_integrity_checks_v1"
SCHEMA = "phoenix_research_integrity_checks_v1"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class EvidenceResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rows = []

    @staticmethod
    def name(test):
        return test.__class__.__name__ + "." + test._testMethodName

    def addSuccess(self, test):
        super().addSuccess(test)
        self.rows.append({"name": self.name(test), "passed": True})

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.rows.append({"name": self.name(test), "passed": False, "detail": "assertion failed"})

    def addError(self, test, err):
        super().addError(test, err)
        self.rows.append({"name": self.name(test), "passed": False, "detail": "test error"})

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.rows.append({"name": self.name(test), "passed": False, "detail": "skipped"})


def independent_checks(function):
    rows = []

    def check(name, assertion):
        try:
            if assertion() is not True:
                raise AssertionError("policy expectation did not hold")
            rows.append({"name": name, "passed": True})
        except Exception as error:
            rows.append({"name": name, "passed": False, "detail": type(error).__name__})
            print("ORACLE " + name + " FAILED: " + type(error).__name__, file=sys.stderr, flush=True)

    def rejects(value):
        try:
            function(value)
        except ValueError:
            return True
        return False

    def unchanged():
        value = {"alpha\\beta.csv": {"sha256": "x"}}
        before = copy.deepcopy(value)
        function(value)
        return value == before

    check("valid_posix", lambda: function({"alpha/beta.csv": "x"}) == {"alpha/beta.csv": "x"})
    check("valid_windows", lambda: function({"alpha\\beta.csv": "x"}) == {"alpha/beta.csv": "x"})
    check("empty_mapping", lambda: function({}) == {})
    check("preserve_values", lambda: function({"中文/summary.json": "a" * 64}) == {"中文/summary.json": "a" * 64})
    check("input_unchanged", unchanged)
    rejected = (
        ("reject_empty_path", {"": "x"}),
        ("reject_whitespace_path", {" ": "x"}),
        ("reject_posix_absolute", {"/outside.csv": "x"}),
        ("reject_windows_drive_absolute", {"C:/outside.csv": "x"}),
        ("reject_windows_drive_relative", {"C:outside.csv": "x"}),
        ("reject_unc", {"\\\\server\\share\\file.csv": "x"}),
        ("reject_parent_component", {"alpha/../outside.csv": "x"}),
        ("reject_windows_parent_component", {"alpha\\..\\outside.csv": "x"}),
        ("reject_dot_component", {"alpha/./file.csv": "x"}),
        ("reject_empty_component", {"alpha//file.csv": "x"}),
        ("reject_non_string_key", {3: "x"}),
        ("reject_non_mapping_list", []),
        ("reject_non_mapping_none", None),
        ("reject_duplicate_normalized", {"alpha/beta.csv": "x", "alpha\\beta.csv": "y"}),
        ("reject_nul", {"alpha/\u0000file.csv": "x"}),
        ("reject_colon", {"alpha/file.csv:stream": "x"}),
        ("reject_backslash_root", {"\\outside.csv": "x"}),
        ("reject_case_alias", {"alpha/FILE.csv": "x", "alpha/file.csv": "y"}),
    )
    for name, value in rejected:
        check(name, lambda value=value: rejects(value))
    return rows


def main():
    if len(sys.argv) != 4 or sys.argv[1] != COMMAND or not re.fullmatch(r"[a-f0-9]{64}", sys.argv[2]):
        print("Invalid fixed command or code fingerprint.", file=sys.stderr)
        return 2
    expected = sys.argv[2]
    actual = hashlib.sha256(CODE.read_bytes()).hexdigest()
    if actual != expected:
        print("Code fingerprint mismatch.", file=sys.stderr)
        return 2
    output = Path(sys.argv[3]).resolve()
    if output == ROOT or output.is_relative_to(ROOT / "osc_optimizer"):
        print("Output cannot overwrite pilot source or tests.", file=sys.stderr)
        return 2
    output.mkdir(parents=True, exist_ok=True)
    # The original tests use only synthetic TemporaryDirectory data. The worker
    # gives this process a private TEMP/TMP; no research source root is opened.
    original = []
    oracles = []
    try:
        load(CODE, "research_evidence_integrity")
        test_module = load(TESTS, "pilot_original_tests")
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=EvidenceResult).run(
            unittest.defaultTestLoader.loadTestsFromModule(test_module))
        original = sorted(result.rows, key=lambda row: row["name"])
        oracles = independent_checks(sys.modules["research_evidence_integrity"].relative_hashes)
    except Exception:
        traceback.print_exc(file=sys.stderr)
        original = [{"name": "harness_exception", "passed": False, "detail": "import or test execution failed"}]
    rows = original + oracles
    failed = sum(row["passed"] is not True for row in rows)
    success = failed == 0 and len(original) == 7 and len(oracles) == 23
    record = {"schema": SCHEMA, "command_id": COMMAND, "code_hash": actual,
              "checks": len(rows), "failed": failed, "success": success,
              "original_tests": original, "oracle_checks": oracles,
              "backtest": "not_applicable", "research_result": "not_applicable"}
    target = output / "pilot_result.json"
    temporary = output / "pilot_result.tmp"
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(record, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, target)
    print(json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False), flush=True)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
