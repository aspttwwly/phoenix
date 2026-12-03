from __future__ import annotations

import copy
import datetime as _dt
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from collaboration.legacy_guard import guard_legacy_file_write
from task_plan_schema import load_task_plan

PATCH_BLOCKED = "patch_blocked"
VALIDATION_FAILED = "validation_failed"
VALIDATION_PASSED = "validation_passed"


@dataclass
class PatchRecordResult:
    ok: bool
    status: str
    reason: str = ""
    event: dict[str, Any] = field(default_factory=dict)
    task_plan: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "reason": self.reason,
            "event": dict(self.event),
            "task_plan": dict(self.task_plan),
        }


@guard_legacy_file_write
def record_patch_result_file(
    task_plan_path: str | Path,
    patch_result: Mapping[str, Any],
    *,
    stage_id: str = "",
    role: str = "patch_lab",
    write: bool = True,
) -> PatchRecordResult:
    try:
        plan = load_task_plan(task_plan_path)
    except Exception as exc:
        return PatchRecordResult(False, PATCH_BLOCKED, reason=f"Could not load task plan: {exc}")

    result = record_patch_result(plan, patch_result, stage_id=stage_id, role=role)
    if write and result.task_plan:
        Path(task_plan_path).write_text(
            json.dumps(result.task_plan, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return result


def record_patch_result(
    task_plan: Mapping[str, Any],
    patch_result: Mapping[str, Any],
    *,
    stage_id: str = "",
    role: str = "patch_lab",
) -> PatchRecordResult:
    plan = copy.deepcopy(dict(task_plan))
    summary = summarize_patch_result(patch_result)
    status = summary["status"]
    reason = summary["reason"]

    plan["status"] = status
    event = _build_event(summary, stage_id=stage_id, role=role)
    plan.setdefault("execution_log", [])
    if isinstance(plan["execution_log"], list):
        plan["execution_log"].append(event)

    if stage_id:
        _append_stage_evidence(plan, stage_id, event, status=status, reason=reason)

    return PatchRecordResult(
        ok=status == VALIDATION_PASSED,
        status=status,
        reason=reason,
        event=event,
        task_plan=plan,
    )


def summarize_patch_result(patch_result: Mapping[str, Any]) -> dict[str, Any]:
    patch_engine = patch_result.get("patch_engine") if isinstance(patch_result, Mapping) else None
    engine = patch_engine if isinstance(patch_engine, Mapping) else patch_result

    diff = str(engine.get("diff") or patch_result.get("diff") or "")
    diff_found = _coerce_optional_bool(patch_result.get("diff_found"))
    if diff_found is None:
        diff_found = bool(diff)

    structured_candidates = _coerce_optional_int(
        engine.get("candidate_count", patch_result.get("structured_candidates"))
    )
    if structured_candidates is None:
        structured_candidates = _coerce_optional_int(patch_result.get("candidate_count"))

    engine_ok = _coerce_optional_bool(engine.get("ok"))
    check = patch_result.get("check")
    check_ok = _coerce_optional_bool(check.get("ok")) if isinstance(check, Mapping) else None
    apply_ok = _coerce_optional_bool(patch_result.get("apply_ok", patch_result.get("applied")))
    validation_ok = _coerce_optional_bool(patch_result.get("validation_ok", patch_result.get("verification_ok")))

    if not diff_found:
        return _summary(
            PATCH_BLOCKED,
            "Patch payload did not contain a diff.",
            diff_found=diff_found,
            structured_candidates=structured_candidates,
        )

    if structured_candidates == 0 and not patch_result.get("direct_diff_fallback_used", False):
        return _summary(
            PATCH_BLOCKED,
            "Structured patch candidates were zero.",
            diff_found=diff_found,
            structured_candidates=structured_candidates,
        )

    if engine_ok is False:
        return _summary(
            PATCH_BLOCKED,
            str(engine.get("message") or "Patch engine reported failure."),
            diff_found=diff_found,
            structured_candidates=structured_candidates,
        )

    if check_ok is False:
        return _summary(
            PATCH_BLOCKED,
            str(check.get("message") or "Patch check failed.") if isinstance(check, Mapping) else "Patch check failed.",
            diff_found=diff_found,
            structured_candidates=structured_candidates,
        )

    if apply_ok is False:
        return _summary(
            PATCH_BLOCKED,
            str(patch_result.get("apply_message") or "Patch apply failed."),
            diff_found=diff_found,
            structured_candidates=structured_candidates,
        )

    if validation_ok is False:
        return _summary(
            VALIDATION_FAILED,
            str(patch_result.get("validation_message") or "Validation failed."),
            diff_found=diff_found,
            structured_candidates=structured_candidates,
        )

    if validation_ok is True:
        return _summary(
            VALIDATION_PASSED,
            "Patch and validation completed.",
            diff_found=diff_found,
            structured_candidates=structured_candidates,
        )

    return _summary(
        "execution_in_progress",
        "Patch was generated, validation has not been recorded yet.",
        diff_found=diff_found,
        structured_candidates=structured_candidates,
    )


def _summary(
    status: str,
    reason: str,
    *,
    diff_found: bool,
    structured_candidates: int | None,
) -> dict[str, Any]:
    return {
        "status": status,
        "reason": reason,
        "diff_found": bool(diff_found),
        "structured_candidates": structured_candidates,
    }


def _build_event(summary: Mapping[str, Any], *, stage_id: str, role: str) -> dict[str, Any]:
    return {
        "timestamp": _utc_now(),
        "role": role,
        "stage_id": stage_id,
        "action": "record_patch_result",
        "result": summary["status"],
        "notes": summary["reason"],
        "patch": {
            "diff_found": summary.get("diff_found"),
            "structured_candidates": summary.get("structured_candidates"),
        },
    }


def _append_stage_evidence(
    plan: dict[str, Any],
    stage_id: str,
    event: Mapping[str, Any],
    *,
    status: str,
    reason: str,
) -> None:
    workflow = plan.get("workflow")
    if not isinstance(workflow, list):
        return
    for stage in workflow:
        if not isinstance(stage, dict) or str(stage.get("stage_id") or "") != stage_id:
            continue
        stage.setdefault("evidence", [])
        if isinstance(stage["evidence"], list):
            stage["evidence"].append(dict(event))
        if status == PATCH_BLOCKED:
            stage["status"] = "blocked"
            stage["blocked_reason"] = reason
        elif status == VALIDATION_FAILED:
            stage["status"] = "failed"
            stage["blocked_reason"] = reason
        elif status == VALIDATION_PASSED:
            stage["status"] = "completed"
        return


def _coerce_optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        clean = value.strip().lower()
        if clean in {"true", "1", "yes", "ok", "pass", "passed"}:
            return True
        if clean in {"false", "0", "no", "fail", "failed"}:
            return False
    return bool(value)


def _coerce_optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
