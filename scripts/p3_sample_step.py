"""Invoke exactly one manually selected P3 sample step; never chain engineering stages."""

from __future__ import annotations

import argparse
import difflib
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA = ROOT / ".model_committee_backups/p3_preview"
EVIDENCE = ROOT / ".model_committee_backups/p3_verification"
MODEL_PROPOSAL_PROFILE_ID = "qwen-deepseek-flash-committee"


def model_proposal_payload(state):
    delivery_id = state.get("current_delivery_id")
    current = next((item for item in state.get("deliveries", []) if item["delivery_id"] == delivery_id), None)
    if current is None:
        raise ValueError("The current fixed delivery is missing; no model proposal may be requested.")
    return {
        "profile_id": MODEL_PROPOSAL_PROFILE_ID,
        "instruction": "请修复所有已记录前视问题，正确使用prices[index-1]与prices[index-2]。"
        "若前轮提案被拒绝，请在同一实施会话修正回复。下面绑定值必须逐字符原样复制，不要自行计算/猜测："
        + json.dumps({"base_delivery_id": delivery_id, "base_tree_hash": current["tree_hash"]})
        + "。返回完整源码及既有finding IDs，不执行任何工具。",
    }


def seed():
    from collaboration.engineering_store import EngineeringStore

    store = EngineeringStore(DATA)

    def write():
        return {"actor": "local_owner", "idempotency_key": "p3-seed-" + uuid.uuid4().hex}

    project = store.create_project({"name": "P3 可恢复合成样例 · 人工分步验证"}, **write())["data"]["project"]
    result = store.create_goal_revision(
        project["project_id"],
        {
            "content": {
                "objective": "验证审批、受控改码、测试回测、独立复核、返工和验收闭环。合成数据不作实盘决策。",
                "success_criteria": ["每步独立人工触发", "结果绑定真实证据与当前交付", "保留失败与回滚记录"],
            }
        },
        expected_version=project["version"],
        **write(),
    )
    store.decide_revision(
        "goal",
        result["data"]["goal_revision"]["goal_revision_id"],
        "approve",
        expected_version=result["data"]["project"]["version"],
        **write(),
    )
    task = store.create_task(project["project_id"], {"title": "修复延迟动量函数并完成失败—返工—重测验收"}, **write())[
        "data"
    ]["task"]
    result = store.create_plan_revision(
        task["task_id"],
        {
            "content": {
                "objective": "仅修改固定样例 strategy.py 的 positions(prices)，先验证局部修复失败，再回滚并正确修复。",
                "allowed_paths": ["strategy.py"],
                "forbidden_paths": ["test_strategy.py", "run_checks.py", "data.json", "config.json", "README.md"],
                "acceptance_criteria": [
                    "固定单元测试全部通过：前两期空仓，随后仅使用前两期价格，无当期信息泄漏。",
                    "固定合成回测通过oracle核对，费用、数据切分和随机种子保持锁定。",
                    "独立复核通过，所有阻断问题已由新交付及重测证据核销。",
                ],
                "steps": [
                    "准备样例",
                    "审查批准补丁",
                    "受控应用",
                    "测试",
                    "回测",
                    "独立复核",
                    "人工返工回滚",
                    "重测",
                    "逐项验收",
                ],
            }
        },
        expected_version=task["version"],
        **write(),
    )
    store.decide_revision(
        "plan",
        result["data"]["plan_revision"]["plan_revision_id"],
        "approve",
        expected_version=result["data"]["task"]["version"],
        **write(),
    )
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    record = {
        "project_id": project["project_id"],
        "task_id": task["task_id"],
        "approval_note": "开发代理依用户授权模拟本机人工操作；不是用户逐份亲自审批。",
    }
    sample_path = EVIDENCE / "sample.json"
    if sample_path.exists():
        previous = json.loads(sample_path.read_text(encoding="utf-8"))
        archive = EVIDENCE / ("sample-" + previous["task_id"] + ".json")
        if not archive.exists():
            archive.write_bytes(sample_path.read_bytes())
    sample_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(record, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step")
    parser.add_argument("--payload", type=Path)
    parser.add_argument("--port", type=int, default=8769)
    args = parser.parse_args()
    if args.step == "seed":
        return seed()
    sample = json.loads((EVIDENCE / "sample.json").read_text(encoding="utf-8"))
    task_id = sample["task_id"]
    if args.step == "budget240":
        # Isolated preview configuration, never a reset of consumed/reserved budget.
        from collaboration.domain import canonical_json
        from collaboration.engineering_store import EngineeringStore

        store = EngineeringStore(DATA)

        def configure(connection):
            budget = store._budget(connection, task_id, persist=True)
            before = dict(budget)
            budget["per_run_seconds"] = 240
            store._save_budget(connection, budget)
            record = {
                "before": before,
                "after": budget,
                "reason": "人工将合成样例单轮上限调为240秒；不重置已用/保留预算",
            }
            store._event(
                connection,
                "conversation.budget_configured",
                record,
                "local_owner",
                "p3-budget-" + uuid.uuid4().hex,
                task_id=task_id,
            )
            return record

        record = store._worker_write(configure)
        (EVIDENCE / ("manual-budget240-" + task_id + ".json")).write_text(canonical_json(record), encoding="utf-8")
        print("Isolated sample per-run cap changed to 240 seconds; consumed/reserved budgets retained.")
        return
    base = f"http://127.0.0.1:{args.port}/api/collaboration"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(path, body=None):
        headers = {"Content-Type": "application/json"}
        if body is not None:
            headers.update({"X-Phoenix-CSRF": session["csrf_token"], "Idempotency-Key": "p3-step-" + uuid.uuid4().hex})
        req = urllib.request.Request(
            base + path, data=None if body is None else json.dumps(body).encode(), headers=headers
        )
        try:
            with opener.open(req, timeout=15) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(exc.read().decode()) from exc

    session = request("/session")
    path = "/engineering/tasks/" + task_id
    state = request(path)
    if args.step in {"abandon_discussion", "resolve_engineering", "recover_reviewer"}:
        unknown = next(item for item in reversed(state["jobs"]) if item["status"] == "state_unknown")
        child = request("/conversations/jobs/" + unknown["conversation_job_id"])
        if args.step == "abandon_discussion":
            from collaboration.engineering_model_jobs import child_process_checks
            from collaboration.engineering_store import EngineeringStore

            checks = child_process_checks(EngineeringStore(DATA), child)
            if any(not item["stopped"] for item in checks):
                raise RuntimeError("A native discussion process is still alive")
            result = request(
                "/conversations/jobs/" + child["job_id"] + "/resolve",
                {
                    "expected_version": request("/tasks/" + task_id)["version"],
                    "decision": "abandon",
                    "reason": "人工确认本地模型接收已超时且受管进程已退出；保留远端结果未知，不重放、不退回预算",
                },
            )
        elif args.step == "resolve_engineering":
            result = request(
                "/engineering/jobs/" + unknown["job_id"] + "/resolve",
                {
                    "expected_version": state["version"],
                    "reason": "人工请求服务器重新核查子作业与进程，封存未知轮；不自动继续",
                },
            )
        else:
            result = request(
                "/conversations/tasks/" + task_id + "/sessions/" + child["session_id"] + "/recover",
                {
                    "expected_version": request("/tasks/" + task_id)["version"],
                    "profile_id": "qwen-qwen3.8-max",
                    "reason": "人工创建替代复核会话，继承任务交接；旧超时轮保留，不假装原生续聊成功",
                },
            )
        (EVIDENCE / (time.strftime("%H%M%S") + "-" + args.step + ".json")).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(args.step + " completed without dispatching an engineering stage")
        return
    if args.step == "status":
        (EVIDENCE / "latest-state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            json.dumps(
                {
                    key: state[key]
                    for key in (
                        "state",
                        "version",
                        "engineering_result",
                        "research_result",
                        "allowed_actions",
                        "blocked_reasons",
                    )
                },
                ensure_ascii=False,
            )
        )
        return
    delivery_id = state.get("current_delivery_id")
    if args.payload:
        payload = json.loads(args.payload.read_text(encoding="utf-8"))
    elif args.step == "prepare_workspace":
        payload = {"adapter_id": "recoverable_sample_v1"}
    elif args.step == "register_experiment":
        payload = {"method_id": "fixed_prices_costs_v1", "reason": "人工锁定固定合成数据、费用、种子与切分"}
    elif args.step == "create_proposal":
        original = (Path(state["workspace"]["root"]) / "strategy.py").read_text(encoding="utf-8")
        changed = original.replace("index >= 1", "index >= 2")
        patch = "diff --git a/strategy.py b/strategy.py\n" + "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                changed.splitlines(keepends=True),
                fromfile="a/strategy.py",
                tofile="b/strategy.py",
            )
        )
        payload = {
            "patch_text": patch,
            "base_delivery_id": delivery_id,
            "source": "公开故意不完整修复：只修预热期，保留信号前视供失败与返工验证",
        }
    elif args.step in {"approve_proposal", "apply_proposal"}:
        payload = {"proposal_id": state["proposals"][-1]["proposal_id"]}
        if args.step == "approve_proposal":
            payload["reason"] = "开发代理模拟人工已审阅此精确补丁；仅对固定样例授权一次应用，不授权后续阶段"
    elif args.step in {"run_tests", "run_backtest", "rollback", "request_review", "request_acceptance"}:
        payload = {"delivery_id": delivery_id}
        if args.step == "run_backtest":
            payload["experiment_id"] = state["experiments"][-1]["experiment_id"]
        elif args.step == "rollback":
            payload["reason"] = "人工确认独立复核问题，按该交付备份恢复；保留失败记录并形成新交付"
        elif args.step == "request_review":
            payload["profile_id"] = "qwen-qwen3.8-max"
        elif args.step == "request_acceptance":
            payload["profile_id"] = "codex-discussion"
    elif args.step == "request_rework":
        payload = {
            "review_id": state["reviews"][-1]["review_id"],
            "reason": "人工确认需返工，下一步另行触发回滚，再请求模型修复",
            "finding_responses": [
                {
                    "finding_id": finding["finding_id"],
                    "status": "needs_decision",
                    "explanation": "问题已确认，尚未修复；须新交付与重测后由独立复核核销",
                }
                for finding in state["findings"]
                if finding["status"] != "resolved"
            ],
        }
    elif args.step == "request_model_proposal":
        payload = model_proposal_payload(state)
    else:
        raise ValueError("Unknown manually selected step")
    result = request(
        path + "/commands", {"action": args.step, "payload": payload, "expected_version": state["version"]}
    )
    timestamp = time.strftime("%H%M%S")
    destination = EVIDENCE / (timestamp + "-" + args.step + ".json")
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    job = result.get("data", {}).get("job")
    if job:
        deadline = time.monotonic() + 290
        while job["status"] in {"queued", "claimed", "running"} and time.monotonic() < deadline:
            time.sleep(0.5)
            job = request("/engineering/jobs/" + job["job_id"])
        destination.with_suffix(".job.json").write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        receipt = job.get("result") or {}
        validation = job.get("validation") or receipt.get("validation") or {}
        print(
            json.dumps(
                {
                    "job_id": job["job_id"],
                    "status": job["status"],
                    "reason": job.get("reason"),
                    "exit_code": validation.get("exit_code"),
                    "oracle_status": validation.get("oracle_status"),
                    "report_verdict": (job.get("review") or job.get("acceptance") or {}).get("verdict"),
                },
                ensure_ascii=False,
            )
        )
    else:
        print(json.dumps({"step": args.step, "accepted": True}, ensure_ascii=False))


if __name__ == "__main__":
    main()
