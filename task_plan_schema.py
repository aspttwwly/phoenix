from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TASK_PLAN_SCHEMA_VERSION = "0.1"

TASK_STATUSES = {
    "draft",
    "analysis_completed",
    "requires_user_decision",
    "ready_for_execution",
    "execution_in_progress",
    "patch_blocked",
    "validation_failed",
    "validation_passed",
    "blocked_requires_replanning",
    "completed",
    "cancelled",
}

STAGE_STATUSES = {
    "pending",
    "in_progress",
    "blocked",
    "completed",
    "skipped",
    "failed",
}

RESOLVED_CONFLICT_STATUSES = {
    "resolved",
    "resolved_by_design",
    "accepted",
    "waived",
}

UNRESOLVED_CONFLICT_STATUSES = {
    "unresolved",
    "open",
    "requires_user_decision",
    "pending_user_decision",
    "blocked",
}

TASK_STATUS_TRANSITIONS = {
    "draft": {"analysis_completed", "cancelled"},
    "analysis_completed": {"requires_user_decision", "ready_for_execution", "cancelled"},
    "requires_user_decision": {"analysis_completed", "ready_for_execution", "cancelled"},
    "ready_for_execution": {"execution_in_progress", "blocked_requires_replanning", "cancelled"},
    "execution_in_progress": {
        "patch_blocked",
        "validation_failed",
        "validation_passed",
        "blocked_requires_replanning",
        "cancelled",
    },
    "patch_blocked": {"execution_in_progress", "cancelled"},
    "validation_failed": {"execution_in_progress", "cancelled"},
    "validation_passed": {"completed", "cancelled"},
    "blocked_requires_replanning": {"analysis_completed", "requires_user_decision", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}

STAGE_STATUS_TRANSITIONS = {
    "pending": {"in_progress", "skipped"},
    "in_progress": {"completed", "blocked", "failed"},
    "blocked": {"in_progress", "skipped"},
    "failed": {"in_progress", "skipped"},
    "completed": set(),
    "skipped": set(),
}

TOP_LEVEL_REQUIRED_FIELDS = (
    "schema_version",
    "task_id",
    "task_title",
    "task_type",
    "created_at",
    "created_by",
    "status",
    "background",
    "source_assets",
    "recognized_baseline",
    "semantic_invariants",
    "allowed_changes",
    "forbidden_changes",
    "conflicts",
    "decision_points",
    "workflow",
    "validation_plan",
    "handoff_protocol",
    "execution_log",
    "final_review",
)

BACKGROUND_REQUIRED_FIELDS = (
    "user_goal",
    "current_problem",
    "design_principle",
)

SOURCE_ASSETS_REQUIRED_FIELDS = (
    "project_root",
    "target_files",
    "reference_logs",
    "baseline_commit",
    "notes",
)

BASELINE_REQUIRED_FIELDS = (
    "what_user_accepts",
    "what_user_wants_to_improve",
)

CONFLICT_REQUIRED_FIELDS = (
    "conflict_id",
    "conflict_type",
    "description",
    "status",
)

DECISION_POINT_REQUIRED_FIELDS = (
    "decision_id",
    "question",
    "requires_user_confirmation",
)

DECISION_OPTION_REQUIRED_FIELDS = (
    "option",
    "label",
    "consequence",
)

STAGE_REQUIRED_FIELDS = (
    "stage_id",
    "stage_name",
    "owner_role",
    "status",
    "objective",
    "inputs",
    "outputs",
    "acceptance_criteria",
    "blocked_reason",
    "evidence",
)

VALIDATION_PLAN_REQUIRED_FIELDS = (
    "required",
    "validation_type",
    "commands",
    "success_criteria",
)

HANDOFF_REQUIRED_FIELDS = (
    "single_source_of_truth",
    "rules",
)

FINAL_REVIEW_REQUIRED_FIELDS = (
    "required",
    "review_questions",
    "status",
)


@dataclass
class TaskPlanValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    unresolved_conflicts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return bool(self.blockers)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "blocked": self.blocked,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "blockers": list(self.blockers),
            "unresolved_conflicts": list(self.unresolved_conflicts),
        }


def load_task_plan(path: str | Path) -> dict[str, Any]:
    plan_path = Path(path)
    with plan_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("Task plan root must be a JSON object.")
    return payload


def validate_task_plan_file(path: str | Path) -> TaskPlanValidationResult:
    try:
        plan = load_task_plan(path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return TaskPlanValidationResult(False, errors=[f"Could not load task plan: {exc}"])
    return validate_task_plan(plan)


def validate_task_plan(plan: Mapping[str, Any]) -> TaskPlanValidationResult:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[str] = []

    if not isinstance(plan, Mapping):
        return TaskPlanValidationResult(False, errors=["Task plan must be a mapping/object."])

    _require_fields(plan, TOP_LEVEL_REQUIRED_FIELDS, "task_plan", errors)
    _validate_non_empty_string(plan, "task_id", "task_plan", errors)
    _validate_non_empty_string(plan, "task_title", "task_plan", errors)
    _validate_non_empty_string(plan, "task_type", "task_plan", errors)
    _validate_non_empty_string(plan, "created_at", "task_plan", errors)
    _validate_non_empty_string(plan, "created_by", "task_plan", errors)

    schema_version = plan.get("schema_version")
    if schema_version != TASK_PLAN_SCHEMA_VERSION:
        warnings.append(f"task_plan.schema_version is {schema_version!r}; expected {TASK_PLAN_SCHEMA_VERSION!r}.")

    status = str(plan.get("status") or "")
    if status not in TASK_STATUSES:
        errors.append(f"task_plan.status has invalid value: {status or '(missing)'}")

    _validate_required_mapping(plan.get("background"), BACKGROUND_REQUIRED_FIELDS, "background", errors)
    _validate_required_mapping(plan.get("source_assets"), SOURCE_ASSETS_REQUIRED_FIELDS, "source_assets", errors)
    _validate_required_mapping(
        plan.get("recognized_baseline"),
        BASELINE_REQUIRED_FIELDS,
        "recognized_baseline",
        errors,
    )
    _validate_string_list(plan.get("semantic_invariants"), "semantic_invariants", errors, allow_dicts=True)
    _validate_string_list(plan.get("allowed_changes"), "allowed_changes", errors)
    _validate_string_list(plan.get("forbidden_changes"), "forbidden_changes", errors)
    _validate_decision_points(plan.get("decision_points"), errors)
    _validate_list(plan.get("execution_log"), "execution_log", errors)

    conflicts = _validate_conflicts(plan.get("conflicts"), errors, warnings)
    unresolved = [item for item in conflicts if _is_unresolved_conflict(item)]
    if unresolved:
        ids = ", ".join(str(item.get("conflict_id") or "(missing)") for item in unresolved)
        blockers.append(f"Unresolved conflicts block execution: {ids}")

    workflow = _validate_workflow(plan.get("workflow"), errors)
    validation_plan = _validate_validation_plan(plan.get("validation_plan"), errors, blockers)
    _validate_required_mapping(plan.get("handoff_protocol"), HANDOFF_REQUIRED_FIELDS, "handoff_protocol", errors)
    _validate_required_mapping(plan.get("final_review"), FINAL_REVIEW_REQUIRED_FIELDS, "final_review", errors)

    if status in {"ready_for_execution", "execution_in_progress", "validation_passed", "completed"}:
        if unresolved:
            errors.append(f"task_plan.status={status} is not allowed with unresolved conflicts.")
        if validation_plan is not None and validation_plan.get("required") and not validation_plan.get("commands"):
            errors.append(f"task_plan.status={status} requires validation_plan.commands.")
        if not plan.get("semantic_invariants"):
            errors.append(f"task_plan.status={status} requires semantic_invariants.")
        if not workflow:
            errors.append(f"task_plan.status={status} requires at least one workflow stage.")

    if status == "requires_user_decision" and not unresolved:
        warnings.append("task_plan.status requires_user_decision has no unresolved conflicts.")

    ok = not errors and not blockers
    return TaskPlanValidationResult(
        ok=ok,
        errors=errors,
        warnings=warnings,
        blockers=blockers,
        unresolved_conflicts=unresolved,
    )


def is_valid_task_status_transition(current: str, next_status: str) -> bool:
    return next_status in TASK_STATUS_TRANSITIONS.get(str(current), set())


def is_valid_stage_status_transition(current: str, next_status: str) -> bool:
    return next_status in STAGE_STATUS_TRANSITIONS.get(str(current), set())


def unresolved_conflicts(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    conflicts = plan.get("conflicts") if isinstance(plan, Mapping) else []
    if not isinstance(conflicts, list):
        return []
    return [dict(item) for item in conflicts if isinstance(item, Mapping) and _is_unresolved_conflict(item)]


def _validate_conflicts(value: Any, errors: list[str], warnings: list[str]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        errors.append("conflicts must be a list.")
        return []

    conflicts: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(value):
        label = f"conflicts[{index}]"
        if not isinstance(item, Mapping):
            errors.append(f"{label} must be an object.")
            continue
        _require_fields(item, CONFLICT_REQUIRED_FIELDS, label, errors)
        conflict_id = str(item.get("conflict_id") or "")
        if conflict_id:
            if conflict_id in seen_ids:
                errors.append(f"{label}.conflict_id duplicates {conflict_id!r}.")
            seen_ids.add(conflict_id)
        status = str(item.get("status") or "")
        if status and status not in RESOLVED_CONFLICT_STATUSES and status not in UNRESOLVED_CONFLICT_STATUSES:
            warnings.append(f"{label}.status {status!r} is not a recognized conflict status.")
        decision_options = item.get("decision_options")
        if decision_options is not None:
            _validate_decision_options(decision_options, f"{label}.decision_options", errors)
        conflicts.append(dict(item))
    return conflicts


def _validate_decision_points(value: Any, errors: list[str]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        errors.append("decision_points must be a list.")
        return []

    decisions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(value):
        label = f"decision_points[{index}]"
        if not isinstance(item, Mapping):
            errors.append(f"{label} must be an object.")
            continue
        _require_fields(item, DECISION_POINT_REQUIRED_FIELDS, label, errors)
        decision_id = str(item.get("decision_id") or "")
        if decision_id:
            if decision_id in seen_ids:
                errors.append(f"{label}.decision_id duplicates {decision_id!r}.")
            seen_ids.add(decision_id)
        if "question" in item and not str(item.get("question") or "").strip():
            errors.append(f"{label}.question must be a non-empty string.")
        if "options" in item:
            _validate_decision_options(item.get("options"), f"{label}.options", errors)
        decisions.append(dict(item))
    return decisions


def _validate_decision_options(value: Any, label: str, errors: list[str]) -> None:
    if not isinstance(value, list):
        errors.append(f"{label} must be a list.")
        return
    if len(value) > 3:
        errors.append(f"{label} must contain at most 3 concise options.")
    for index, item in enumerate(value):
        option_label = f"{label}[{index}]"
        if not isinstance(item, Mapping):
            errors.append(f"{option_label} must be an object.")
            continue
        _require_fields(item, DECISION_OPTION_REQUIRED_FIELDS, option_label, errors)
        option = str(item.get("option") or "")
        short_label = str(item.get("label") or "")
        consequence = str(item.get("consequence") or "")
        if not option.strip():
            errors.append(f"{option_label}.option must be a non-empty string.")
        if not short_label.strip():
            errors.append(f"{option_label}.label must be a non-empty string.")
        if len(short_label) > 32:
            errors.append(f"{option_label}.label must be concise (32 chars or fewer).")
        if not consequence.strip():
            errors.append(f"{option_label}.consequence must be a non-empty string.")


def _validate_workflow(value: Any, errors: list[str]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        errors.append("workflow must be a list.")
        return []
    if not value:
        errors.append("workflow must include at least one stage.")
        return []

    stages: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(value):
        label = f"workflow[{index}]"
        if not isinstance(item, Mapping):
            errors.append(f"{label} must be an object.")
            continue
        _require_fields(item, STAGE_REQUIRED_FIELDS, label, errors)
        stage_id = str(item.get("stage_id") or "")
        if stage_id:
            if stage_id in seen_ids:
                errors.append(f"{label}.stage_id duplicates {stage_id!r}.")
            seen_ids.add(stage_id)
        status = str(item.get("status") or "")
        if status not in STAGE_STATUSES:
            errors.append(f"{label}.status has invalid value: {status or '(missing)'}")
        _validate_string_list(item.get("inputs"), f"{label}.inputs", errors)
        _validate_string_list(item.get("outputs"), f"{label}.outputs", errors)
        _validate_string_list(item.get("acceptance_criteria"), f"{label}.acceptance_criteria", errors)
        _validate_list(item.get("evidence"), f"{label}.evidence", errors)
        if "scope" in item:
            _validate_stage_scope(item.get("scope"), f"{label}.scope", errors)
        if status == "blocked" and not item.get("blocked_reason"):
            errors.append(f"{label}.blocked_reason is required when stage status is blocked.")
        stages.append(dict(item))
    return stages


def _validate_stage_scope(value: Any, label: str, errors: list[str]) -> None:
    if not isinstance(value, Mapping):
        errors.append(f"{label} must be an object when present.")
        return
    if "editable_files" in value:
        _validate_string_list(value.get("editable_files"), f"{label}.editable_files", errors)
    if "must_review_symbols" in value:
        _validate_string_list(value.get("must_review_symbols"), f"{label}.must_review_symbols", errors)
    related = value.get("related_symbols")
    if related is not None:
        if not isinstance(related, list):
            errors.append(f"{label}.related_symbols must be a list.")
            return
        for index, item in enumerate(related):
            item_label = f"{label}.related_symbols[{index}]"
            if not isinstance(item, Mapping):
                errors.append(f"{item_label} must be an object.")
                continue
            for field_name in ("symbol", "file", "start_line", "end_line"):
                if field_name not in item:
                    errors.append(f"{item_label}.{field_name} is required.")


def _validate_validation_plan(
    value: Any,
    errors: list[str],
    blockers: list[str],
) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        errors.append("validation_plan must be an object.")
        return None

    _require_fields(value, VALIDATION_PLAN_REQUIRED_FIELDS, "validation_plan", errors)
    required = bool(value.get("required"))
    commands = value.get("commands")
    success_criteria = value.get("success_criteria")
    _validate_list(commands, "validation_plan.commands", errors)
    _validate_string_list(success_criteria, "validation_plan.success_criteria", errors)
    if required and not commands:
        blockers.append("Required validation_plan has no commands.")
    return dict(value)


def _validate_required_mapping(
    value: Any,
    required_fields: Sequence[str],
    label: str,
    errors: list[str],
) -> None:
    if not isinstance(value, Mapping):
        errors.append(f"{label} must be an object.")
        return
    _require_fields(value, required_fields, label, errors)


def _require_fields(
    mapping: Mapping[str, Any],
    fields: Iterable[str],
    label: str,
    errors: list[str],
) -> None:
    for field_name in fields:
        if field_name not in mapping:
            errors.append(f"{label}.{field_name} is required.")


def _validate_non_empty_string(
    mapping: Mapping[str, Any],
    field_name: str,
    label: str,
    errors: list[str],
) -> None:
    if field_name in mapping and not str(mapping.get(field_name) or "").strip():
        errors.append(f"{label}.{field_name} must be a non-empty string.")


def _validate_string_list(
    value: Any,
    label: str,
    errors: list[str],
    *,
    allow_dicts: bool = False,
) -> None:
    if not isinstance(value, list):
        errors.append(f"{label} must be a list.")
        return
    for index, item in enumerate(value):
        if isinstance(item, str):
            if not item.strip():
                errors.append(f"{label}[{index}] must not be empty.")
        elif allow_dicts and isinstance(item, Mapping):
            if not str(item.get("name") or "").strip():
                errors.append(f"{label}[{index}].name is required.")
        else:
            errors.append(f"{label}[{index}] must be a string" + (" or object." if allow_dicts else "."))


def _validate_list(value: Any, label: str, errors: list[str]) -> None:
    if not isinstance(value, list):
        errors.append(f"{label} must be a list.")


def _is_unresolved_conflict(conflict: Mapping[str, Any]) -> bool:
    status = str(conflict.get("status") or "").strip()
    if not status:
        return True
    return status in UNRESOLVED_CONFLICT_STATUSES
