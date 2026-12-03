"""Explicitly register one P5 preparation task; never prepare, execute or dispatch it."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from collaboration.domain import CollaborationError, canonical_json  # noqa: E402
from collaboration.engineering_store import EngineeringStore  # noqa: E402
from collaboration.pilot_registry import PILOT_ADAPTER_ID, pilot_spec, verify_original_source  # noqa: E402

SEED_KEY = "phoenix_p5_a1_a5_research_integrity_v1"


def _atomic_json(path, value):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def prepare_pilot(data_root: Path, *, reason: str, port: int = 8782, approve_goal: bool = False):
    if not approve_goal or not isinstance(reason, str) or not reason.strip():
        raise ValueError("Explicit --approve-goal and a non-empty --reason are required; plans remain pending.")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Preview port must be an integer between 1024 and 65535.")
    requested = Path(data_root)
    requested = requested if requested.is_absolute() else ROOT / requested
    selected = requested.resolve()
    selected.relative_to(ROOT)
    if selected == ROOT:
        raise ValueError("Use a new independent data root inside the authorized project, never daily data.")
    current = requested
    while current != ROOT:
        if current.exists() and (current.is_symlink() or bool(getattr(current.lstat(), "st_file_attributes", 0) & 0x400)):
            raise ValueError("Linked data roots are not accepted.")
        if current.parent == current:
            raise ValueError("The data root is outside the authorized project.")
        current = current.parent
    specification = pilot_spec(ROOT)
    source_check = verify_original_source()
    intent = {"schema": "phoenix_p5_preparation_intent_v1", "seed_key": SEED_KEY,
              "data_root": str(selected), "actor": "local_owner", "goal_approval_reason": reason.strip(),
              "registration_hash": hashlib.sha256(canonical_json(specification).encode()).hexdigest()}
    intent_path = selected / "p5-preparation-intent.json"
    if selected.exists():
        if intent_path.is_file():
            if json.loads(intent_path.read_text(encoding="utf-8")) != intent:
                raise ValueError("This data root belongs to another preparation intent; inspect it before retrying.")
        elif any(selected.iterdir()):
            raise ValueError("Refusing to seed an existing non-empty workspace without this preparation intent.")
    else:
        selected.mkdir(parents=True, exist_ok=False)
    if not intent_path.exists():
        _atomic_json(intent_path, intent)
    store = EngineeringStore(selected)
    def arguments(name):
        return {"actor": "local_owner", "idempotency_key": SEED_KEY + ":" + name}
    project = store.create_project({"name": "P5 A 真实工程试点 · 待人工实例", "description": "固定研究证据清单路径校验副本；仅完成A1-A5准备，A6待用户逐阶段推进。"}, **arguments("project"))["data"]["project"]
    goal = store.create_goal_revision(project["project_id"], {"content": {
        "objective": specification["objective"], "success_criteria": specification["success_criteria"],
        "constraints": ["原研究项目与4173控制器保持legacy_4173执行权；只在独立Phoenix试点副本修改。",
                        "各阶段人工触发；仅proposal_apply；不自动返工、不运行原项目主入口。",
                        "回测不适用；不读取原始行情或封存留出；不授权生产合入、部署或交易。"],
    }}, expected_version=project["version"], **arguments("goal"))["data"]
    store.decide_revision("goal", goal["goal_revision"]["goal_revision_id"], "approve",
                          reason="Explicit owner CLI registration: " + reason.strip(),
                          expected_version=goal["project"]["version"], **arguments("approve-goal"))
    task = store.create_task(project["project_id"], {
        "title": "真实工程试点：加固relative_hashes清单路径校验",
        "description": "来源为真实4173工程模块的固定副本。仅登记准备范围，计划待批准，A6尚未执行。参考补丁不默认导入或应用。",
    }, **arguments("task"))["data"]["task"]
    plan = store.create_plan_revision(task["task_id"], {"content": {
        "objective": specification["objective"], "allowed_paths": specification["allowed_paths"],
        "forbidden_paths": specification["forbidden_paths"], "acceptance_criteria": specification["success_criteria"],
        "steps": ["人工核对并批准本计划", "人工准备独立副本", "提出补丁并逐次批准", "人工运行固定30项工程检查",
                  "独立角色复核并逐项处理问题", "人工逐项验收；工程回测不适用"],
    }}, expected_version=task["version"], **arguments("plan"))["data"]
    current_task = store.get_task(task["task_id"])
    current_plan = next(item for item in current_task["plan_revisions"] if item["plan_revision_id"] == plan["plan_revision"]["plan_revision_id"])
    engineering = store.get_engineering(task["task_id"])
    receipt = {"schema": "phoenix_p5_preparation_seed_receipt_v1", "seed_key": SEED_KEY,
               "data_root": str(selected), "actor": "local_owner", "explicit_owner_cli": True,
               "project_id": project["project_id"], "task_id": task["task_id"],
               "goal_revision_id": goal["goal_revision"]["goal_revision_id"], "goal_decision": "approve",
               "plan_revision_id": current_plan["plan_revision_id"], "plan_decision": current_plan["decision"],
               "plan_approval_performed_by_seed": False, "adapter_id": PILOT_ADAPTER_ID,
               "pilot_spec": specification, "original_source_check": source_check,
               "manual_trigger_required": True, "a6_status": "not_executed_by_preparation_seed",
               "reference_patch_imported": False, "reference_patch_applied": False,
               "original_execution_owner": "legacy_4173", "pilot_copy_execution_owner": "phoenix_pilot_copy",
               "current_engineering_job_count": len(engineering["jobs"]),
               "current_workspace_present": bool(engineering["workspace"]), "seed_dispatches_jobs": False,
               "source_or_production_write_authorized": False,
               "deeplink": f"http://127.0.0.1:{port}/tasks?project_id={project['project_id']}&task_id={task['task_id']}"}
    _atomic_json(selected / "seed-receipt.json", receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--approve-goal", action="store_true", required=True,
                        help="Explicit owner approval of the fixed preparation goal only; never the task plan.")
    parser.add_argument("--reason", required=True)
    parser.add_argument("--port", type=int, default=8782)
    args = parser.parse_args()
    try:
        receipt = prepare_pilot(args.data_root, reason=args.reason, port=args.port, approve_goal=args.approve_goal)
    except (CollaborationError, OSError, ValueError) as error:
        print(json.dumps({"complete": False, "code": getattr(error, "code", "pilot_preparation_failed"), "message": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({"complete": True, "data_root": receipt["data_root"], "project_id": receipt["project_id"],
                      "task_id": receipt["task_id"], "plan_decision": receipt["plan_decision"],
                      "current_engineering_job_count": receipt["current_engineering_job_count"],
                      "a6_status": receipt["a6_status"], "deeplink": receipt["deeplink"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
