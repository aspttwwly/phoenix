from __future__ import annotations

import copy
import datetime as _dt
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from collaboration.legacy_guard import guard_legacy_file_write
from task_plan_schema import (
    is_valid_stage_status_transition,
    load_task_plan,
    validate_task_plan,
)


@dataclass
class HandoffResult:
    ok: bool
    status: str
    message: str = ""
    stage_id: str = ""
    event: dict[str, Any] = field(default_factory=dict)
    task_plan: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "message": self.message,
            "stage_id": self.stage_id,
            "event": dict(self.event),
            "task_plan": dict(self.task_plan),
        }


@guard_legacy_file_write
def claim_stage_file(
    task_plan_path: str | Path,
    *,
    stage_id: str,
    role: str,
    model_alias: str = "",
    notes: str = "",
    write: bool = True,
) -> HandoffResult:
    try:
        plan = load_task_plan(task_plan_path)
    except Exception as exc:
        return HandoffResult(False, "blocked", message=f"Could not load task plan: {exc}", stage_id=stage_id)

    result = claim_stage(plan, stage_id=stage_id, role=role, model_alias=model_alias, notes=notes)
    if write and result.ok:
        _write_plan(task_plan_path, result.task_plan)
    return result


@guard_legacy_file_write
def record_stage_result_file(
    task_plan_path: str | Path,
    *,
    stage_id: str,
    role: str,
    action: str,
    result: str,
    model_alias: str = "",
    notes: str = "",
    files_changed: Iterable[str] | None = None,
    artifacts: Iterable[str] | None = None,
    blocked_reason: str | None = None,
    write: bool = True,
) -> HandoffResult:
    try:
        plan = load_task_plan(task_plan_path)
    except Exception as exc:
        return HandoffResult(False, "blocked", message=f"Could not load task plan: {exc}", stage_id=stage_id)

    handoff = record_stage_result(
        plan,
        stage_id=stage_id,
        role=role,
        action=action,
        result=result,
        model_alias=model_alias,
        notes=notes,
        files_changed=files_changed,
        artifacts=artifacts,
        blocked_reason=blocked_reason,
    )
    if write and handoff.ok:
        _write_plan(task_plan_path, handoff.task_plan)
    return handoff


def claim_stage(
    task_plan: Mapping[str, Any],
    *,
    stage_id: str,
    role: str,
    model_alias: str = "",
    notes: str = "",
) -> HandoffResult:
    plan = copy.deepcopy(dict(task_plan))
    base_check = _preflight(plan, stage_id=stage_id, role=role)
    if base_check is not None:
        return base_check

    stage = _find_stage(plan, stage_id)
    assert stage is not None
    current = str(stage.get("status") or "")
    if current == "in_progress":
        plan["status"] = "execution_in_progress"
        return HandoffResult(True, "in_progress", "Stage is already in progress.", stage_id=stage_id, task_plan=plan)
    if not is_valid_stage_status_transition(current, "in_progress"):
        return HandoffResult(
            False,
            "blocked",
            message=f"Stage {stage_id} cannot move from {current!r} to 'in_progress'.",
            stage_id=stage_id,
            task_plan=plan,
        )

    event = _build_event(
        role=role,
        stage_id=stage_id,
        action="claim_stage",
        result="in_progress",
        model_alias=model_alias,
        notes=notes or "Stage claimed for execution.",
    )
    plan["status"] = "execution_in_progress"
    stage["status"] = "in_progress"
    _append_event(plan, stage, event)
    return HandoffResult(True, "in_progress", "Stage claimed.", stage_id=stage_id, event=event, task_plan=plan)


def record_stage_result(
    task_plan: Mapping[str, Any],
    *,
    stage_id: str,
    role: str,
    action: str,
    result: str,
    model_alias: str = "",
    notes: str = "",
    files_changed: Iterable[str] | None = None,
    artifacts: Iterable[str] | None = None,
    blocked_reason: str | None = None,
) -> HandoffResult:
    plan = copy.deepcopy(dict(task_plan))
    base_check = _preflight(plan, stage_id=stage_id, role=role)
    if base_check is not None:
        return base_check

    stage = _find_stage(plan, stage_id)
    assert stage is not None
    current = str(stage.get("status") or "")
    new_status = _stage_status_from_result(result)
    if new_status is None:
        return HandoffResult(
            False,
            "blocked",
            message=f"Unsupported stage result: {result!r}.",
            stage_id=stage_id,
            task_plan=plan,
        )
    if not is_valid_stage_status_transition(current, new_status):
        return HandoffResult(
            False,
            "blocked",
            message=f"Stage {stage_id} cannot move from {current!r} to {new_status!r}.",
            stage_id=stage_id,
            task_plan=plan,
        )
    if new_status == "blocked" and not str(blocked_reason or notes or "").strip():
        return HandoffResult(
            False,
            "blocked",
            message="blocked_reason or notes is required when blocking a stage.",
            stage_id=stage_id,
            task_plan=plan,
        )

    event = _build_event(
        role=role,
        stage_id=stage_id,
        action=action,
        result=new_status,
        model_alias=model_alias,
        notes=notes,
        files_changed=files_changed,
        artifacts=artifacts,
    )
    stage["status"] = new_status
    if new_status == "blocked":
        stage["blocked_reason"] = str(blocked_reason or notes)
    elif new_status in {"completed", "skipped"}:
        stage["blocked_reason"] = None
    _append_event(plan, stage, event)
    return HandoffResult(True, new_status, "Stage result recorded.", stage_id=stage_id, event=event, task_plan=plan)


def _preflight(plan: dict[str, Any], *, stage_id: str, role: str) -> HandoffResult | None:
    validation = validate_task_plan(plan)
    if validation.errors:
        return HandoffResult(
            False,
            "blocked",
            message="Task plan schema errors: " + "; ".join(validation.errors),
            stage_id=stage_id,
            task_plan=plan,
        )
    if validation.blockers:
        return HandoffResult(
            False,
            "blocked",
            message="Task plan blockers: " + "; ".join(validation.blockers),
            stage_id=stage_id,
            task_plan=plan,
        )
    stage = _find_stage(plan, stage_id)
    if stage is None:
        return HandoffResult(
            False, "blocked", message=f"Stage {stage_id!r} was not found.", stage_id=stage_id, task_plan=plan
        )
    owner = str(stage.get("owner_role") or "")
    if not owner:
        return HandoffResult(
            False, "blocked", message=f"Stage {stage_id} has no owner_role.", stage_id=stage_id, task_plan=plan
        )
    if owner != role:
        return HandoffResult(
            False,
            "blocked",
            message=f"Role {role!r} cannot update stage {stage_id}; owner_role is {owner!r}.",
            stage_id=stage_id,
            task_plan=plan,
        )
    return None


def _find_stage(plan: Mapping[str, Any], stage_id: str) -> dict[str, Any] | None:
    workflow = plan.get("workflow") if isinstance(plan, Mapping) else []
    if not isinstance(workflow, list):
        return None
    for stage in workflow:
        if isinstance(stage, dict) and str(stage.get("stage_id") or "") == stage_id:
            return stage
    return None


def _stage_status_from_result(result: str) -> str | None:
    clean = str(result or "").strip().lower()
    if clean in {"completed", "complete", "success", "succeeded", "done"}:
        return "completed"
    if clean in {"blocked", "block"}:
        return "blocked"
    if clean in {"failed", "fail", "error"}:
        return "failed"
    if clean in {"skipped", "skip"}:
        return "skipped"
    return clean if clean in {"completed", "blocked", "failed", "skipped"} else None


def _build_event(
    *,
    role: str,
    stage_id: str,
    action: str,
    result: str,
    model_alias: str = "",
    notes: str = "",
    files_changed: Iterable[str] | None = None,
    artifacts: Iterable[str] | None = None,
) -> dict[str, Any]:
    return {
        "timestamp": _utc_now(),
        "role": role,
        "model_alias": model_alias,
        "stage_id": stage_id,
        "action": action,
        "files_changed": _clean_list(files_changed),
        "artifacts": _clean_list(artifacts),
        "result": result,
        "notes": notes,
    }


def _append_event(plan: dict[str, Any], stage: dict[str, Any], event: Mapping[str, Any]) -> None:
    stage.setdefault("evidence", [])
    if not isinstance(stage["evidence"], list):
        stage["evidence"] = []
    stage["evidence"].append(dict(event))
    plan.setdefault("execution_log", [])
    if not isinstance(plan["execution_log"], list):
        plan["execution_log"] = []
    plan["execution_log"].append(dict(event))


def _clean_list(values: Iterable[str] | None) -> list[str]:
    clean: list[str] = []
    for value in values or []:
        text = str(value).strip()
        if text and text not in clean:
            clean.append(text)
    return clean


def _write_plan(path: str | Path, plan: Mapping[str, Any]) -> None:
    Path(path).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
