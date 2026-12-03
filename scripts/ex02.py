"""One explicit EX02 owner action, with short paths and no automatic continuation.

Start the isolated launcher separately with --data-root .ex02 --port 8785.
Select seed, approve-goal, task, budget240, design-session, design, plan,
approve-plan, prepare_workspace, run_tests, request_model_proposal,
approve_proposal, apply_proposal, request_review, request_acceptance, accept.
Inspect status between actions. Unknown jobs require explicit resolution.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sqlite3
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.domain import CollaborationError, text  # noqa: E402
from scripts.ex01_step import (  # noqa: E402
    OwnerClient,
    acceptance_receipt,
    atomic_json,
    deepseek_profile,
    recovery_action,
    source_baseline,
)

DATA = ROOT / ".ex02"
PORT = 8785
ADAPTER_ID = "mr_ex02_v1"
CODE = "execute.py"
SOL_PROFILE = "codex-sol-discussion"
FLASH_PROFILE = "api-deepseek_flash_remote-ex02"
NOTE = "开发代理依用户本轮授权逐阶段触发，非用户亲自逐项点击。各阶段单独请求，不自动接续。"
PARENT_DATA = ROOT / ".model_committee_backups/ex01"
PARENT_TASK = "task_e923f29dbff94d11bc437b2e89f94ced"
PARENT_DELIVERY = "edel_c7814cad1b214fad83b4edd81184c2f5"
PARENT_ACCEPTANCE = "acceptance_ffdc51a4fe60439996b049e29aa44368"
PARENT_CODE = "osc_optimizer/src/osc_optimizer/mr_paper/execute.py"
PARENT_HASH = "af2f565b1a3f7e39fad13a4a62202369e1ef0b7dbee26718272271ff47f31ce0"
RUNTIME_FILES = (CODE, "contracts.py", "engine.py", "run_pilot_checks.py", "provenance.json", "data.json", "config.json")
CRITERIA = [
    "沿用EX01已验收源码，只在独立副本execute.py的run_day函数体修复EX02复权basis混用；EX01开盘资金因果断言继续通过。",
    "旧仓价格阈值、成交、止损、月度修订和估值使用同一冻结entry_factor基准；新仓按当日原始价并捕获入场factor，常数factor结果保持一致。",
    "本轮仅冻结工程归一化单位语义：不声称实现真实分红送转、现金红利、股数调整或公司行动账本。",
    "缺失、非正或非有限factor在修改账户与行情输入前安全拒绝；固定断言、完整交付指纹、独立Sol复核及逐项验收共同成立。",
]
GOAL = {"objective": "承接EX01已验收独立副本，修复EX02复权basis问题并完成受控工程闭环。",
        "success_criteria": CRITERIA,
        "constraints": [NOTE, "原工程、EX01任务及历史结果只读；不运行真实研究、历史回测、寻优、模拟或发布。",
                        "仅GPT-6 Sol设计、独立复核和验收；DeepSeek V4.1 Flash 1017 API实施。",
                        "短目录.ex02及平铺源码；新增受控路径长度最多180字符。"]}
PLAN = {"objective": "EX02最小修复：依据独立Sol设计冻结归一化basis，保留失败基线，再审批准确补丁、重测、复核及验收。",
        "allowed_paths": [CODE], "forbidden_paths": [name for name in RUNTIME_FILES if name != CODE],
        "acceptance_criteria": CRITERIA,
        "steps": ["Sol冻结最小basis设计", "人工批准准确计划", "准备独立副本", "记录固定失败基线",
                  "DeepSeek提议完整源码", "审阅并批准准确补丁", "受控应用", "单独重测",
                  "独立Sol复核", "单独Sol验收", "只读核对已记录验收"]}
STEPS = ("seed", "approve-goal", "task", "plan", "approve-plan", "budget240", "import-baseline",
         "design-session", "design", "prepare_workspace", "run_tests", "request_model_proposal",
         "create_proposal", "approve_proposal", "reject_proposal", "apply_proposal", "request_review",
         "request_rework", "request_acceptance", "rollback", "resolve-discussion", "resolve-engineering",
         "recover-implementer", "status", "export", "accept")


def _data(result):
    return result.get("data", result)


def checked_data_root(value=DATA, *, root=ROOT):
    root = root.resolve(strict=True)
    requested = Path(value)
    if not requested.is_absolute():
        requested = root / requested
    if requested.resolve() != root / ".ex02":
        raise ValueError("Only the fixed independent .ex02 data directory is accepted.")
    current = requested.absolute()
    while current != root:
        if current.exists() and (current.is_symlink() or bool(getattr(current.lstat(), "st_file_attributes", 0) & 0x400)):
            raise ValueError("Linked EX02 data directories are not accepted.")
        if current.parent == current:
            raise ValueError("EX02 data must remain inside Phoenix.")
        current = current.parent
    return requested.resolve()


def checked_output(path):
    """Preflight final path and atomic writer's short temporary suffix."""
    selected = checked_data_root()
    path = Path(path)
    path.resolve().relative_to(selected)
    current = path.absolute()
    while current != selected:
        if current.exists() and (current.is_symlink() or bool(getattr(current.lstat(), "st_file_attributes", 0) & 0x400)):
            raise ValueError("Linked EX02 output paths are not accepted.")
        current = current.parent
    if len(str(path.absolute())) + 13 > 180:
        raise ValueError("EX02 output path, including atomic temporary file, exceeds 180 characters.")
    return path


def parent_baseline():
    """Read the original37 and accepted EX01 authority without opening a writable store."""
    baseline = source_baseline()
    database = PARENT_DATA / "collaboration_data/phoenix.sqlite3"
    if not database.is_file():
        raise ValueError("The accepted EX01 parent database is required.")
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        def row(table, field, identity):
            record = connection.execute(f"SELECT data_json FROM {table} WHERE {field}=?", (identity,)).fetchone()
            if record is None:
                raise ValueError("The accepted EX01 parent record is missing: " + table)
            return json.loads(record[0])
        task = row("tasks", "task_id", PARENT_TASK)
        state = row("engineering_tasks", "task_id", PARENT_TASK)
        delivery = row("engineering_deliveries", "delivery_id", PARENT_DELIVERY)
        acceptance = row("engineering_acceptances", "acceptance_id", PARENT_ACCEPTANCE)
    binding = state.get("approval_binding")
    if (task.get("status") != "completed" or task.get("completion_kind") != "engineering_delivery"
            or task.get("engineering_result") != "passed" or state.get("state") != "completed"
            or state.get("engineering_result") != "passed" or state.get("current_delivery_id") != PARENT_DELIVERY
            or delivery.get("task_id") != PARENT_TASK or delivery.get("code_hash") != PARENT_HASH
            or acceptance.get("task_id") != PARENT_TASK or acceptance.get("verdict") != "pass"
            or acceptance.get("delivery_id") != PARENT_DELIVERY
            or acceptance.get("delivery_bundle_hash") != delivery.get("delivery_bundle_hash")
            or not binding or delivery.get("approval_binding") != binding or acceptance.get("approval_binding") != binding
            or task.get("goal_revision_id") != binding.get("goal_revision_id")
            or task.get("plan_revision_id") != binding.get("plan_revision_id")):
        raise ValueError("The current EX01 parent must remain completed with its exact accepted delivery and binding.")
    workspace = Path(state["workspace"]["root"])
    workspace.resolve(strict=True).relative_to(PARENT_DATA.resolve(strict=True))
    code = workspace / PARENT_CODE
    if code.is_symlink() or hashlib.sha256(code.read_bytes()).hexdigest() != PARENT_HASH:
        raise ValueError("The accepted EX01 working source no longer matches its pinned hash.")
    for name, item in delivery.get("manifest", {}).items():
        path = workspace / name
        path.resolve(strict=True).relative_to(workspace.resolve(strict=True))
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != item.get("sha256"):
            raise ValueError("An accepted EX01 parent runtime file changed: " + name)
    baseline["parent_ex01"] = {"task_id": PARENT_TASK, "delivery_id": PARENT_DELIVERY,
                               "acceptance_id": PARENT_ACCEPTANCE, "code_path": str(code), "code_sha256": PARENT_HASH,
                               "delivery_bundle_hash": delivery["delivery_bundle_hash"], "read_only": True}
    baseline["ex02_result"] = "unverified"
    return baseline


def seed(client, receipt, save, *, baseline=None):
    if not receipt:
        receipt.update(schema="phoenix_ex02_seed_v1", adapter_id=ADAPTER_ID, manual_trigger_required=True,
                       operator_note=NOTE, baseline=parent_baseline() if baseline is None else baseline)
        save(receipt)
    if not receipt.get("project_id"):
        result = client.request("/projects", {"name": "震荡策略 · EX02 复权独立修复",
                                             "description": "承接EX01已验收副本，EX02新任务仍待独立检查和验收。"}, key="ex02-project-v1")
        receipt["project_id"] = _data(result)["project"]["project_id"]
        save(receipt)
    if not receipt.get("goal_revision_id"):
        project = client.request("/projects/" + receipt["project_id"])
        result = client.request("/projects/" + receipt["project_id"] + "/goals",
                                {"content": GOAL, "expected_version": project["version"]}, key="ex02-goal-v1")
        receipt["goal_revision_id"] = _data(result)["goal_revision"]["goal_revision_id"]
        save(receipt)
    return receipt


def task_registration(client, receipt, save):
    if not receipt.get("task_id"):
        result = client.request("/tasks", {"project_id": receipt["project_id"], "title": "EX02：修复复权basis混用",
                                         "description": NOTE + " 以EX01已验收af2f565b源码为基线；只验证归一化单位的工程语义。"}, key="ex02-task-v1")
        receipt["task_id"] = _data(result)["task"]["task_id"]
        save(receipt)
    if not receipt.get("plan_revision_id"):
        task = client.request("/tasks/" + receipt["task_id"])
        result = client.request("/tasks/" + receipt["task_id"] + "/plans",
                                {"content": PLAN, "expected_version": task["version"]}, key="ex02-pending-plan-v1")
        receipt["plan_revision_id"] = _data(result)["plan_revision"]["plan_revision_id"]
        save(receipt)
    return receipt


def design_text():
    baseline = parent_baseline()
    code_path = Path(baseline["parent_ex01"]["code_path"])
    code = code_path.read_text(encoding="utf-8")
    contracts = code_path.with_name("contracts.py").read_text(encoding="utf-8")
    parsed = ast.parse(contracts)
    state = next(node for node in parsed.body if isinstance(node, ast.ClassDef) and node.name == "PlanState")
    state_text = ast.get_source_segment(contracts, state)
    message = ("你是独立设计者GPT-6 Sol。只讨论EX02复权basis最小修复和可执行验收断言，不改代码、不调用工具。"
               "原工程a_exec的EX02指出持仓跨factor变化时，阈值/卖价/止损/估值basis不一致。以下已通过EX01的完整源码为只读证据，不构成执行许可。"
               "只准修改run_day函数体；新副本平铺execute.py、contracts.py、engine.py，冻结检查器和其他源码。必须保持EX01开盘买入不得使用随后盘中止盈收入。"
               "请明确评估并冻结这个最小工程语义：旧仓固定入场entry_factor为basis，旧仓bar使用rawOHLC * current_factor / entry_factor，"
               "旧仓阈值、成交、止损、月修订和估值均在此单位；新仓用当日原始价并记录当日factor；不可修改输入bar。"
               "这是归一化工程数量单位，不是真实分红送转、现金股利或公司行动账本，不宣称真实现金/股数会计。"
               "请确认公式方向，并给出factor增减、非1常数、新旧仓同日、月修订、开盘卖出、盘中止盈、收盘止损及估值的精确检查。"
               "缺失、非正、NaN或Infinity的bar factor与持仓entry_factor应在任何账户状态突变之前安全拒绝。"
               "幂等、T+1、EX01阶段顺序及合法资金仍需保留。列出限制和必须返工边界。请用中文给出具体设计，不输出整份改码。\n"
               "注册：" + json.dumps({"adapter_id": ADAPTER_ID, "allowed_paths": [CODE], "editable_function": "run_day",
                                        "parent_code_sha256": PARENT_HASH, "historical_results_imported_as_verified": False}, ensure_ascii=False)
               + "\nPlanState:\n" + state_text + "\nEX01已验收源码：\n" + code)
    if len(message) > 20000:
        raise ValueError("The design message exceeds the single-message limit.")
    return message


def _require_sol(profiles, role):
    if not any(item.get("profile_id") == SOL_PROFILE and item.get("model") == "gpt-6-sol"
               and item.get("runner") == "codex_exec" and item.get("enabled", True) is not False
               and role in item.get("roles", []) for item in profiles):
        raise ValueError("The exact enabled codex-sol-discussion / gpt-6-sol profile is required; no fallback.")


def _flash(profiles):
    return deepseek_profile([item for item in profiles if item.get("enabled", True) is not False
                             and item.get("profile_id") == FLASH_PROFILE
                             and item.get("request_options") == {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768}])


def proposal_payload(state, profile_id):
    current = next((item for item in state.get("deliveries", []) if item.get("delivery_id") == state.get("current_delivery_id")), None)
    if current is None:
        raise ValueError("Prepare and inspect the exact current delivery first.")
    return {"profile_id": profile_id, "instruction":
            "仅实施独立Sol已明确冻结的EX02归一化basis设计，只修改execute.py的run_day函数体。旧仓使用冻结entry_factor基准；"
            "不得宣称或实现真实公司行动账本。保留EX01资金因果、T+1、冻结测试与其他AST。安全校验factor，不修改输入行情。"
            "根据本任务设计记录及固定失败断言返回完整允许源码和既有finding IDs，不执行工具。精确复制绑定值："
            + json.dumps({"base_delivery_id": current["delivery_id"], "base_tree_hash": current["tree_hash"]})}


def command_payload(action, state, *, profile_id=None):
    if action == "prepare_workspace":
        return {"adapter_id": ADAPTER_ID}
    if action == "request_model_proposal":
        return proposal_payload(state, profile_id)
    if action in {"approve_proposal", "reject_proposal", "apply_proposal"}:
        if not state.get("proposals"):
            raise ValueError("Select an existing exact proposal.")
        body = {"proposal_id": state["proposals"][-1]["proposal_id"]}
        if action != "apply_proposal":
            body["reason"] = NOTE + " 已审阅此准确提案；该决定仅适用于此提案。"
        return body
    if action in {"run_tests", "request_review", "request_acceptance", "rollback"}:
        if not state.get("current_delivery_id"):
            raise ValueError("No current delivery exists.")
        body = {"delivery_id": state["current_delivery_id"]}
        if action in {"request_review", "request_acceptance"}:
            body["profile_id"] = SOL_PROFILE
        if action == "rollback":
            body["reason"] = NOTE + " 单独恢复当前交付的已核验备份。"
        return body
    raise ValueError("This action requires one explicit --payload JSON object.")


def configure_budget(receipt, *, reason, key):
    """One explicit idle-task configuration; never refund, retry or enlarge total."""
    from collaboration.engineering_store import EngineeringStore
    from scripts.ex01_budget import _checked_budget, _require_idle
    reason = text(reason, "reason", max_length=4000)
    key = text(key, "key", max_length=128)
    selected = checked_data_root()
    if not (selected / "collaboration_data/phoenix.sqlite3").is_file():
        raise ValueError("An existing EX02 authority database is required.")
    store = EngineeringStore(selected)
    task_id = receipt["task_id"]

    def action(connection, actor, event_key):
        task = store._read(connection, "tasks", task_id)
        store._ensure_open(task)
        if (task.get("project_id") != receipt["project_id"] or task.get("goal_revision_id") != receipt["goal_revision_id"]
                or task.get("proposed_plan_revision_id") != receipt["plan_revision_id"]):
            raise ValueError("Budget configuration requires this exact current EX02 registration.")
        project = store._read(connection, "projects", receipt["project_id"])
        if project.get("current_goal_revision_id") != receipt["goal_revision_id"]:
            raise ValueError("The registered EX02 goal is no longer current.")
        _require_idle(connection, task_id)
        initialized = connection.execute("SELECT 1 FROM conversation_budgets WHERE task_id=?", (task_id,)).fetchone() is None
        if initialized:
            if connection.execute("SELECT 1 FROM conversation_jobs WHERE task_id=?", (task_id,)).fetchone():
                raise ValueError("A missing budget after discussion history cannot be initialized or reset.")
            store._budget(connection, task_id, persist=True)
        before = _checked_budget(store, connection, task_id)
        after = dict(before)
        changed = after["per_run_seconds"] != 240
        if changed:
            after["per_run_seconds"] = 240
            store._save_budget(connection, after)
        if any(after[name] != value for name, value in before.items() if name not in {"per_run_seconds", "version"}):
            raise ValueError("Cumulative accounting must remain unchanged.")
        record = {"schema": "phoenix_ex02_budget_v1", "task_id": task_id, "operator_note": NOTE,
                  "reason": reason, "initialized": initialized, "changed": changed, "before": before, "after": after,
                  "max_total_seconds_unchanged": True, "consumed_and_reserved_unchanged": True,
                  "dispatch_performed": False, "automatic_continuation": False}
        store._event(connection, "conversation.budget_configured", record, actor, event_key,
                     project_id=task["project_id"], task_id=task_id, version=task["version"])
        return record
    return store._write("ex02.configure_budget240", {"task_id": task_id, "plan_revision_id": receipt["plan_revision_id"],
                                                    "reason": reason, "per_run_seconds": 240}, "local_owner", key, action)


def dispatch(client, action, receipt, save, *, payload=None, key=None):
    if action not in STEPS:
        raise ValueError("Select one documented EX02 action.")
    if payload is not None and not isinstance(payload, dict):
        raise ValueError("--payload must contain one JSON object.")
    if receipt and (receipt.get("schema") != "phoenix_ex02_seed_v1" or receipt.get("adapter_id") != ADAPTER_ID):
        raise ValueError("This data directory contains another task's registration.")
    if action == "seed":
        return seed(client, receipt, save)
    if action == "task":
        return task_registration(client, receipt, save)
    if action == "budget240":
        if payload is None or set(payload) != {"reason"} or not key:
            raise ValueError("budget240 requires --key and an explicit payload containing only reason.")
        return configure_budget(receipt, reason=payload["reason"], key=key)
    if action == "approve-goal":
        project = client.request("/projects/" + receipt["project_id"])
        return client.request("/approvals", {"subject_type": "goal", "revision_id": receipt["goal_revision_id"],
                                             "decision": "approve", "reason": NOTE, "expected_version": project["version"]}, key=key)
    task_id = receipt["task_id"]
    task = client.request("/tasks/" + task_id)
    if task.get("task_id") != task_id or task.get("project_id") != receipt["project_id"]:
        raise ValueError("The task does not belong to this EX02 registration.")
    if action in {"resolve-discussion", "resolve-engineering", "recover-implementer"}:
        return recovery_action(client, action, task, payload, key=key)
    if action == "approve-plan":
        return client.request("/approvals", {"subject_type": "plan", "revision_id": receipt["plan_revision_id"],
                                             "decision": "approve", "reason": NOTE, "expected_version": task["version"]}, key=key)
    if action == "plan":
        body = payload if payload is not None else PLAN
        if body.get("allowed_paths") != [CODE] or set(body.get("forbidden_paths", [])) != set(RUNTIME_FILES) - {CODE}:
            raise ValueError("An EX02 plan may only edit flat execute.py and must freeze every other runtime file.")
        result = client.request("/tasks/" + task_id + "/plans", {"content": body, "expected_version": task["version"]}, key=key)
        receipt["plan_revision_id"] = _data(result)["plan_revision"]["plan_revision_id"]
        save(receipt)
        return result
    if action == "import-baseline":
        body = payload if payload is not None else {"kind": "research", "text": "只读历史来源，EX02尚未验证。\n" + json.dumps(receipt["baseline"], ensure_ascii=False),
                                                   "source": "EX01已验收父副本及原37来源；非本任务检查", "declared_verdict": "unverified", "artifacts": []}
        return client.request("/tasks/" + task_id + "/reports/import", {**body, "expected_version": task["version"]}, key=key)
    if action in {"design-session", "design"}:
        _require_sol(client.request("/conversations/profiles"), "planner")
        if action == "design-session":
            return client.request("/conversations/tasks/" + task_id + "/sessions",
                                  {"role": "planner", "profile_id": SOL_PROFILE, "expected_version": task["version"]}, key=key)
        conversation = client.request("/conversations/tasks/" + task_id)
        session = next((item for item in conversation["sessions"] if item.get("role") == "planner" and item.get("state") == "active"
                        and item.get("profile_id") == SOL_PROFILE), None)
        if session is None:
            raise ValueError("Select design-session first; no implicit session creation or model dispatch.")
        if payload is not None and set(payload) != {"text"}:
            raise ValueError("design payload may contain only text; session and task identity are fixed.")
        return client.request("/conversations/tasks/" + task_id + "/messages",
                              {"text": design_text() if payload is None else payload["text"], "session_id": session["session_id"],
                               "expected_version": task["version"]}, key=key)
    if action == "accept":
        result = acceptance_receipt(task, client.request("/engineering/tasks/" + task_id))
        result["schema"] = "phoenix_ex02_acceptance_observation_v1"
        return result
    if action == "status":
        return {"task": task, "engineering": client.request("/engineering/tasks/" + task_id),
                "conversation": client.request("/conversations/tasks/" + task_id)}
    if action == "export":
        return client.request("/engineering/tasks/" + task_id + "/handoff")
    state = client.request("/engineering/tasks/" + task_id)
    if action == "request_model_proposal":
        profiles = client.request("/engineering/profiles")
        selected = _flash(profiles)
        body = proposal_payload(state, selected) if payload is None else dict(payload)
        if body.get("profile_id") != selected:
            raise ValueError("EX02 implementation requires its explicit bounded Flash API profile.")
    else:
        body = command_payload(action, state) if payload is None else dict(payload)
    if action in {"request_review", "request_acceptance"}:
        if body.get("profile_id") != SOL_PROFILE:
            raise ValueError("Independent review and acceptance require the exact Sol profile.")
        _require_sol(client.request("/engineering/profiles"), "reviewer" if action == "request_review" else "acceptor")
    if action == "prepare_workspace" and body.get("adapter_id") != ADAPTER_ID:
        raise ValueError("Only the EX02 independent adapter is accepted.")
    return client.request("/engineering/tasks/" + task_id + "/commands",
                          {"action": action, "payload": body, "expected_version": state["version"]}, key=key)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=STEPS)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--payload", type=Path, help="One action's JSON object, never a list of actions.")
    parser.add_argument("--key", help="Stable idempotency key for exactly this action; no automatic retries.")
    args = parser.parse_args(argv)
    try:
        selected = checked_data_root()
        receipt_path = checked_output(selected / "seed.json")
        output = checked_output(selected / "steps" / (uuid.uuid4().hex[:12] + ".json"))
        proof_path = checked_output(selected / "proof" / (args.action + ".json")) if args.action in {"accept", "export"} else None
        if receipt_path.is_file() and receipt_path.stat().st_size > 500000:
            raise ValueError("The EX02 registration receipt is too large.")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else {}
        payload = json.loads(args.payload.read_text(encoding="utf-8")) if args.payload else None
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("--payload must contain one JSON object.")
        client = None if args.action == "budget240" else OwnerClient(args.port, selected)
        result = dispatch(client, args.action, receipt, lambda value: atomic_json(receipt_path, value), payload=payload, key=args.key)
        if receipt.get("task_id"):
            receipt["deeplink"] = f"http://127.0.0.1:{args.port}/tasks?project_id={receipt['project_id']}&task_id={receipt['task_id']}"
            atomic_json(receipt_path, receipt)
        atomic_json(output, {"action": args.action, "operator_note": NOTE, "result": result})
        if proof_path is not None:
            atomic_json(proof_path, result)
        data = _data(result)
        job = data.get("job", {}) if isinstance(data, dict) else {}
        summary = {"action": args.action, "submitted": True, "evidence": str(output), "deeplink": receipt.get("deeplink"),
                   "project_id": receipt.get("project_id"), "task_id": receipt.get("task_id")}
        if job:
            summary.update(job_id=job.get("job_id"), status=job.get("status"))
        if args.action == "status":
            state = result["engineering"]
            summary.update(state=state["state"], engineering_result=state["engineering_result"], allowed_actions=state["allowed_actions"],
                           jobs=[{name: item.get(name) for name in ("job_id", "action", "status", "reason")} for item in state["jobs"]])
        if args.action == "budget240":
            summary.update(before=data["before"], after=data["after"], initialized=data["initialized"], replayed=result["replayed"])
        if args.action == "accept":
            summary.update(accepted=result["accepted"], read_only=True, new_approval_recorded=False,
                           acceptance_id=result["acceptance_id"], delivery_id=result["delivery_id"])
        print(json.dumps(summary, ensure_ascii=True))
        return 0
    except (CollaborationError, OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(json.dumps({"submitted": False, "error": str(error)}, ensure_ascii=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
