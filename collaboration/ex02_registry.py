"""Flat EX02 capture, preserving the accepted EX01 parent and fixed checks."""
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

ADAPTER_ID = "mr_ex02_v1"
COMMAND_ID = "mr_ex02_checks_v1"
RESULT_SCHEMA = "phoenix_mr_ex02_checks_v1"
RESULT_FILE = "pilot_result.json"
ALLOWED_PATHS = ("execute.py",)
SOURCE_ROOT = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation")
PARENT_DELIVERY_ID = "edel_c7814cad1b214fad83b4edd81184c2f5"
PARENT_ACCEPTANCE_ID = "acceptance_ffdc51a4fe60439996b049e29aa44368"
PARENT_PATH = ".model_committee_backups/ex01/collaboration_data/engineering_workspaces/ews_2d7c9045c953ad62ea26b03c/osc_optimizer/src/osc_optimizer/mr_paper/execute.py"
SOURCE_HASHES = {
    "execute.py": "af2f565b1a3f7e39fad13a4a62202369e1ef0b7dbee26718272271ff47f31ce0",
    "contracts.py": "b998acba0d8892c11b239f6dfa146b01fd579dc696ff2fdf8c3b1f5c5cdb7c3c",
    "engine.py": "f8923ee5e776aa383ca04f431903662415173a813e538f177da93af4ea9376f4",
}
ORIGINAL_SOURCE_HASHES = {
    "osc_optimizer/src/osc_optimizer/mr_paper/execute.py": "5eb8712baac9a50bf59a16ba50bb52f3a6db3d2dcb923da0864479ff1aa6f7e7",
    "osc_optimizer/src/osc_optimizer/mr_paper/contracts.py": SOURCE_HASHES["contracts.py"],
    "osc_optimizer/src/osc_optimizer/mr_structure/engine.py": SOURCE_HASHES["engine.py"],
}
ORIGINAL_TEST_NAMES = (
    "normal_cash_entry", "pending_stop_open_proceeds", "old_position_tp1_only",
    "old_position_both_targets", "same_day_t1_no_sale", "close_stop_next_open",
    "same_day_replay_no_duplicate", "missing_bar_preserves_position", "cash_and_shares_conserved",
    "ex01_high_cannot_fund_open", "ex01_low_cannot_fund_open", "ex01_high_low_open_invariant",
    "ex01_partial_intraday_proceeds_cannot_fund_open", "entry_precedes_intraday_sale",
    "phase_order_matches_causality",
)
# Frozen against the real Sol design before DeepSeek implementation.
ORACLE_NAMES = (
    'ex02_factor_increase_no_false_loss_or_stop',
    'ex02_factor_decrease_no_false_profit_or_sale',
    'ex02_non_one_entry_factor',
    'ex02_unchanged_factor_control',
    'ex02_real_loss_still_stops_next_open',
    'ex02_pending_stop_normalized_open',
    'ex02_partial_tp1_normalized_basis',
    'ex02_remaining_tp2_after_factor_change',
    'ex02_both_targets_use_normalized_high',
    'ex02_multiple_factor_changes_do_not_compound',
    'ex02_adjusted_day_replay_is_idempotent',
    'ex02_input_bars_and_entry_basis_unchanged',
    'ex02_month_revision_uses_entry_factor',
    'ex02_pending_stop_survives_month_revision',
    'ex02_each_position_has_independent_basis',
    'ex02_new_entry_uses_raw_price_and_current_factor',
    'ex02_new_entry_survives_later_factor_change',
    'ex02_same_symbol_open_exit_then_raw_reentry',
    'ex02_one_bar_snapshot_per_symbol_per_day',
    'ex02_fees_cash_and_units_share_one_basis',
    'ex02_invalid_current_factor_rejected_atomically',
    'ex02_invalid_entry_factor_rejected_atomically',
    'ex02_all_factors_preflight_before_any_position_mutation',
    'ex02_invalid_factor_cannot_partially_apply_month_revision',
    'ex02_entry_and_signal_factor_preflight',
    'ex02_nonfinite_or_zero_scaled_prices_rejected_atomically',
)
CHECK_COUNT = len(ORIGINAL_TEST_NAMES) + len(ORACLE_NAMES)
RUNTIME_FILES = (*SOURCE_HASHES, "run_pilot_checks.py", "provenance.json", "data.json", "config.json")


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fixture_root(source_root=None):
    return (Path(source_root) if source_root is not None else Path(__file__).resolve().parents[1]) / "fixtures" / "ex02"


def fixture_manifest(source_root=None):
    root = fixture_root(source_root)
    try:
        result = {}
        for name in RUNTIME_FILES:
            path = root / name
            if not path.is_file() or path.is_symlink():
                raise ValueError("missing or linked capture")
            result[name] = {"sha256": _hash(path), "size_bytes": path.stat().st_size}
        if any(result[name]["sha256"] != value for name, value in SOURCE_HASHES.items()):
            raise ValueError("captured source changed")
        provenance = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
        if (provenance.get("source_files") != SOURCE_HASHES
                or provenance.get("parent_delivery_id") != PARENT_DELIVERY_ID
                or provenance.get("parent_acceptance_id") != PARENT_ACCEPTANCE_ID
                or provenance.get("parent_execute_sha256") != SOURCE_HASHES["execute.py"]
                or provenance.get("original_project") != str(SOURCE_ROOT)):
            raise ValueError("capture parent or provenance changed")
        return result
    except (OSError, ValueError, KeyError) as error:
        raise CollaborationError("ex02_fixture_invalid", "EX02 固定来源、父交付或检查资料无法核实。", 409) from error


def verify_original_source():
    observed = {}
    try:
        for name, expected in ORIGINAL_SOURCE_HASHES.items():
            path = SOURCE_ROOT / name
            if not path.is_file() or path.is_symlink():
                raise ValueError("missing or linked original")
            observed[name] = _hash(path)
            if observed[name] != expected:
                raise ValueError("original changed")
    except (OSError, ValueError) as error:
        raise CollaborationError("ex02_source_changed", "原工程来源已变化或不可读，须重新核对基线。", 409) from error
    return {"verified": True, "read_only": True, "source_root": str(SOURCE_ROOT), "source_files": observed}


def verify_parent_source(source_root=None):
    root = Path(source_root) if source_root is not None else Path(__file__).resolve().parents[1]
    path = root / PARENT_PATH
    if not path.is_file() or path.is_symlink() or _hash(path) != SOURCE_HASHES["execute.py"]:
        raise CollaborationError("ex02_parent_changed", "已验收 EX01 父交付无法核实；不得静默改换基线。", 409)
    return {"verified": True, "read_only": True, "delivery_id": PARENT_DELIVERY_ID,
            "acceptance_id": PARENT_ACCEPTANCE_ID, "execute_sha256": _hash(path)}


def helper_excerpt(source_root=None):
    path = fixture_root(source_root) / "engine.py"
    if _hash(path) != SOURCE_HASHES["engine.py"]:
        raise CollaborationError("ex02_fixture_invalid", "固定原始依赖已改变。", 409)
    source = path.read_text(encoding="utf-8-sig")
    names = ("cents", "price", "quantity", "geometry")
    nodes = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name in names]
    if tuple(node.name for node in nodes) != names:
        raise CollaborationError("ex02_fixture_invalid", "固定纯函数摘录范围无法核实。", 409)
    return "\n\n".join(ast.get_source_segment(source, node) for node in nodes)


def command_registry_hash():
    return content_hash({"adapter_id": ADAPTER_ID, "command_id": COMMAND_ID,
        "argv": [str(Path(sys.executable).resolve()), "-I", "-B", "run_pilot_checks.py", COMMAND_ID, "<code_sha256>", "<output_dir>"],
        "harness_sha256": _hash(fixture_root() / "run_pilot_checks.py"),
        "check_names": [*ORIGINAL_TEST_NAMES, *ORACLE_NAMES], "result_schema": RESULT_SCHEMA,
        "dependency_scope": "four_pinned_original_helper_asts", "flat_files": True})


def environment_hash():
    from .pilot_isolation import trusted_runtime_fingerprint

    return content_hash({"adapter_id": ADAPTER_ID, "python_executable_sha256": _hash(sys.executable),
        "python_version": sys.version, "platform": sys.platform, "machine": platform.machine(),
        "registry_sha256": _hash(__file__), "credentials_inherited": False,
        "isolation_implementation_sha256": _hash(Path(__file__).with_name("pilot_isolation.py")),
        "trusted_runtime_fingerprint": trusted_runtime_fingerprint(),
        "source_policy": "only_run_day_body_entry_factor_basis_and_atomic_validation_v1"})


def spec(source_root=None):
    from .pilot_isolation import trusted_runtime_fingerprint

    root, manifest = fixture_root(source_root), fixture_manifest(source_root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    data = json.loads((root / "data.json").read_text(encoding="utf-8"))
    return {"adapter_id": ADAPTER_ID, "name": "EX02 · 冻结复权基准修复", "objective": config["objective"],
        "success_criteria": config["success_criteria"], "allowed_paths": list(ALLOWED_PATHS),
        "forbidden_paths": [name for name in RUNTIME_FILES if name not in ALLOWED_PATHS],
        "source": {"source_root": str(SOURCE_ROOT), "original_source_files": dict(ORIGINAL_SOURCE_HASHES),
                   "captured_source_files": dict(SOURCE_HASHES), "parent_delivery_id": PARENT_DELIVERY_ID,
                   "parent_acceptance_id": PARENT_ACCEPTANCE_ID},
        "files": manifest, "data": data, "config": config,
        "data_hash": manifest["data.json"]["sha256"], "config_hash": manifest["config.json"]["sha256"],
        "harness_sha256": manifest["run_pilot_checks.py"]["sha256"], "provenance_sha256": manifest["provenance.json"]["sha256"],
        "command_id": COMMAND_ID, "command_registry_hash": command_registry_hash(), "environment_hash": environment_hash(),
        "required_validation_kinds": ["tests"], "trusted_runtime_fingerprint": trusted_runtime_fingerprint(),
        "backtest": {"status": "not_applicable", "reason": "EX02 合成归一化记账检查，不运行真实公司行动或历史策略回测。"},
        "budget": {"max_runs": 60, "max_total_seconds": 3600, "per_run_seconds": 360},
        "execution_mode": "proposal_apply", "agent_workspace_enabled": False,
        "known_remaining_issues": ["EX03", "真实公司行动股数与现金分红", "其余 ACCEPT.md 问题"],
        "reference_patch_applied": False, "layout": "flat source files inside the independent copy"}


def validate_source(source_text):
    """Freeze module AST outside run_day and admit only pure numeric validation."""
    try:
        if not isinstance(source_text, str) or len(source_text.encode("utf-8")) > 100_000:
            raise ValueError("source size")
        encoding, _ = tokenize.detect_encoding(io.BytesIO(source_text.encode("utf-8")).readline)
        if encoding not in {"utf-8", "utf-8-sig"}:
            raise ValueError("source encoding")
        baseline = (fixture_root() / "execute.py").read_bytes()
        if hashlib.sha256(baseline).hexdigest() != SOURCE_HASHES["execute.py"]:
            raise ValueError("captured source changed")
        original, proposed = ast.parse(baseline.decode("utf-8-sig")), ast.parse(source_text.removeprefix("\ufeff"))
        originals = [node for node in original.body if isinstance(node, ast.FunctionDef) and node.name == "run_day"]
        functions = [node for node in proposed.body if isinstance(node, ast.FunctionDef) and node.name == "run_day"]
        if len(originals) != 1 or len(functions) != 1:
            raise ValueError("editable function missing")
        expected, candidate = copy.deepcopy(original), copy.deepcopy(proposed)
        for tree in (expected, candidate):
            next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run_day").body = [ast.Pass()]
        if ast.dump(expected, include_attributes=False) != ast.dump(candidate, include_attributes=False):
            raise ValueError("module outside run_day changed")
        reference = [node for statement in originals[0].body for node in ast.walk(statement)]
        nodes = [node for statement in functions[0].body for node in ast.walk(statement)]
        if len(nodes) > 8000:
            raise ValueError("source complexity")
        assigned = {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        arguments = {arg.arg for arg in functions[0].args.args}
        old_assigned = {node.id for node in reference if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        external = ({node.id for node in reference if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
                    - old_assigned - arguments) | {"math", "ContractError", "isinstance", "type", "float", "int", "bool", "set", "all", "any"}
        calls = {node.func.id for node in reference if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        calls |= {"ContractError", "isinstance", "type", "float", "int", "bool", "set", "all", "any"}
        attributes = {node.attr for node in reference if isinstance(node, ast.Attribute)} | {"isfinite", "entry_factor"}
        if assigned.intersection(external | arguments):
            raise ValueError("protected name rebound")
        forbidden = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.With, ast.AsyncWith,
                     ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.Await,
                     ast.Yield, ast.YieldFrom, ast.While, ast.Try)
        for node in nodes:
            if isinstance(node, forbidden):
                raise ValueError("effectful construct")
            if isinstance(node, ast.Name) and ("__" in node.id or node.id not in assigned | external | arguments):
                raise ValueError("external name")
            if isinstance(node, ast.Attribute) and node.attr not in attributes:
                raise ValueError("external attribute")
            if isinstance(node, ast.Attribute) and "__" in node.attr and not (
                    node.attr == "__dict__" and isinstance(node.value, ast.Name) and node.value.id in {"fill", "signal", "order"}):
                raise ValueError("private introspection")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) and node.value.func.id == "type":
                raise ValueError("type introspection")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "type" and (len(node.args) != 1 or node.keywords):
                raise ValueError("dynamic type construction")
            if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in calls
                    or isinstance(node.func, ast.Attribute) and node.func.attr in attributes):
                raise ValueError("unregistered call")
    except (OSError, SyntaxError, TypeError, ValueError) as error:
        raise CollaborationError("ex02_source_restricted", "EX02 仅允许修改 run_day 的复权基准逻辑；其余源码和固定检查保持不变。", 409) from error
