"""Frozen EX01 adapter: one captured run_day body and synthetic execution checks."""
from __future__ import annotations

import ast
import copy
import hashlib
import io
import json
import platform
import sys
import tokenize
from pathlib import Path

from .domain import CollaborationError, content_hash

ADAPTER_ID = "mr_ex01_v1"
COMMAND_ID = "mr_ex01_checks_v1"
RESULT_SCHEMA = "phoenix_mr_ex01_checks_v1"
RESULT_FILE = "pilot_result.json"
ALLOWED_PATHS = ("osc_optimizer/src/osc_optimizer/mr_paper/execute.py",)
SOURCE_ROOT = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation")
SOURCE_HASHES = {
    ALLOWED_PATHS[0]: "5eb8712baac9a50bf59a16ba50bb52f3a6db3d2dcb923da0864479ff1aa6f7e7",
    "osc_optimizer/src/osc_optimizer/mr_paper/contracts.py": "b998acba0d8892c11b239f6dfa146b01fd579dc696ff2fdf8c3b1f5c5cdb7c3c",
    "osc_optimizer/src/osc_optimizer/mr_structure/engine.py": "f8923ee5e776aa383ca04f431903662415173a813e538f177da93af4ea9376f4",
}
ORIGINAL_TEST_NAMES = (
    "normal_cash_entry", "pending_stop_open_proceeds", "old_position_tp1_only",
    "old_position_both_targets", "same_day_t1_no_sale", "close_stop_next_open",
    "same_day_replay_no_duplicate", "missing_bar_preserves_position", "cash_and_shares_conserved",
)
ORACLE_NAMES = (
    "ex01_high_cannot_fund_open", "ex01_low_cannot_fund_open", "ex01_high_low_open_invariant",
    "ex01_partial_intraday_proceeds_cannot_fund_open", "entry_precedes_intraday_sale",
    "phase_order_matches_causality",
)
CHECK_COUNT = len(ORIGINAL_TEST_NAMES) + len(ORACLE_NAMES)
RUNTIME_FILES = (*SOURCE_HASHES, "run_pilot_checks.py", "provenance.json", "data.json", "config.json", "README.md")


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fixture_root(source_root=None):
    return (Path(source_root) if source_root is not None else Path(__file__).resolve().parents[1]) / "fixtures" / ADAPTER_ID


def fixture_manifest(source_root=None):
    root = fixture_root(source_root)
    result = {}
    try:
        for name in RUNTIME_FILES:
            path = root / name
            if not path.is_file() or path.is_symlink():
                raise ValueError("missing or linked source")
            result[name] = {"sha256": _hash(path), "size_bytes": path.stat().st_size}
        if any(result[name]["sha256"] != expected for name, expected in SOURCE_HASHES.items()):
            raise ValueError("captured source changed")
        if json.loads((root / "provenance.json").read_text(encoding="utf-8"))["source_files"] != SOURCE_HASHES:
            raise ValueError("source provenance changed")
    except (OSError, ValueError, KeyError) as error:
        raise CollaborationError("ex01_fixture_invalid", "EX01 固定来源、依赖或检查资料无法核实。", 409) from error
    return result


def verify_original_source():
    observed = {}
    try:
        for name, expected in SOURCE_HASHES.items():
            path = SOURCE_ROOT / name
            if not path.is_file() or path.is_symlink():
                raise ValueError("missing or linked source")
            observed[name] = _hash(path)
            if observed[name] != expected:
                raise ValueError("source changed")
    except (OSError, ValueError) as error:
        raise CollaborationError("ex01_source_changed", "原 EX01 来源已变化或不可读，须重新核对基线。", 409) from error
    return {"verified": True, "read_only": True, "source_root": str(SOURCE_ROOT), "source_files": observed}


def command_registry_hash():
    return content_hash({"adapter_id": ADAPTER_ID, "command_id": COMMAND_ID,
        "argv": [str(Path(sys.executable).resolve()), "-I", "-B", "run_pilot_checks.py", COMMAND_ID, "<code_sha256>", "<output_dir>"],
        "harness_sha256": _hash(fixture_root() / "run_pilot_checks.py"),
        "check_names": [*ORIGINAL_TEST_NAMES, *ORACLE_NAMES], "result_schema": RESULT_SCHEMA,
        "dependency_scope": "pinned_original_helper_ast:cents,price,quantity,geometry"})


def environment_hash():
    from .pilot_isolation import trusted_runtime_fingerprint

    return content_hash({"adapter_id": ADAPTER_ID, "python_executable_sha256": _hash(sys.executable),
        "python_version": sys.version, "platform": sys.platform, "machine": platform.machine(),
        "registry_sha256": _hash(__file__), "credentials_inherited": False,
        "isolation_implementation_sha256": _hash(Path(__file__).with_name("pilot_isolation.py")),
        "trusted_runtime_fingerprint": trusted_runtime_fingerprint(),
        "source_policy": "only_run_day_body_without_external_effects_v1"})


def spec(source_root=None):
    from .pilot_isolation import trusted_runtime_fingerprint

    root, manifest = fixture_root(source_root), fixture_manifest(source_root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    data = json.loads((root / "data.json").read_text(encoding="utf-8"))
    return {"adapter_id": ADAPTER_ID, "name": "EX01 · 开盘资金因果修复", "objective": config["objective"],
        "success_criteria": config["success_criteria"], "allowed_paths": list(ALLOWED_PATHS),
        "forbidden_paths": [name for name in RUNTIME_FILES if name not in ALLOWED_PATHS],
        "source": {"source_root": str(SOURCE_ROOT), "source_files": dict(SOURCE_HASHES)},
        "files": manifest, "data": data, "config": config,
        "data_hash": manifest["data.json"]["sha256"], "config_hash": manifest["config.json"]["sha256"],
        "harness_sha256": manifest["run_pilot_checks.py"]["sha256"], "provenance_sha256": manifest["provenance.json"]["sha256"],
        "command_id": COMMAND_ID, "command_registry_hash": command_registry_hash(), "environment_hash": environment_hash(),
        "required_validation_kinds": ["tests"], "trusted_runtime_fingerprint": trusted_runtime_fingerprint(),
        "backtest": {"status": "not_applicable", "reason": "EX01 合成工程检查，不运行策略历史回测。"},
        "budget": {"max_runs": 60, "max_total_seconds": 3600, "per_run_seconds": 360},
        "execution_mode": "proposal_apply", "agent_workspace_enabled": False,
        "known_remaining_issues": ["EX02", "EX03", "其余 ACCEPT.md 问题"],
        "reference_patch_applied": False}


def validate_source(source_text):
    """Freeze every AST outside run_day and prohibit external effects inside it."""
    try:
        if not isinstance(source_text, str) or len(source_text.encode("utf-8")) > 100_000:
            raise ValueError("source size")
        encoding, _ = tokenize.detect_encoding(io.BytesIO(source_text.encode("utf-8")).readline)
        if encoding not in {"utf-8", "utf-8-sig"}:
            raise ValueError("source encoding")
        baseline = (fixture_root() / ALLOWED_PATHS[0]).read_bytes()
        if hashlib.sha256(baseline).hexdigest() != SOURCE_HASHES[ALLOWED_PATHS[0]]:
            raise ValueError("captured source changed")
        original, proposed = ast.parse(baseline.decode("utf-8-sig")), ast.parse(source_text.removeprefix("\ufeff"))
        originals = [n for n in original.body if isinstance(n, ast.FunctionDef) and n.name == "run_day"]
        functions = [n for n in proposed.body if isinstance(n, ast.FunctionDef) and n.name == "run_day"]
        if len(originals) != 1 or len(functions) != 1:
            raise ValueError("editable function missing")
        expected, candidate = copy.deepcopy(original), copy.deepcopy(proposed)
        for tree in (expected, candidate):
            next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_day").body = [ast.Pass()]
        if ast.dump(expected, include_attributes=False) != ast.dump(candidate, include_attributes=False):
            raise ValueError("module outside run_day changed")
        reference_nodes = [n for statement in originals[0].body for n in ast.walk(statement)]
        nodes = [n for statement in functions[0].body for n in ast.walk(statement)]
        if len(nodes) > 5000:
            raise ValueError("source complexity")
        assigned = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        argument_names = {arg.arg for arg in functions[0].args.args}
        reference_assigned = {n.id for n in reference_nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        external = {n.id for n in reference_nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} - reference_assigned - argument_names
        calls = {n.func.id for n in reference_nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        attributes = {n.attr for n in reference_nodes if isinstance(n, ast.Attribute)}
        if assigned.intersection(external | argument_names):
            raise ValueError("protected name rebound")
        forbidden = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.With, ast.AsyncWith,
                     ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.Await,
                     ast.Yield, ast.YieldFrom, ast.While, ast.Try)
        for node in nodes:
            if isinstance(node, forbidden):
                raise ValueError("effectful construct")
            if isinstance(node, ast.Name) and ("__" in node.id or node.id not in assigned | external | argument_names):
                raise ValueError("external name")
            if isinstance(node, ast.Attribute) and node.attr not in attributes:
                raise ValueError("external attribute")
            if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in calls
                    or isinstance(node.func, ast.Attribute) and node.func.attr in attributes):
                raise ValueError("unregistered call")
    except (OSError, SyntaxError, TypeError, ValueError) as error:
        raise CollaborationError("ex01_source_restricted", "EX01 仅允许修改 run_day 的受限执行逻辑；其余源码和依赖保持固定。", 409) from error

