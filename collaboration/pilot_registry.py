"""One captured engineering pilot; this is not a general Python sandbox."""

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

SAMPLE_ADAPTER_ID = "recoverable_sample_v1"
PILOT_ADAPTER_ID = "research_integrity_pilot_v1"
EX01_ADAPTER_ID = "mr_ex01_v1"
EX02_ADAPTER_ID = "mr_ex02_v1"
EX03_ADAPTER_ID = "mr_ex03_v1"
PILOT_COMMAND_ID = "research_integrity_checks_v1"
PILOT_RESULT_SCHEMA = "phoenix_research_integrity_checks_v1"
PILOT_RESULT_FILE = "pilot_result.json"
PILOT_ALLOWED_PATHS = ("osc_optimizer/scripts/research_evidence_integrity.py",)
PILOT_SOURCE_ROOT = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation")
PILOT_SOURCE_HASHES = {
    PILOT_ALLOWED_PATHS[0]: "7528e0b30c41df21afb3ffd533404b1cfe75ae5e4e90e34bd82acd78cfd5fdec",
    "osc_optimizer/tests/test_research_evidence_integrity.py": "6e2a3a5a647d4f7a379357f3d9ad25ae47013f07b127ffb8646dee32d81eaa5a",
}
PILOT_ORIGINAL_TEST_NAMES = (
    "EvidenceTests.test_accounting_failure_cannot_be_diagnosis_ready",
    "EvidenceTests.test_ambiguous_manifest_paths_fail_closed",
    "EvidenceTests.test_false_is_not_accepted_duplicate_attempts_and_bad_timing_fail",
    "EvidenceTests.test_future_export_requires_all_registered_accounts_and_hashes",
    "EvidenceTests.test_holdout_summary_stops_before_csv_open",
    "EvidenceTests.test_missing_dimension_and_wrong_schema_are_reported",
    "EvidenceTests.test_valid_zero_trade_account_is_not_a_gap",
)
PILOT_ORACLE_NAMES = (
    "valid_posix", "valid_windows", "empty_mapping", "preserve_values", "input_unchanged",
    "reject_empty_path", "reject_whitespace_path", "reject_posix_absolute",
    "reject_windows_drive_absolute", "reject_windows_drive_relative", "reject_unc",
    "reject_parent_component", "reject_windows_parent_component", "reject_dot_component",
    "reject_empty_component", "reject_non_string_key", "reject_non_mapping_list",
    "reject_non_mapping_none", "reject_duplicate_normalized", "reject_nul",
    "reject_colon", "reject_backslash_root", "reject_case_alias",
)
ORIGINAL_TEST_COUNT = len(PILOT_ORIGINAL_TEST_NAMES)
PILOT_ORACLE_COUNT = len(PILOT_ORACLE_NAMES)
PILOT_CHECK_COUNT = ORIGINAL_TEST_COUNT + PILOT_ORACLE_COUNT
PILOT_RUNTIME_FILES = (
    *PILOT_SOURCE_HASHES, "run_pilot_checks.py", "provenance.json", "data.json", "config.json", "README.md",
)


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pilot_fixture_root(source_root: str | Path | None = None) -> Path:
    root = Path(source_root) if source_root is not None else Path(__file__).resolve().parents[1]
    return root / "fixtures" / PILOT_ADAPTER_ID


def allowed_paths(adapter_id: str) -> tuple[str, ...]:
    if adapter_id == EX03_ADAPTER_ID:
        from .ex03_registry import ALLOWED_PATHS

        return ALLOWED_PATHS
    if adapter_id == EX02_ADAPTER_ID:
        from .ex02_registry import ALLOWED_PATHS

        return ALLOWED_PATHS
    if adapter_id == EX01_ADAPTER_ID:
        from .ex01_registry import ALLOWED_PATHS

        return ALLOWED_PATHS
    if adapter_id == PILOT_ADAPTER_ID:
        return PILOT_ALLOWED_PATHS
    if adapter_id == SAMPLE_ADAPTER_ID:
        return ("strategy.py",)
    raise CollaborationError("adapter_not_registered", "该工程适配器尚未登记。", 409)


def adapter_for_plan(content: dict) -> str:
    if not isinstance(content, dict):
        raise CollaborationError("pilot_scope_required", "需要精确登记工程允许文件。", 409)
    permitted = content.get("allowed_paths")
    forbidden = content.get("forbidden_paths", [])
    if not isinstance(forbidden, list) or any(not isinstance(name, str) for name in forbidden):
        raise CollaborationError("pilot_scope_required", "禁止文件清单格式无效。", 409)
    for adapter in (SAMPLE_ADAPTER_ID, PILOT_ADAPTER_ID, EX01_ADAPTER_ID, EX02_ADAPTER_ID, EX03_ADAPTER_ID):
        expected = list(allowed_paths(adapter))
        if adapter in {EX02_ADAPTER_ID, EX03_ADAPTER_ID}:
            if adapter == EX03_ADAPTER_ID:
                from .ex03_registry import RUNTIME_FILES
            else:
                from .ex02_registry import RUNTIME_FILES

            # A generic execute.py plan must never load this project's capture.
            # Match the explicitly named EX02/EX03 plan and its complete frozen scope.
            objective = content.get("objective")
            prefix = "EX03" if adapter == EX03_ADAPTER_ID else "EX02"
            named = (isinstance(objective, str) and objective.startswith(prefix)
                     and (len(objective) == 4 or objective[4] not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"))
            if not (named and len(forbidden) == len(RUNTIME_FILES) - len(expected)
                    and set(forbidden) == set(RUNTIME_FILES) - set(expected)):
                continue
        if permitted == expected and not set(expected).intersection(forbidden):
            return adapter
    raise CollaborationError("pilot_scope_required", "只支持精确登记的样例或单项目试点文件范围。", 409)


def required_validation_kinds(workspace: dict) -> set[str]:
    if is_engineering_pilot(workspace):
        return {"tests"}
    if workspace.get("adapter_id") == SAMPLE_ADAPTER_ID:
        return {"tests", "backtest"}
    raise CollaborationError("adapter_not_registered", "无法核实工作区适配器。", 409)


def is_engineering_pilot(workspace) -> bool:
    adapter = workspace.get("adapter_id") if isinstance(workspace, dict) else workspace
    return adapter in {PILOT_ADAPTER_ID, EX01_ADAPTER_ID, EX02_ADAPTER_ID, EX03_ADAPTER_ID}


def engineering_pilot_policy(adapter_id: str) -> dict:
    """Return only server-owned, fixed engineering registrations."""
    if adapter_id == EX03_ADAPTER_ID:
        from . import ex03_registry as registry

        return {
            "command_id": registry.COMMAND_ID, "result_schema": registry.RESULT_SCHEMA,
            "result_file": registry.RESULT_FILE, "check_count": registry.CHECK_COUNT,
            "original_tests": registry.ORIGINAL_TEST_NAMES, "oracle_checks": registry.ORACLE_NAMES,
            "environment_hash": registry.environment_hash, "command_registry_hash": registry.command_registry_hash,
            "spec": registry.spec,
        }
    if adapter_id == EX02_ADAPTER_ID:
        from . import ex02_registry as registry

        return {
            "command_id": registry.COMMAND_ID, "result_schema": registry.RESULT_SCHEMA,
            "result_file": registry.RESULT_FILE, "check_count": registry.CHECK_COUNT,
            "original_tests": registry.ORIGINAL_TEST_NAMES, "oracle_checks": registry.ORACLE_NAMES,
            "environment_hash": registry.environment_hash, "command_registry_hash": registry.command_registry_hash,
            "spec": registry.spec,
        }
    if adapter_id == EX01_ADAPTER_ID:
        from . import ex01_registry as registry

        return {
            "command_id": registry.COMMAND_ID, "result_schema": registry.RESULT_SCHEMA,
            "result_file": registry.RESULT_FILE, "check_count": registry.CHECK_COUNT,
            "original_tests": registry.ORIGINAL_TEST_NAMES, "oracle_checks": registry.ORACLE_NAMES,
            "environment_hash": registry.environment_hash, "command_registry_hash": registry.command_registry_hash,
            "spec": registry.spec,
        }
    if adapter_id == PILOT_ADAPTER_ID:
        return {
            "command_id": PILOT_COMMAND_ID, "result_schema": PILOT_RESULT_SCHEMA,
            "result_file": PILOT_RESULT_FILE, "check_count": PILOT_CHECK_COUNT,
            "original_tests": PILOT_ORIGINAL_TEST_NAMES, "oracle_checks": PILOT_ORACLE_NAMES,
            "environment_hash": pilot_environment_hash, "command_registry_hash": pilot_command_registry_hash,
            "spec": pilot_spec,
        }
    raise CollaborationError("adapter_not_registered", "工程执行适配器未登记。", 409)


def fixture_manifest(source_root: str | Path | None = None) -> dict:
    root = pilot_fixture_root(source_root)
    manifest = {}
    try:
        for relative in PILOT_RUNTIME_FILES:
            path = root / relative
            if path.is_symlink() or not path.is_file():
                raise OSError("missing or linked pilot input")
            manifest[relative] = {"sha256": _hash(path), "size_bytes": path.stat().st_size}
        if any(manifest[name]["sha256"] != digest for name, digest in PILOT_SOURCE_HASHES.items()):
            raise OSError("captured source changed")
        provenance = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
        if provenance.get("source_files") != PILOT_SOURCE_HASHES:
            raise OSError("provenance does not match pinned sources")
        return manifest
    except (OSError, ValueError, TypeError) as error:
        raise CollaborationError("pilot_fixture_invalid", "试点固定代码、测试或来源清单不能核实。", 409) from error


def verify_original_source() -> dict:
    """Read only the two pinned engineering files, never data or research outputs."""
    observed = {}
    try:
        for relative, expected in PILOT_SOURCE_HASHES.items():
            path = PILOT_SOURCE_ROOT / relative
            if path.is_symlink() or not path.is_file():
                raise OSError("missing or linked source")
            observed[relative] = _hash(path)
            if observed[relative] != expected:
                raise OSError("original source changed")
    except OSError as error:
        raise CollaborationError("pilot_source_changed", "原工程文件已变化或无法核查，须重新登记试点基线。", 409) from error
    return {"verified": True, "source_root": str(PILOT_SOURCE_ROOT), "source_files": observed, "read_only": True}


def pilot_command_registry_hash() -> str:
    fixture = pilot_fixture_root()
    return content_hash({
        "adapter_id": PILOT_ADAPTER_ID,
        "command_id": PILOT_COMMAND_ID,
        "argv": [str(Path(sys.executable).resolve()), "-I", "-B", "run_pilot_checks.py", PILOT_COMMAND_ID,
                 "<code_sha256>", "<output_dir>"],
        "harness_sha256": _hash(fixture / "run_pilot_checks.py"),
        "check_names": [*PILOT_ORIGINAL_TEST_NAMES, *PILOT_ORACLE_NAMES],
        "result_schema": PILOT_RESULT_SCHEMA,
    })


def pilot_environment_hash() -> str:
    from .pilot_isolation import trusted_runtime_fingerprint

    return content_hash({
        "python_executable_sha256": _hash(Path(sys.executable)), "python_version": sys.version,
        "platform": sys.platform, "machine": platform.machine(), "adapter_id": PILOT_ADAPTER_ID,
        "registry_sha256": _hash(Path(__file__)), "credentials_inherited": False,
        "isolation_implementation_sha256": _hash(Path(__file__).with_name("pilot_isolation.py")),
        "trusted_runtime_fingerprint": trusted_runtime_fingerprint(),
        "source_policy": "only_relative_hashes_body_and_pure_data_operations_v1",
    })


def pilot_spec(source_root: str | Path | None = None) -> dict:
    from .pilot_isolation import trusted_runtime_fingerprint

    root = pilot_fixture_root(source_root)
    manifest = fixture_manifest(source_root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    data = json.loads((root / "data.json").read_text(encoding="utf-8"))
    return {
        "adapter_id": PILOT_ADAPTER_ID, "name": "真实研究工程证据清单路径校验",
        "objective": config["objective"], "success_criteria": config["success_criteria"],
        "allowed_paths": list(PILOT_ALLOWED_PATHS),
        "forbidden_paths": [name for name in PILOT_RUNTIME_FILES if name not in PILOT_ALLOWED_PATHS],
        "source": {"source_root": str(PILOT_SOURCE_ROOT), "source_files": dict(PILOT_SOURCE_HASHES)},
        "files": manifest, "data": data, "config": config,
        "data_hash": manifest["data.json"]["sha256"], "config_hash": manifest["config.json"]["sha256"],
        "harness_sha256": manifest["run_pilot_checks.py"]["sha256"],
        "provenance_sha256": manifest["provenance.json"]["sha256"],
        "command_id": PILOT_COMMAND_ID, "command_registry_hash": pilot_command_registry_hash(),
        "environment_hash": pilot_environment_hash(), "required_validation_kinds": ["tests"],
        "trusted_runtime_fingerprint": trusted_runtime_fingerprint(),
        "backtest": {"status": "not_applicable", "reason": "纯工程清单路径检查，不涉及策略或行情。"},
        "budget": {"max_runs": 60, "max_total_seconds": 3600, "per_run_seconds": 360},
        "reference_patch_applied": False, "execution_mode": "proposal_apply", "agent_workspace_enabled": False,
    }


def validate_pilot_source(source_text: str) -> None:
    """Scope guard for this one function, in addition to native process isolation.

    Original module top-level statements and every other function remain frozen.
    The editable function can only validate/transform plain mapping/string data.
    This deliberately does not support arbitrary Python project modifications.
    """
    try:
        if not isinstance(source_text, str) or len(source_text.encode("utf-8")) > 100_000:
            raise ValueError("source size")
        encoding, _ = tokenize.detect_encoding(io.BytesIO(source_text.encode("utf-8")).readline)
        if encoding not in {"utf-8", "utf-8-sig"}:
            raise ValueError("source encoding differs from the validated UTF-8 text")
        original_bytes = (pilot_fixture_root() / PILOT_ALLOWED_PATHS[0]).read_bytes()
        if hashlib.sha256(original_bytes).hexdigest() != PILOT_SOURCE_HASHES[PILOT_ALLOWED_PATHS[0]]:
            raise ValueError("captured source changed")
        original = ast.parse(original_bytes.decode("utf-8-sig"))
        proposed = ast.parse(source_text.removeprefix("\ufeff"))
        original_functions = [node for node in original.body if isinstance(node, ast.FunctionDef) and node.name == "relative_hashes"]
        functions = [node for node in proposed.body if isinstance(node, ast.FunctionDef) and node.name == "relative_hashes"]
        if len(original_functions) != 1 or len(functions) != 1:
            raise ValueError("function missing")
        function = functions[0]
        expected = copy.deepcopy(original)
        candidate = copy.deepcopy(proposed)
        for tree in (expected, candidate):
            next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "relative_hashes").body = [ast.Pass()]
        if ast.dump(expected, include_attributes=False) != ast.dump(candidate, include_attributes=False):
            raise ValueError("noneditable module content changed")
        nodes = [item for statement in function.body for item in ast.walk(statement)]
        permitted = (
            ast.Expr, ast.Constant, ast.Assign, ast.AugAssign, ast.For, ast.If, ast.Return, ast.Raise,
            ast.Name, ast.Load, ast.Store, ast.Dict, ast.Set, ast.List, ast.Tuple, ast.Subscript,
            ast.Call, ast.Attribute, ast.Compare, ast.BoolOp, ast.UnaryOp, ast.BinOp,
            ast.And, ast.Or, ast.Not, ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Is, ast.IsNot,
            ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Add, ast.Mod, ast.GeneratorExp, ast.comprehension,
        )
        builtins = {"isinstance", "dict", "str", "ValueError", "set", "any", "ord", "len"}
        methods = {"items", "replace", "split", "strip", "startswith", "casefold", "add"}
        locals_ = {"values"} | {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        if len(nodes) > 1200 or locals_.intersection(builtins) or any(name.startswith("_") for name in locals_):
            raise ValueError("invalid local")
        for node in nodes:
            if not isinstance(node, permitted):
                raise ValueError("operation not permitted")
            if isinstance(node, ast.Name) and (node.id.startswith("_") or node.id not in locals_ | builtins):
                raise ValueError("external name")
            if isinstance(node, ast.Attribute) and (node.attr not in methods or not isinstance(node.ctx, ast.Load)):
                raise ValueError("attribute not permitted")
            if isinstance(node, ast.Call):
                if node.keywords or not (isinstance(node.func, ast.Name) and node.func.id in builtins
                                        or isinstance(node.func, ast.Attribute) and node.func.attr in methods):
                    raise ValueError("call not permitted")
        if any(isinstance(node, ast.comprehension) and node.is_async for node in nodes):
            raise ValueError("async comprehension")
    except (OSError, SyntaxError, TypeError, ValueError) as error:
        raise CollaborationError("pilot_source_restricted", "本试点仅允许修改 relative_hashes 的纯清单校验逻辑。", 409) from error
