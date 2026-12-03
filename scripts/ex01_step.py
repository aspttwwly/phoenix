"""Select one EX01 owner action; never chain approvals, model calls or execution.

Initialize an empty independent database before starting the normal launcher:
    python -B scripts/launch_phoenix.py --data-root .model_committee_backups/ex01 --port 8784
Then select seed, approve-goal, create-task, design-session, design, approve-plan,
prepare_workspace, run_tests, request_model_proposal, approve_proposal,
apply_proposal, request_review, request_acceptance, accept, status or export.
request_acceptance records a qualified passing acceptance and completes the task.
accept only reads and checks that existing authority; it records no new approval.
Recovery actions resolve-discussion, resolve-engineering and recover-implementer
require an explicit --payload with the exact old job/session identity and reason.
Model jobs are returned immediately; inspect with status instead of automatic retry.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.ex01_registry import ALLOWED_PATHS, RUNTIME_FILES  # noqa: E402

DATA = ROOT / ".model_committee_backups/ex01"
SOURCE = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation")
FRAME = "osc_optimizer/research_workflows/mr_paper_framework_261024"
CODE = "osc_optimizer/src/osc_optimizer/mr_paper/execute.py"
ADAPTER_ID = "mr_ex01_v1"
SOL_PROFILE = "codex-sol-discussion"
NOTE = "开发代理依据用户本轮明确授权逐阶段触发，非用户亲自逐项点击。各阶段须单独请求，不授权自动接续。"
CRITERIA = [
    "当日开盘买入不得使用随后盘中止盈所得资金；只改变旧股盘中最高价不改变该开盘买入资格。",
    "期初现金充足的正常买入仍成立；既有止盈、T+1与现金股数守恒的相邻检查保留。",
    "仅在独立副本修改execute.py的run_day函数体，固定检查器和其他源码不变。",
    "实际固定检查与当前交付指纹绑定，由独立Sol角色复核；模型自述和退出0不能代替断言。",
]
STEPS = ("seed", "approve-goal", "create-task", "plan", "approve-plan", "import-baseline", "design-session", "design",
         "prepare_workspace", "run_tests", "request_model_proposal", "create_proposal", "approve_proposal",
         "reject_proposal", "apply_proposal", "request_review", "request_rework", "request_acceptance", "rollback",
         "resolve-discussion", "resolve-engineering", "recover-implementer", "accept", "status", "export")
GOAL = {
    "objective": "承接已在研震荡策略项目，修复EX01开盘资金时间因果缺陷并验证Phoenix受控工程闭环。",
    "success_criteria": CRITERIA,
    "constraints": [NOTE, "原项目、历史产物、4173执行权、行情、参数发布库均不修改；不启动寻优、真实回测或模拟交易。",
                    "仅GPT-6 Sol设计和独立验收，DeepSeek V4.1 Flash 1017（deepseek-flash）实施。"],
}
PLAN = {
    "objective": "EX01：按当日开盘、盘中、收盘的可得资金顺序修复run_day；先保留失败基线，再审批补丁、重测与验收。",
    "allowed_paths": [CODE],
    "forbidden_paths": [name for name in RUNTIME_FILES if name not in ALLOWED_PATHS],
    "acceptance_criteria": CRITERIA,
    "steps": ["Sol设计讨论", "批准准确计划", "准备独立副本", "运行基线检查", "DeepSeek提议完整源码",
              "审阅并批准准确补丁", "受控应用", "单独重测", "独立Sol复核", "单独触发Sol逐项验收并记录结果", "只读核对已记录验收"],
}


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_data_root(value: Path, root: Path = ROOT) -> Path:
    root = root.resolve(strict=True)
    requested = value if value.is_absolute() else root / value
    selected = requested.resolve()
    selected.relative_to(root / ".model_committee_backups")
    if selected == root / ".model_committee_backups":
        raise ValueError("Select an independent EX01 data directory, not the backup root.")
    current = requested.absolute()
    while current != root:
        if current.exists() and (current.is_symlink() or bool(getattr(current.lstat(), "st_file_attributes", 0) & 0x400)):
            raise ValueError("Linked data roots are not accepted.")
        if current.parent == current:
            raise ValueError("Data root must remain inside the Phoenix project.")
        current = current.parent
    return selected


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex[:8] + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def source_baseline(source: Path = SOURCE):
    folder = source / FRAME
    captured = json.loads((folder / "accept_sources.json").read_text(encoding="utf-8"))
    records = captured["files"]
    if len(records) != 37 or len({item["path"] for item in records}) != len(records):
        raise ValueError("The registered 37-file acceptance baseline is missing or ambiguous.")
    for item in records:
        path = source / item["path"]
        path.resolve().relative_to(source.resolve())
        if not path.is_file() or _hash(path) != item["sha256"]:
            raise ValueError("Original project changed after independent acceptance: " + item["path"])
    evidence = {name: {"path": str(folder / name), "sha256": _hash(folder / name)}
                for name in ("FRAMEWORK.md", "ACCEPT.md", "accept_sources.json", "a_exec.json", "a_exec.py")}
    return {"acceptance_id": "MR_PAPER_ACCEPT_20261028_V1", "original_acceptance": "rework",
            "acceptance_source_count": 37, "all_source_hashes_match": True, "sources": records,
            "references": evidence, "historical_results_imported_as_verified": False,
            "historical_september_extension": "developer_report_pending_independent_ledger_review"}


class OwnerClient:
    def __init__(self, port: int, data_root: Path):
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("Use a local port between 1024 and 65535.")
        self.base = f"http://127.0.0.1:{port}"
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        identity = self._request("/api/launcher/status")
        expected = {"product": "phoenix-local-launcher-v1", "mode": "isolated",
                    "project_key": hashlib.sha256(str(ROOT.resolve()).casefold().encode()).hexdigest(),
                    "data_key": hashlib.sha256(str(data_root).casefold().encode()).hexdigest()}
        if not isinstance(identity, dict) or any(identity.get(key) != value for key, value in expected.items()):
            raise ValueError("This port is not the expected independent EX01 Phoenix instance.")
        self.session = self._request("/api/collaboration/session")

    def _request(self, path, body=None, *, key=None):
        headers = {"Content-Type": "application/json"}
        if body is not None:
            headers.update({"X-Phoenix-CSRF": self.session["csrf_token"],
                            "Idempotency-Key": key or "ex01-step-" + uuid.uuid4().hex})
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with self.opener.open(req, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            detail = json.loads(error.read())
            raise ValueError(json.dumps(detail, ensure_ascii=True)) from None

    def request(self, path, body=None, *, key=None):
        return self._request("/api/collaboration" + path, body, key=key)


def _data(result):
    return result.get("data", result)


def seed(client, receipt, save, *, baseline=None):
    """Register only project and pending goal; never approve or dispatch."""
    if not receipt:
        receipt.update(schema="phoenix_ex01_seed_v1", adapter_id=ADAPTER_ID, manual_trigger_required=True,
                       operator_note=NOTE, original_source=str(SOURCE),
                       baseline=baseline if baseline is not None else source_baseline())
        save(receipt)
    if not receipt.get("project_id"):
        result = client.request("/projects", {"name": "震荡策略 · EX01 独立修复试用",
                                            "description": "在研项目接续；历史验收退回。只处理EX01，不重做原研究，不覆盖原代码。"}, key="ex01-seed-project-v1")
        receipt["project_id"] = _data(result)["project"]["project_id"]
        save(receipt)
    if not receipt.get("goal_revision_id"):
        project = client.request("/projects/" + receipt["project_id"])
        result = client.request("/projects/" + receipt["project_id"] + "/goals",
                                {"content": GOAL, "expected_version": project["version"]}, key="ex01-seed-goal-v1")
        receipt["goal_revision_id"] = _data(result)["goal_revision"]["goal_revision_id"]
        save(receipt)
    return receipt


def task_registration(client, receipt, save):
    if not receipt.get("task_id"):
        result = client.request("/tasks", {"project_id": receipt["project_id"],
                                         "title": "EX01：修复开盘买入错误使用盘中资金",
                                         "description": NOTE + " 当前原工程验收退回；124项既有合成测试通过并未覆盖EX01。研究收益及9月延展不在本任务验收范围。"},
                                key="ex01-seed-task-v1")
        receipt["task_id"] = _data(result)["task"]["task_id"]
        save(receipt)
    if not receipt.get("plan_revision_id"):
        task = client.request("/tasks/" + receipt["task_id"])
        result = client.request("/tasks/" + receipt["task_id"] + "/plans",
                                {"content": PLAN, "expected_version": task["version"]}, key="ex01-seed-plan-v1")
        receipt["plan_revision_id"] = _data(result)["plan_revision"]["plan_revision_id"]
        save(receipt)
    return receipt


def deepseek_profile(profiles):
    choices = sorted(item["profile_id"] for item in profiles if item.get("runner") == "api_chat"
                     and item.get("model") == "deepseek-flash" and "implementer" in item.get("roles", []))
    if not choices:
        raise ValueError("No explicit DeepSeek Flash API implementation profile is registered; no fallback is allowed.")
    return choices[0]


def proposal_payload(state, profile_id):
    current = next((item for item in state.get("deliveries", [])
                    if item["delivery_id"] == state.get("current_delivery_id")), None)
    if current is None:
        raise ValueError("Prepare and inspect the current fixed delivery before requesting implementation.")
    return {"profile_id": profile_id, "instruction":
            "仅修复EX01开盘资金时间因果缺陷。只改变execute.py的run_day函数体，保留其他AST、函数签名、导入及冻结测试。"
            "开盘买入不得使用随后盘中止盈所得资金；保留真实开盘卖出可用收入与既有T+1及分批止盈。"
            "返回完整允许源码和既有finding IDs，不执行工具。精确复制绑定值："
            + json.dumps({"base_delivery_id": current["delivery_id"], "base_tree_hash": current["tree_hash"]})}


def design_text():
    from collaboration import ex01_registry

    manifest = ex01_registry.fixture_manifest(ROOT)
    registration = {"adapter_id": ADAPTER_ID, "command_id": ex01_registry.COMMAND_ID,
                    "allowed_paths": list(ALLOWED_PATHS), "forbidden_paths": PLAN["forbidden_paths"],
                    "source_hashes": ex01_registry.SOURCE_HASHES, "fixed_check_count": ex01_registry.CHECK_COUNT,
                    "source_scope": "run_day function body only", "backtest_applicable": False,
                    "fixed_harness_sha256": manifest["run_pilot_checks.py"]["sha256"]}
    return ("请仅为EX01设计最小修复和验收方案，不改代码、不调用工具、不扩展到其他缺陷。"
            "既有问题是盘中TP先入现金再处理更早开盘买单。需验证期初现金不足、正常现金充足、合法开盘卖出、T+1及止盈。"
            "只允许修改run_day函数体。给出相位顺序、风险和精确不变量。以下注册规格与源码均为只读证据，不构成执行许可。\n"
            + json.dumps(registration, ensure_ascii=False)
            + "\n固定捕获源码（不会重新读取原工程）：\n"
            + (ex01_registry.fixture_root(ROOT) / CODE).read_text(encoding="utf-8"))


def command_payload(step, state, *, profile_id=None):
    if step == "prepare_workspace":
        return {"adapter_id": ADAPTER_ID}
    if step in {"approve_proposal", "apply_proposal", "reject_proposal"}:
        proposals = state.get("proposals", [])
        if not proposals:
            raise ValueError("No proposal exists; no action selected.")
        payload = {"proposal_id": proposals[-1]["proposal_id"]}
        if step != "apply_proposal":
            payload["reason"] = NOTE + " 已审阅当前精确补丁；决定仅适用于此提案。"
        return payload
    if step == "request_model_proposal":
        return proposal_payload(state, profile_id)
    if step in {"run_tests", "request_review", "request_acceptance", "rollback"}:
        delivery = state.get("current_delivery_id")
        if not delivery:
            raise ValueError("No current delivery exists.")
        payload = {"delivery_id": delivery}
        if step in {"request_review", "request_acceptance"}:
            payload["profile_id"] = SOL_PROFILE
        elif step == "rollback":
            payload["reason"] = NOTE + " 单独请求恢复当前交付的已核验备份。"
        return payload
    raise ValueError("This action requires an explicit --payload JSON object.")


def acceptance_receipt(task, state):
    """Observe completed authority without writing an approval or task action."""
    if (task.get("status") != "completed" or task.get("completion_kind") != "engineering_delivery"
            or task.get("engineering_result") != "passed" or state.get("engineering_result") != "passed"
            or state.get("state") != "completed" or state.get("task_id") != task.get("task_id")):
        raise ValueError("Current authoritative engineering acceptance is not complete and passed.")
    delivery_id = state.get("current_delivery_id")
    delivery = next((item for item in state.get("deliveries", []) if item.get("delivery_id") == delivery_id), None)
    if (not delivery_id or not delivery or delivery.get("stale") is not False
            or not re.fullmatch(r"[0-9a-f]{64}", str(delivery.get("delivery_bundle_hash")))):
        raise ValueError("The current immutable delivery cannot be verified from the authority projection.")
    acceptance = next((item for item in reversed(state.get("acceptances", []))
                       if item.get("verdict") == "pass" and item.get("stale") is False
                       and item.get("delivery_id") == delivery_id
                       and item.get("delivery_bundle_hash") == delivery["delivery_bundle_hash"]), None)
    if not acceptance or not acceptance.get("acceptance_id"):
        raise ValueError("No current passing acceptance matches this exact delivery.")
    return {"schema": "phoenix_ex01_acceptance_observation_v1", "accepted": True, "read_only": True,
            "new_approval_recorded": False, "authority_source": "engineering_service_current_projection",
            "task_id": task["task_id"], "task_version": task["version"], "engineering_version": state["version"],
            "delivery_id": delivery_id, "delivery_bundle_hash": delivery["delivery_bundle_hash"],
            "acceptance_id": acceptance["acceptance_id"], "acceptance_job_id": acceptance.get("job_id"),
            "engineering_result": "passed", "completion_kind": "engineering_delivery",
            "release_authorized": task.get("release_authorized", False)}


def recovery_action(client, step, task, payload, *, key=None):
    """Exactly one explicit recovery request; never retry, resume or dispatch next."""
    fields = ({"job_id", "reason"} if step in {"resolve-discussion", "resolve-engineering"}
              else {"session_id", "role", "profile_id", "reason"})
    if not isinstance(payload, dict) or set(payload) != fields:
        raise ValueError("Recovery requires an explicit payload containing exactly: " + ", ".join(sorted(fields)))
    reason = payload["reason"]
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 20000:
        raise ValueError("Recovery requires a non-empty reason of at most 20000 characters.")
    identity_field = "job_id" if "job_id" in fields else "session_id"
    identifier = payload[identity_field]
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier):
        raise ValueError("Recovery requires the exact recorded job/session identifier.")
    task_id = task["task_id"]
    if step in {"resolve-discussion", "resolve-engineering"}:
        namespace = "conversations" if step == "resolve-discussion" else "engineering"
        job = client.request("/" + namespace + "/jobs/" + identifier)
        if job.get("task_id") != task_id:
            raise ValueError("The selected recovery job belongs to another task.")
        version = task["version"] if namespace == "conversations" else client.request("/engineering/tasks/" + task_id)["version"]
        body = {"reason": reason.strip(), "expected_version": version}
        if namespace == "conversations":
            body["decision"] = "abandon"
        return client.request("/" + namespace + "/jobs/" + identifier + "/resolve", body, key=key)
    if payload["role"] != "implementer":
        raise ValueError("This recovery command only replaces the explicit implementation role.")
    profile_id = payload["profile_id"]
    if not isinstance(profile_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", profile_id):
        raise ValueError("An explicit Flash implementation profile is required.")
    conversation = client.request("/conversations/tasks/" + task_id)
    session = next((item for item in conversation["sessions"] if item.get("session_id") == identifier), None)
    if not session or session.get("role") != "implementer" or session.get("state") == "replaced":
        raise ValueError("Select the unreplaced implementation session of this task.")
    profiles = client.request("/conversations/profiles")
    if not any(item.get("profile_id") == profile_id and item.get("runner") == "api_chat"
               and item.get("model") == "deepseek-flash" and "implementer" in item.get("roles", []) for item in profiles):
        raise ValueError("The replacement must explicitly use the registered DeepSeek Flash API profile.")
    return client.request("/conversations/tasks/" + task_id + "/sessions/" + identifier + "/recover",
                          {"profile_id": profile_id, "reason": reason.strip(), "expected_version": task["version"]}, key=key)


def dispatch(client, step, receipt, save, *, payload=None, key=None):
    if step not in STEPS:
        raise ValueError("Select one documented EX01 action.")
    if receipt and (receipt.get("schema") != "phoenix_ex01_seed_v1" or receipt.get("adapter_id") != ADAPTER_ID):
        raise ValueError("This data root contains another preparation receipt.")
    if step == "seed":
        return seed(client, receipt, save)
    if step == "create-task":
        return task_registration(client, receipt, save)
    project_id = receipt["project_id"]
    if step == "approve-goal":
        project = client.request("/projects/" + project_id)
        return client.request("/approvals", {"subject_type": "goal", "revision_id": receipt["goal_revision_id"],
                                             "decision": "approve", "reason": NOTE,
                                             "expected_version": project["version"]}, key=key)
    task_id = receipt["task_id"]
    task = client.request("/tasks/" + task_id)
    if step in {"resolve-discussion", "resolve-engineering", "recover-implementer"}:
        return recovery_action(client, step, task, payload, key=key)
    if step == "approve-plan":
        return client.request("/approvals", {"subject_type": "plan", "revision_id": receipt["plan_revision_id"],
                                             "decision": "approve", "reason": NOTE,
                                             "expected_version": task["version"]}, key=key)
    if step == "plan":
        result = client.request("/tasks/" + task_id + "/plans",
                                {"content": payload or PLAN, "expected_version": task["version"]}, key=key)
        receipt["plan_revision_id"] = _data(result)["plan_revision"]["plan_revision_id"]
        save(receipt)
        return result
    if step == "import-baseline":
        baseline = receipt["baseline"]
        body = payload or {"kind": "research", "text": "原项目接续资料，仅为带来源的历史报告。\n" + json.dumps(baseline, ensure_ascii=False),
                           "source": "MR_PAPER_ACCEPT_20261028_V1；人工引入，非Phoenix执行", "declared_verdict": "unverified",
                           "artifacts": [{"label": name, "reference": value["path"], "sha256": value["sha256"]}
                                         for name, value in baseline["references"].items()]}
        return client.request("/tasks/" + task_id + "/reports/import", {**body, "expected_version": task["version"]}, key=key)
    if step == "design-session":
        return client.request("/conversations/tasks/" + task_id + "/sessions",
                              {"role": "planner", "profile_id": SOL_PROFILE, "expected_version": task["version"]}, key=key)
    if step == "design":
        conversation = client.request("/conversations/tasks/" + task_id)
        session = next((item for item in conversation["sessions"] if item["role"] == "planner"
                        and item["state"] == "active" and item["profile_id"] == SOL_PROFILE), None)
        if session is None:
            raise ValueError("Select design-session first; no implicit session creation or model dispatch.")
        body = payload or {"text": design_text()}
        return client.request("/conversations/tasks/" + task_id + "/messages",
                              {**body, "session_id": session["session_id"], "expected_version": task["version"]}, key=key)
    if step == "accept":
        return acceptance_receipt(task, client.request("/engineering/tasks/" + task_id))
    if step in {"status", "export"}:
        return {"task": task, "engineering": client.request("/engineering/tasks/" + task_id),
                "conversation": client.request("/conversations/tasks/" + task_id)} if step == "status" else client.request("/engineering/tasks/" + task_id + "/handoff")
    state = client.request("/engineering/tasks/" + task_id)
    if payload is None:
        profile = deepseek_profile(client.request("/engineering/profiles")) if step == "request_model_proposal" else None
        payload = command_payload(step, state, profile_id=profile)
    return client.request("/engineering/tasks/" + task_id + "/commands",
                          {"action": step, "payload": payload, "expected_version": state["version"]}, key=key)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("--port", type=int, default=8784)
    parser.add_argument("--data-root", type=Path, default=DATA)
    parser.add_argument("--payload", type=Path, help="One selected phase's JSON payload; never a list of actions.")
    parser.add_argument("--key", help="Explicit idempotency key for this exact request; no automatic retries.")
    args = parser.parse_args(argv)
    try:
        data_root = checked_data_root(args.data_root)
        receipt_path = data_root / "ex01-seed.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else {}
        payload = json.loads(args.payload.read_text(encoding="utf-8")) if args.payload else None
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("--payload must contain one JSON object.")
        client = OwnerClient(args.port, data_root)

        def save(value):
            atomic_json(receipt_path, value)

        result = dispatch(client, args.step, receipt, save, payload=payload, key=args.key)
        if receipt.get("task_id"):
            receipt["deeplink"] = f"http://127.0.0.1:{args.port}/tasks?project_id={receipt['project_id']}&task_id={receipt['task_id']}"
            save(receipt)
        stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
        output = data_root / "manual_steps" / (stamp + "-" + args.step + ".json")
        atomic_json(output, {"step": args.step, "operator_note": NOTE, "result": result})
        data = _data(result)
        job = data.get("job", {}) if isinstance(data, dict) else {}
        summary = {"step": args.step, "submitted": True, "evidence": str(output), "deeplink": receipt.get("deeplink"),
                   "project_id": receipt.get("project_id"), "task_id": receipt.get("task_id")}
        if job:
            summary.update(job_id=job.get("job_id"), status=job.get("status"))
        if args.step == "accept":
            summary.update(accepted=result["accepted"], read_only=True, new_approval_recorded=False,
                           acceptance_id=result["acceptance_id"], delivery_id=result["delivery_id"])
        if args.step == "status":
            state = result["engineering"]
            summary.update(state=state["state"], engineering_result=state["engineering_result"],
                           allowed_actions=state["allowed_actions"], jobs=[{"job_id": item["job_id"], "action": item["action"],
                           "status": item["status"], "reason": item.get("reason")} for item in state["jobs"]])
        print(json.dumps(summary, ensure_ascii=True))
        return 0
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"submitted": False, "error": str(error)}, ensure_ascii=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
