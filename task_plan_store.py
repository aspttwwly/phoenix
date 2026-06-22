from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from task_plan_generator import resolve_task_plan_decision, task_plan_decision_prompts
from task_plan_schema import load_task_plan, validate_task_plan


HASH_EXCLUDED_FIELDS = {"plan_hash", "confirmed_at", "confirmed_by"}


@dataclass
class TaskPlanWriteResult:
    ok: bool
    task_plan_path: str = ""
    latest_path: str = ""
    version_path: str = ""
    plan_hash: str = ""
    message: str = ""
    task_plan: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "task_plan_path": self.task_plan_path,
            "latest_path": self.latest_path,
            "version_path": self.version_path,
            "plan_hash": self.plan_hash,
            "message": self.message,
            "task_plan": dict(self.task_plan),
        }


class TaskPlanStore:
    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.root = self.project_root / "task_plans"
        self.latest_path = self.root / "latest.json"

    def save_plan(self, task_plan: Mapping[str, Any]) -> TaskPlanWriteResult:
        plan = copy.deepcopy(dict(task_plan))
        validation = validate_task_plan(plan)
        if validation.errors:
            return TaskPlanWriteResult(
                False,
                message="Task plan schema errors: " + "; ".join(validation.errors),
                task_plan=plan,
            )
        task_id = _safe_task_id(str(plan.get("task_id") or "TASK-unknown"))
        task_dir = self.root / task_id
        task_path = task_dir / "task_plan.json"
        version_path = task_dir / "versions" / f"{_timestamp_for_path()}_{_status_for_path(plan)}.json"
        plan_hash = hash_task_plan(plan)
        plan["plan_hash"] = plan_hash
        task_dir.mkdir(parents=True, exist_ok=True)
        version_path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(task_path, plan)
        _write_json(version_path, plan)
        self.root.mkdir(parents=True, exist_ok=True)
        _write_json(self.latest_path, plan)
        return TaskPlanWriteResult(
            True,
            task_plan_path=str(task_path),
            latest_path=str(self.latest_path),
            version_path=str(version_path),
            plan_hash=plan_hash,
            message="Task plan saved.",
            task_plan=plan,
        )

    def confirm_plan(
        self,
        task_plan_path: str | Path,
        *,
        confirmed_by: str = "user",
        now: Optional[_dt.datetime] = None,
    ) -> TaskPlanWriteResult:
        try:
            plan = load_task_plan(task_plan_path)
        except Exception as exc:
            return TaskPlanWriteResult(False, message=f"Could not load task plan: {exc}")

        validation = validate_task_plan(plan)
        if validation.errors:
            return TaskPlanWriteResult(
                False,
                task_plan_path=str(task_plan_path),
                message="Task plan schema errors: " + "; ".join(validation.errors),
                task_plan=plan,
            )
        if validation.blockers or task_plan_decision_prompts(plan):
            blockers = list(validation.blockers)
            if task_plan_decision_prompts(plan):
                blockers.append("Task plan still has required decisions.")
            return TaskPlanWriteResult(
                False,
                task_plan_path=str(task_plan_path),
                message="Task plan cannot be confirmed: " + "; ".join(blockers),
                task_plan=plan,
            )

        status = str(plan.get("status") or "")
        if status not in {"analysis_completed", "ready_for_execution"}:
            return TaskPlanWriteResult(
                False,
                task_plan_path=str(task_plan_path),
                message=f"Task plan status must be analysis_completed before confirmation, got {status or '(missing)'}.",
                task_plan=plan,
            )
        moment = now or _dt.datetime.now(_dt.timezone.utc)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=_dt.timezone.utc)
        stamp = moment.isoformat(timespec="seconds")
        plan["status"] = "ready_for_execution"
        plan["locked"] = True
        plan["confirmed_at"] = stamp
        plan["confirmed_by"] = confirmed_by
        plan.setdefault("execution_log", [])
        if isinstance(plan["execution_log"], list):
            plan["execution_log"].append(
                {
                    "timestamp": stamp,
                    "role": confirmed_by,
                    "stage_id": "",
                    "action": "confirm_task_plan",
                    "result": "ready_for_execution",
                    "notes": "User confirmed task plan for Patch Lab execution.",
                }
            )
        return self.save_plan(plan)

    def apply_decision(
        self,
        task_plan_path: str | Path,
        *,
        prompt_id: str,
        selected_option: str,
        resolved_by: str = "user",
    ) -> TaskPlanWriteResult:
        try:
            plan = load_task_plan(task_plan_path)
        except Exception as exc:
            return TaskPlanWriteResult(False, message=f"Could not load task plan: {exc}")
        updated = resolve_task_plan_decision(
            plan,
            prompt_id=prompt_id,
            selected_option=selected_option,
            resolved_by=resolved_by,
        )
        return self.save_plan(updated)

    def load_latest(self) -> Dict[str, Any]:
        return load_task_plan(self.latest_path)


def hash_task_plan(task_plan: Mapping[str, Any]) -> str:
    payload = _strip_hash_fields(copy.deepcopy(dict(task_plan)))
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _strip_hash_fields(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_hash_fields(item)
            for key, item in value.items()
            if key not in HASH_EXCLUDED_FIELDS
        }
    if isinstance(value, list):
        return [_strip_hash_fields(item) for item in value]
    return value


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _safe_task_id(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip())
    return clean.strip("-") or "TASK-unknown"


def _timestamp_for_path() -> str:
    return _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _status_for_path(plan: Mapping[str, Any]) -> str:
    return _safe_task_id(str(plan.get("status") or "draft"))
