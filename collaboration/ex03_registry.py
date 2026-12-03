"""Flat EX03 capture, preserving the accepted EX02 parent and fixed checks."""
from __future__ import annotations

import ast
import copy
import hashlib
import io
import json
import platform
import sqlite3
import sys
import tokenize
from contextlib import closing
from pathlib import Path

from .domain import CollaborationError, content_hash
from .ex02_registry import ORACLE_NAMES as EX02_TEST_NAMES
from .ex02_registry import ORIGINAL_TEST_NAMES as EX01_TEST_NAMES

ADAPTER_ID = "mr_ex03_v1"
COMMAND_ID = "mr_ex03_checks_v1"
RESULT_SCHEMA = "phoenix_mr_ex03_checks_v1"
RESULT_FILE = "pilot_result.json"
ALLOWED_PATHS = ("execute.py",)
# Pinned scalar dataclass fields; explicit reads only, no getattr or row.__dict__.
PARAMETER_FIELD_NAMES = ('symbol', 'status', 'target_month', 'effective_from', 'effective_to', 'generated_at', 'published_at', 'package_id', 'parameter_id', 'train_start', 'train_end', 'n', 'm', 'entry', 'stop', 'a', 'b', 'h', 'u', 'round_planned', 'round_success', 'seed_support', 'history_closed', 'history_entry_months', 'neighbor_status', 'reason')
SOURCE_ROOT = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation")
PARENT_DELIVERY_ID = "edel_1e7c499d636b48ab84e7d3cd81793011"
PARENT_ACCEPTANCE_ID = "acceptance_d2428b96efe54d599d271c21b9178fc3"
PARENT_TASK_ID = "task_de06ac5f3af5401a82cc5c9a337a4f45"
PARENT_DATA = ".ex02"
PARENT_PATH = ".ex02/collaboration_data/engineering_workspaces/ews_efc5f4de793e79781548ca53/execute.py"
SOURCE_HASHES = {
    "execute.py": "8ba7ed694502eb31d17d168a44da5ae4e6182ad17c501932d172f4d0e37a764b",
    "contracts.py": "b998acba0d8892c11b239f6dfa146b01fd579dc696ff2fdf8c3b1f5c5cdb7c3c",
    "engine.py": "f8923ee5e776aa383ca04f431903662415173a813e538f177da93af4ea9376f4",
}
ORIGINAL_SOURCE_HASHES = {
    "osc_optimizer/src/osc_optimizer/mr_paper/execute.py": "5eb8712baac9a50bf59a16ba50bb52f3a6db3d2dcb923da0864479ff1aa6f7e7",
    "osc_optimizer/src/osc_optimizer/mr_paper/contracts.py": SOURCE_HASHES["contracts.py"],
    "osc_optimizer/src/osc_optimizer/mr_structure/engine.py": SOURCE_HASHES["engine.py"],
}
# All accepted EX01 and EX02 checks remain required with their original names.
ORIGINAL_TEST_NAMES = EX01_TEST_NAMES
# The EX03 list is synchronized with the fixed harness after the real Sol design.
EX03_ORACLE_NAMES = (
    'ex03_intent_has_complete_binding',
    'ex03_binding_snapshot_independent',
    'ex03_unchanged_binding_executes_original_plan',
    'ex03_changed_package_rejects_before_trade',
    'ex03_changed_row_package_rejects',
    'ex03_changed_parameter_id_rejects',
    'ex03_same_id_any_declared_content_change_rejects',
    'ex03_same_id_type_changes_reject',
    'ex03_missing_parameter_row_rejects',
    'ex03_legacy_missing_binding_rejects',
    'ex03_malformed_binding_rejects',
    'ex03_rejection_finalizes_original_order',
    'ex03_rejected_day_replay_idempotent',
    'ex03_replacement_signal_is_next_session_only',
    'ex03_replacement_next_open_uses_new_binding',
    'ex03_replacement_t1_no_sale',
    'ex03_duplicate_order_never_reexecutes',
    'ex03_bad_creation_row_does_not_block_valid_symbol',
    'ex03_wrong_package_month_revision_keeps_plan',
    'ex03_valid_month_revision_preserves_entry_binding',
    'ex03_serialized_intent_binding_roundtrip',
    'ex03_binding_rejection_preserves_input_records',
)
ORACLE_NAMES = (*EX02_TEST_NAMES, *EX03_ORACLE_NAMES)
CHECK_COUNT = len(ORIGINAL_TEST_NAMES) + len(ORACLE_NAMES)
RUNTIME_FILES = (*SOURCE_HASHES, "run_pilot_checks.py", "provenance.json", "data.json", "config.json")


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fixture_root(source_root=None):
    return (Path(source_root) if source_root is not None else Path(__file__).resolve().parents[1]) / "fixtures" / "ex03"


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
        raise CollaborationError("ex03_fixture_invalid", "EX03 固定来源、父交付或检查资料无法核实。", 409) from error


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
        raise CollaborationError("ex03_source_changed", "原工程来源已变化或不可读，须重新核对基线。", 409) from error
    return {"verified": True, "read_only": True, "source_root": str(SOURCE_ROOT), "source_files": observed}


def verify_parent_source(source_root=None):
    """Check exact accepted EX02 authority and source bytes without opening a writer."""
    root = Path(source_root) if source_root is not None else Path(__file__).resolve().parents[1]
    path, database = root / PARENT_PATH, root / PARENT_DATA / "collaboration_data/phoenix.sqlite3"
    try:
        if any(p.is_symlink() or bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
               for p in (path, database, *path.parents) if p.exists()):
            raise ValueError("linked parent")
        if not path.is_file() or _hash(path) != SOURCE_HASHES["execute.py"] or not database.is_file():
            raise ValueError("parent source or database missing")
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.execute("BEGIN")

            def record(table, field, identity):
                row = connection.execute(f"SELECT data_json FROM {table} WHERE {field}=?", (identity,)).fetchone()
                if not row:
                    raise ValueError("parent authority missing")
                return json.loads(row[0])
            task = record("tasks", "task_id", PARENT_TASK_ID)
            state = record("engineering_tasks", "task_id", PARENT_TASK_ID)
            delivery = record("engineering_deliveries", "delivery_id", PARENT_DELIVERY_ID)
            acceptance = record("engineering_acceptances", "acceptance_id", PARENT_ACCEPTANCE_ID)
        binding = state.get("approval_binding")
        if (task.get("status") != "completed" or task.get("completion_kind") != "engineering_delivery"
                or task.get("engineering_result") != "passed" or state.get("state") != "completed"
                or state.get("engineering_result") != "passed" or state.get("current_delivery_id") != PARENT_DELIVERY_ID
                or delivery.get("task_id") != PARENT_TASK_ID or delivery.get("code_hash") != SOURCE_HASHES["execute.py"]
                or acceptance.get("task_id") != PARENT_TASK_ID or acceptance.get("verdict") != "pass"
                or acceptance.get("delivery_id") != PARENT_DELIVERY_ID
                or acceptance.get("delivery_bundle_hash") != delivery.get("delivery_bundle_hash")
                or not binding or delivery.get("approval_binding") != binding or acceptance.get("approval_binding") != binding
                or task.get("goal_revision_id") != binding.get("goal_revision_id")
                or task.get("plan_revision_id") != binding.get("plan_revision_id")
                or Path((state.get("workspace") or {}).get("root", "")).resolve() != path.parent.resolve()):
            raise ValueError("parent authority is no longer the exact accepted delivery")
        for name, item in delivery.get("manifest", {}).items():
            runtime = path.parent / name
            runtime.resolve(strict=True).relative_to(path.parent.resolve(strict=True))
            if runtime.is_symlink() or not runtime.is_file() or _hash(runtime) != item.get("sha256"):
                raise ValueError("accepted parent runtime changed")
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        raise CollaborationError("ex03_parent_changed", "已验收 EX02 父交付或验收绑定无法核实；不得静默改换基线。", 409) from error
    return {"verified": True, "read_only": True, "delivery_id": PARENT_DELIVERY_ID,
            "acceptance_id": PARENT_ACCEPTANCE_ID, "task_id": PARENT_TASK_ID,
            "delivery_bundle_hash": delivery["delivery_bundle_hash"], "execute_sha256": _hash(path)}


def helper_excerpt(source_root=None):
    path = fixture_root(source_root) / "engine.py"
    if _hash(path) != SOURCE_HASHES["engine.py"]:
        raise CollaborationError("ex03_fixture_invalid", "固定原始依赖已改变。", 409)
    source = path.read_text(encoding="utf-8-sig")
    names = ("cents", "price", "quantity", "geometry")
    nodes = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name in names]
    if tuple(node.name for node in nodes) != names:
        raise CollaborationError("ex03_fixture_invalid", "固定纯函数摘录范围无法核实。", 409)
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
        "source_policy": "only_run_day_body_intent_version_binding_v1"})


def spec(source_root=None):
    from .pilot_isolation import trusted_runtime_fingerprint

    root, manifest = fixture_root(source_root), fixture_manifest(source_root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    data = json.loads((root / "data.json").read_text(encoding="utf-8"))
    return {"adapter_id": ADAPTER_ID, "name": "EX03 · 交易意图版本绑定", "objective": config["objective"],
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
        "backtest": {"status": "not_applicable", "reason": "EX03 合成意图与参数版本检查；保留 EX01/EX02 回归，不运行历史策略回测。"},
        "budget": {"max_runs": 60, "max_total_seconds": 3600, "per_run_seconds": 360},
        "execution_mode": "proposal_apply", "agent_workspace_enabled": False,
        "known_remaining_issues": ["每日入口时间与生产特征接线", "真实公司行动股数与现金分红", "其余 ACCEPT.md 问题"],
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
                    - old_assigned - arguments) | {"math", "ContractError", "isinstance", "type", "float", "int", "bool", "str", "set", "all", "any"}
        calls = {node.func.id for node in reference if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        calls |= {"ContractError", "isinstance", "type", "float", "int", "bool", "str", "set", "all", "any"}
        attributes = {node.attr for node in reference if isinstance(node, ast.Attribute)} | {"isfinite", "entry_factor"} | set(PARAMETER_FIELD_NAMES)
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
        raise CollaborationError("ex03_source_restricted", "EX03 仅允许修改 run_day 的意图版本绑定逻辑；其余源码和固定检查保持不变。", 409) from error
