from __future__ import annotations

import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from collaboration.legacy_guard import assert_legacy_execution_allowed
from task_plan_schema import load_task_plan, unresolved_conflicts, validate_task_plan


@dataclass
class DecisionOption:
    option: str
    label: str
    consequence: str
    recommended: bool = False
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "option": self.option,
            "label": self.label,
            "description": self.description,
            "consequence": self.consequence,
            "recommended": self.recommended,
        }


@dataclass
class DecisionPrompt:
    prompt_id: str
    question: str
    summary: str
    options: list[DecisionOption]
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_id": self.prompt_id,
            "question": self.question,
            "summary": self.summary,
            "options": [item.to_dict() for item in self.options],
            "details": dict(self.details),
        }


@dataclass
class ExecutionGateResult:
    ok: bool
    status: str
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    decision_prompts: list[DecisionPrompt] = field(default_factory=list)
    checked_stage_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "decision_prompts": [item.to_dict() for item in self.decision_prompts],
            "checked_stage_id": self.checked_stage_id,
        }


def run_execution_gate_file(
    task_plan_path: str | Path,
    *,
    stage_id: str = "",
    provider_health: Mapping[str, Any] | None = None,
    require_clean_repo: bool = True,
    require_tracked_targets: bool = True,
) -> ExecutionGateResult:
    try:
        plan = load_task_plan(task_plan_path)
        assert_legacy_execution_allowed(task_plan_path, task_id=plan.get("task_id"))
    except Exception as exc:
        return ExecutionGateResult(False, "blocked", blockers=[f"Could not load task plan: {exc}"])
    return run_execution_gate(
        plan,
        stage_id=stage_id,
        provider_health=provider_health,
        require_clean_repo=require_clean_repo,
        require_tracked_targets=require_tracked_targets,
    )


def run_execution_gate(
    plan: Mapping[str, Any],
    *,
    stage_id: str = "",
    provider_health: Mapping[str, Any] | None = None,
    require_clean_repo: bool = True,
    require_tracked_targets: bool = True,
) -> ExecutionGateResult:
    blockers: list[str] = []
    warnings: list[str] = []
    decision_prompts: list[DecisionPrompt] = []

    validation = validate_task_plan(plan)
    blockers.extend(validation.blockers)
    warnings.extend(validation.warnings)
    if validation.errors:
        blockers.extend(f"Schema error: {item}" for item in validation.errors)

    status = str(plan.get("status") or "")
    if status == "requires_user_decision":
        blockers.append("Task requires a user decision before execution.")
    elif status != "ready_for_execution":
        blockers.append(f"Task status must be ready_for_execution before patch execution, got {status or '(missing)'}.")

    conflicts = unresolved_conflicts(plan)
    for conflict in conflicts:
        decision_prompts.append(_prompt_from_conflict(conflict))

    required_decisions = _decision_points_requiring_user(plan)
    if required_decisions:
        ids = ", ".join(str(item.get("decision_id") or "(missing)") for item in required_decisions)
        blockers.append(f"User decision required before execution: {ids}")
    for decision in required_decisions:
        decision_prompts.append(_prompt_from_decision_point(decision))

    stage = _find_stage(plan, stage_id)
    if stage_id and stage is None:
        blockers.append(f"Stage {stage_id!r} was not found in task_plan.workflow.")
    elif stage is not None:
        stage_status = str(stage.get("status") or "")
        if stage_status not in {"pending", "in_progress"}:
            blockers.append(f"Stage {stage.get('stage_id')} is not executable from status {stage_status!r}.")

    validation_plan = plan.get("validation_plan") if isinstance(plan, Mapping) else {}
    if not isinstance(validation_plan, Mapping) or not validation_plan.get("commands"):
        blockers.append("validation_plan.commands must be defined before patch execution.")

    if not plan.get("semantic_invariants"):
        blockers.append("semantic_invariants must be defined before patch execution.")

    repo_root = _repo_root_from_plan(plan)
    if repo_root is not None:
        blockers.extend(_git_repo_blockers(repo_root, require_clean_repo=require_clean_repo))
        if require_tracked_targets:
            blockers.extend(_target_tracking_blockers(repo_root, _target_files_from_plan(plan)))
    else:
        blockers.append("source_assets.project_root is required for execution gate checks.")

    blockers.extend(_provider_health_blockers(provider_health))

    deduped_blockers = _unique(blockers)
    result_status = "ready" if not deduped_blockers else "blocked"
    return ExecutionGateResult(
        ok=not deduped_blockers,
        status=result_status,
        blockers=deduped_blockers,
        warnings=_unique(warnings),
        decision_prompts=decision_prompts,
        checked_stage_id=stage_id,
    )


def _prompt_from_conflict(conflict: Mapping[str, Any]) -> DecisionPrompt:
    conflict_id = str(conflict.get("conflict_id") or "conflict")
    question = str(conflict.get("question") or "How should this conflict be resolved?")
    summary = str(conflict.get("description") or conflict.get("conflict_type") or conflict_id)
    raw_options = conflict.get("decision_options")
    options = _options_from_raw(raw_options)
    if not options:
        options = [
            DecisionOption(
                option="replan",
                label="重规划",
                description="保持自动化安全边界，先修正任务书。",
                consequence="Task remains blocked until the plan is updated.",
                recommended=True,
            ),
            DecisionOption(
                option="accept_risk",
                label="接受风险",
                description="允许当前计划继续，需在任务书记录口径变化。",
                consequence="Execution may proceed only after the conflict is marked resolved.",
            ),
        ]
    return DecisionPrompt(
        prompt_id=f"conflict:{conflict_id}",
        question=question,
        summary=summary,
        options=options,
        details=dict(conflict),
    )


def _prompt_from_decision_point(decision: Mapping[str, Any]) -> DecisionPrompt:
    decision_id = str(decision.get("decision_id") or "decision")
    question = str(decision.get("question") or "Choose how to continue.")
    summary = str(decision.get("summary") or decision.get("consequence") or question)
    options = _options_from_raw(decision.get("options"))
    if not options:
        default_answer = str(decision.get("default_answer") or "").lower()
        yes_recommended = default_answer in {"yes", "true", "allow"}
        options = [
            DecisionOption(
                option="no",
                label="不允许",
                consequence="Execution stays within the current task scope.",
                recommended=not yes_recommended,
            ),
            DecisionOption(
                option="yes",
                label="允许",
                consequence="Execution may proceed with the explicitly confirmed choice.",
                recommended=yes_recommended,
            ),
        ]
    return DecisionPrompt(
        prompt_id=f"decision:{decision_id}",
        question=question,
        summary=summary,
        options=options,
        details=dict(decision),
    )


def _options_from_raw(value: Any) -> list[DecisionOption]:
    if not isinstance(value, list):
        return []
    options: list[DecisionOption] = []
    for item in value[:3]:
        if not isinstance(item, Mapping):
            continue
        option = str(item.get("option") or "")
        label = str(item.get("label") or option or "Option")
        consequence = str(item.get("consequence") or item.get("description") or "")
        if not option or not consequence:
            continue
        options.append(
            DecisionOption(
                option=option,
                label=label,
                description=str(item.get("description") or ""),
                consequence=consequence,
                recommended=bool(item.get("recommended")),
            )
        )
    return options


def _decision_points_requiring_user(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    decisions = plan.get("decision_points") if isinstance(plan, Mapping) else []
    if not isinstance(decisions, list):
        return []
    return [
        dict(item) for item in decisions if isinstance(item, Mapping) and bool(item.get("requires_user_confirmation"))
    ]


def _find_stage(plan: Mapping[str, Any], stage_id: str) -> Mapping[str, Any] | None:
    workflow = plan.get("workflow") if isinstance(plan, Mapping) else []
    if not isinstance(workflow, list) or not stage_id:
        return None
    for stage in workflow:
        if isinstance(stage, Mapping) and str(stage.get("stage_id") or "") == stage_id:
            return stage
    return None


def _repo_root_from_plan(plan: Mapping[str, Any]) -> Path | None:
    assets = plan.get("source_assets") if isinstance(plan, Mapping) else {}
    root = assets.get("project_root") if isinstance(assets, Mapping) else ""
    return Path(str(root)).resolve() if root else None


def _target_files_from_plan(plan: Mapping[str, Any]) -> list[str]:
    assets = plan.get("source_assets") if isinstance(plan, Mapping) else {}
    targets = assets.get("target_files") if isinstance(assets, Mapping) else []
    if not isinstance(targets, list):
        return []
    return [str(item) for item in targets if str(item).strip()]


def _git_repo_blockers(repo_root: Path, *, require_clean_repo: bool) -> list[str]:
    blockers: list[str] = []
    if not repo_root.exists():
        return [f"Project root does not exist: {repo_root}"]
    if not _run_git(repo_root, ["rev-parse", "--is-inside-work-tree"]).ok:
        return [f"Project root is not a git work tree: {repo_root}"]
    if require_clean_repo:
        status = _run_git(repo_root, ["status", "--porcelain"])
        if not status.ok:
            blockers.append(f"Could not inspect git status: {status.stderr or status.stdout}")
        elif status.stdout.strip():
            blockers.append("Git work tree is not clean.")
    return blockers


def _target_tracking_blockers(repo_root: Path, target_files: Iterable[str]) -> list[str]:
    blockers: list[str] = []
    for rel in target_files:
        result = _run_git(repo_root, ["ls-files", "--error-unmatch", rel])
        if not result.ok:
            blockers.append(f"Target file is not tracked by git: {rel}")
    return blockers


def _provider_health_blockers(provider_health: Mapping[str, Any] | None) -> list[str]:
    if provider_health is None:
        return []
    blockers: list[str] = []
    for provider, health in provider_health.items():
        ok = bool(health.get("ok")) if isinstance(health, Mapping) else bool(health)
        required = bool(health.get("required", True)) if isinstance(health, Mapping) else True
        if required and not ok:
            blockers.append(f"Required provider is unavailable: {provider}")
    return blockers


@dataclass
class _GitResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""


def _run_git(repo_root: Path, args: list[str]) -> _GitResult:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            text=True,
            capture_output=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _GitResult(False, stderr=str(exc))
    return _GitResult(result.returncode == 0, result.stdout, result.stderr)


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    clean: list[str] = []
    for item in items:
        text = str(item)
        if text and text not in seen:
            seen.add(text)
            clean.append(text)
    return clean
