from __future__ import annotations

import copy
import datetime as _dt
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from code_context_index import build_code_context_pack
from task_plan_schema import unresolved_conflicts

EDITABLE_SUFFIXES = {
    ".py",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".adoc",
    ".csv",
}

QUANT_KEYWORDS = (
    "quant",
    "strategy",
    "backtest",
    "walk-forward",
    "walk forward",
    "wf",
    "optimizer",
    "optimization",
    "indicator",
    "signal",
    "position",
    "pnl",
    "best params",
    "gpu",
    "cache",
    "寻优",
    "回测",
    "策略",
    "指标",
    "信号",
    "仓位",
    "缓存",
    "加速",
)


def generate_task_plan(
    *,
    user_task: str,
    committee_report: str = "",
    attachments: Iterable[str] | None = None,
    project_root: str | Path | None = None,
    models: Iterable[str] | None = None,
    report_path: str = "",
    created_by: str = "multi_model_committee",
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    """Build a conservative task_plan.json from a chat task and committee report."""

    root = _resolve_project_root(project_root, attachments or [])
    timestamp = now or _dt.datetime.now()
    context = {
        "user_task": user_task,
        "committee_report": committee_report,
        "attachments": list(attachments or []),
        "project_root": str(root),
        "models": list(models or []),
        "report_path": report_path,
        "created_by": created_by,
        "now": timestamp,
    }
    fallback = _fallback_task_plan(context)
    embedded = _extract_embedded_task_plan(committee_report)
    if embedded:
        plan = _merge_plan_defaults(fallback, embedded)
    else:
        plan = fallback
    return normalize_generated_task_plan(plan)


def normalize_generated_task_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    normalized = copy.deepcopy(dict(plan))
    conflicts = normalized.get("conflicts") if isinstance(normalized.get("conflicts"), list) else []
    decisions = normalized.get("decision_points") if isinstance(normalized.get("decision_points"), list) else []
    has_unresolved = bool(unresolved_conflicts(normalized))
    has_required_decisions = any(
        isinstance(item, Mapping) and bool(item.get("requires_user_confirmation")) for item in decisions
    )
    if has_unresolved or has_required_decisions:
        normalized["status"] = "requires_user_decision"
    elif str(normalized.get("status") or "") not in {"analysis_completed", "ready_for_execution"}:
        normalized["status"] = "analysis_completed"
    if normalized["status"] == "ready_for_execution":
        normalized["status"] = "analysis_completed"
    normalized["conflicts"] = [dict(item) for item in conflicts if isinstance(item, Mapping)]
    normalized["decision_points"] = [dict(item) for item in decisions if isinstance(item, Mapping)]
    return normalized


def task_plan_decision_prompts(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    prompts: list[dict[str, Any]] = []
    for conflict in unresolved_conflicts(plan):
        options = _decision_options(conflict.get("decision_options"))
        if not options:
            options = [
                {
                    "option": "replan",
                    "label": "重规划",
                    "consequence": "保持阻塞状态，先补齐任务书。",
                    "recommended": True,
                },
                {
                    "option": "accept_risk",
                    "label": "接受风险",
                    "consequence": "记录口径变化后才允许继续。",
                },
            ]
        prompts.append(
            {
                "prompt_id": f"conflict:{conflict.get('conflict_id') or 'conflict'}",
                "question": conflict.get("question") or "请选择该冲突的处理方式。",
                "summary": conflict.get("description") or conflict.get("conflict_type") or "",
                "options": options,
                "details": dict(conflict),
            }
        )
    decisions = plan.get("decision_points") if isinstance(plan, Mapping) else []
    if isinstance(decisions, list):
        for decision in decisions:
            if not isinstance(decision, Mapping) or not decision.get("requires_user_confirmation"):
                continue
            options = _decision_options(decision.get("options"))
            if not options:
                options = [
                    {
                        "option": "no",
                        "label": "不允许",
                        "consequence": "执行阶段只能保持在当前 stage scope 内。",
                        "recommended": True,
                    },
                    {
                        "option": "yes",
                        "label": "允许",
                        "consequence": "记录人工确认后允许继续。",
                    },
                ]
            prompts.append(
                {
                    "prompt_id": f"decision:{decision.get('decision_id') or 'decision'}",
                    "question": decision.get("question") or "请选择如何继续。",
                    "summary": decision.get("consequence") or decision.get("question") or "",
                    "options": options,
                    "details": dict(decision),
                }
            )
    return prompts


def resolve_task_plan_decision(
    plan: Mapping[str, Any],
    *,
    prompt_id: str,
    selected_option: str,
    resolved_by: str = "user",
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    updated = copy.deepcopy(dict(plan))
    stamp = (now or _dt.datetime.now(_dt.timezone.utc)).isoformat(timespec="seconds")
    prompt_type, _, prompt_key = str(prompt_id or "").partition(":")
    selected = str(selected_option or "").strip()
    resolved = False
    event: dict[str, Any] = {
        "timestamp": stamp,
        "role": resolved_by,
        "stage_id": "",
        "action": "resolve_task_plan_decision",
        "result": "resolved",
        "notes": f"{prompt_id} -> {selected}",
        "decision": {
            "prompt_id": prompt_id,
            "selected_option": selected,
        },
    }

    if prompt_type == "conflict":
        for conflict in updated.get("conflicts", []) if isinstance(updated.get("conflicts"), list) else []:
            if not isinstance(conflict, dict):
                continue
            if str(conflict.get("conflict_id") or "") != prompt_key:
                continue
            option = _find_option(conflict.get("decision_options"), selected)
            conflict["selected_option"] = selected
            conflict["selected_label"] = option.get("label", selected) if option else selected
            conflict["resolved_at"] = stamp
            conflict["resolved_by"] = resolved_by
            conflict["resolution"] = option.get("consequence", "") if option else f"Selected {selected}."
            conflict["status"] = "accepted" if selected.startswith("accept_") else "resolved"
            event["decision"]["conflict_id"] = prompt_key
            event["decision"]["consequence"] = conflict["resolution"]
            resolved = True
            break
    elif prompt_type == "decision":
        for decision in updated.get("decision_points", []) if isinstance(updated.get("decision_points"), list) else []:
            if not isinstance(decision, dict):
                continue
            if str(decision.get("decision_id") or "") != prompt_key:
                continue
            option = _find_option(decision.get("options"), selected)
            decision["selected_answer"] = selected
            decision["selected_label"] = option.get("label", selected) if option else selected
            decision["requires_user_confirmation"] = False
            decision["resolved_at"] = stamp
            decision["resolved_by"] = resolved_by
            event["decision"]["decision_id"] = prompt_key
            event["decision"]["consequence"] = (
                option.get("consequence", "") if option else decision.get("consequence", "")
            )
            resolved = True
            break

    if not resolved:
        event["result"] = "not_found"
        event["notes"] = f"Decision prompt not found: {prompt_id}"
    updated.setdefault("execution_log", [])
    if isinstance(updated["execution_log"], list):
        updated["execution_log"].append(event)
    return normalize_generated_task_plan(updated)


def first_executable_stage_id(plan: Mapping[str, Any]) -> str:
    workflow = plan.get("workflow") if isinstance(plan, Mapping) else []
    if not isinstance(workflow, list):
        return ""
    for stage in workflow:
        if isinstance(stage, Mapping) and str(stage.get("status") or "") in {"pending", "in_progress"}:
            return str(stage.get("stage_id") or "")
    return ""


def build_patch_lab_requirement(plan: Mapping[str, Any], *, stage_id: str = "") -> str:
    stage = _stage_by_id(plan, stage_id) if stage_id else None
    if stage is None:
        stage_id = first_executable_stage_id(plan)
        stage = _stage_by_id(plan, stage_id) if stage_id else None
    lines = [
        "# Task Plan Execution",
        "",
        f"Task ID: {plan.get('task_id', '')}",
        f"Title: {plan.get('task_title', '')}",
        f"Stage: {stage_id or '(not selected)'}",
        "",
        "Objective:",
        str((stage or {}).get("objective") or plan.get("task_title") or ""),
        "",
        "Allowed changes:",
    ]
    lines.extend(f"- {item}" for item in _string_items(plan.get("allowed_changes")))
    lines.extend(["", "Forbidden changes:"])
    lines.extend(f"- {item}" for item in _string_items(plan.get("forbidden_changes")))
    lines.extend(["", "Semantic invariants:"])
    for item in plan.get("semantic_invariants", []) if isinstance(plan.get("semantic_invariants"), list) else []:
        if isinstance(item, Mapping):
            lines.append(f"- {item.get('name')}: {item.get('description')}")
        else:
            lines.append(f"- {item}")
    scope = stage.get("scope") if isinstance(stage, Mapping) and isinstance(stage.get("scope"), Mapping) else {}
    related_symbols = (
        scope.get("related_symbols")
        if isinstance(scope, Mapping) and isinstance(scope.get("related_symbols"), list)
        else []
    )
    must_review = (
        scope.get("must_review_symbols")
        if isinstance(scope, Mapping) and isinstance(scope.get("must_review_symbols"), list)
        else []
    )
    if related_symbols or must_review:
        lines.extend(["", "Stage scope - must inspect related symbols:"])
        if must_review:
            lines.extend(f"- {item}" for item in _string_items(must_review[:20]))
        else:
            for item in related_symbols[:20]:
                if not isinstance(item, Mapping):
                    continue
                lines.append(
                    "- "
                    + f"{item.get('file')}:{item.get('start_line')}-{item.get('end_line')} "
                    + f"{item.get('symbol') or item.get('name')} ({item.get('kind')})"
                )
    validation = plan.get("validation_plan") if isinstance(plan.get("validation_plan"), Mapping) else {}
    lines.extend(["", "Validation commands:"])
    lines.extend(f"- {cmd}" for cmd in _string_items(validation.get("commands")))
    lines.extend(["", "Patch Lab must execute only this stage and append evidence to task_plan.json."])
    return "\n".join(lines).strip()


def summarize_task_plan(plan: Mapping[str, Any]) -> str:
    conflicts = unresolved_conflicts(plan)
    prompts = task_plan_decision_prompts(plan)
    stage_id = first_executable_stage_id(plan)
    assets = plan.get("source_assets") if isinstance(plan.get("source_assets"), Mapping) else {}
    targets = (
        assets.get("target_files")
        if isinstance(assets, Mapping) and isinstance(assets.get("target_files"), list)
        else []
    )
    stage = _stage_by_id(plan, stage_id) if stage_id else None
    scope = stage.get("scope") if isinstance(stage, Mapping) and isinstance(stage.get("scope"), Mapping) else {}
    related_symbols = (
        scope.get("related_symbols")
        if isinstance(scope, Mapping) and isinstance(scope.get("related_symbols"), list)
        else []
    )
    lines = [
        "# Task Plan",
        "",
        f"ID: {plan.get('task_id', '')}",
        f"Status: {plan.get('status', '')}",
        f"Title: {plan.get('task_title', '')}",
        f"Next stage: {stage_id or '(none)'}",
        f"Target files: {len(targets)}",
        f"Related symbols: {len(related_symbols)}",
        f"Unresolved conflicts: {len(conflicts)}",
        f"Decision prompts: {len(prompts)}",
    ]
    if conflicts:
        lines.extend(["", "Conflicts:"])
        lines.extend(f"- {item.get('conflict_id')}: {item.get('description')}" for item in conflicts)
    return "\n".join(lines)


def _fallback_task_plan(context: Mapping[str, Any]) -> dict[str, Any]:
    now = context["now"]
    if isinstance(now, _dt.datetime):
        created_at = now.isoformat(timespec="seconds")
        task_id = now.strftime("TASK-%Y%m%d-%H%M%S")
    else:
        created_at = _dt.datetime.now().isoformat(timespec="seconds")
        task_id = _dt.datetime.now().strftime("TASK-%Y%m%d-%H%M%S")
    user_task = str(context.get("user_task") or "").strip()
    report = str(context.get("committee_report") or "")
    root = Path(str(context.get("project_root") or Path.cwd())).resolve()
    attachments = [str(item) for item in context.get("attachments", []) if str(item).strip()]
    report_path = str(context.get("report_path") or "").strip()
    target_files, reference_logs = _split_assets(root, attachments, report_path)
    combined = "\n".join([user_task, report, " ".join(target_files), " ".join(reference_logs)])
    quant = _is_quant_task(combined)
    conflicts = _detect_conflicts(combined, quant)
    status = "requires_user_decision" if conflicts else "analysis_completed"
    title = _task_title(user_task, report)
    semantic_invariants = _semantic_invariants(quant)
    validation_commands = _validation_commands(target_files, quant)
    code_scope = _build_code_scope(root, target_files, query=combined)
    return {
        "schema_version": "0.1",
        "task_id": task_id,
        "task_title": title,
        "task_type": "quant_strategy_workflow" if quant else "system_workflow_refactor",
        "created_at": created_at,
        "created_by": str(context.get("created_by") or "multi_model_committee"),
        "status": status,
        "background": {
            "user_goal": user_task or title,
            "current_problem": _clip(report or "Committee report did not provide a structured task plan.", 700),
            "design_principle": "Use task_plan.json as the single execution contract across analysis, patch, and validation.",
        },
        "source_assets": {
            "project_root": str(root),
            "target_files": target_files,
            "reference_logs": reference_logs,
            "baseline_commit": None,
            "notes": "Generated from Command Chat. Patch Lab must use target_files as editable scope.",
            "code_index": code_scope["code_index"],
        },
        "recognized_baseline": {
            "what_user_accepts": [
                "The committee report is accepted as analysis context, not as executable instructions."
            ],
            "what_user_wants_to_improve": [
                "Reduce handoff ambiguity between analysis and patch stages.",
                "Block patch execution when unresolved semantic conflicts exist.",
            ],
        },
        "semantic_invariants": semantic_invariants,
        "allowed_changes": _allowed_changes(quant),
        "forbidden_changes": _forbidden_changes(quant),
        "conflicts": conflicts,
        "decision_points": [],
        "workflow": [
            {
                "stage_id": "S1",
                "stage_name": "Patch Lab Execution",
                "owner_role": "patch_lab",
                "status": "pending",
                "objective": title,
                "inputs": ["task_plan.json", *reference_logs],
                "outputs": ["patch proposal", "validation result", "task_plan evidence"],
                "scope": code_scope["stage_scope"],
                "acceptance_criteria": [
                    "Execution gatekeeper passes before any model patch call.",
                    "Patch proposal stays within source_assets.target_files.",
                    "Patch proposal explicitly considers workflow.scope.related_symbols before editing.",
                    "Patch result and validation result are appended as evidence.",
                ],
                "blocked_reason": None,
                "evidence": [],
            }
        ],
        "validation_plan": {
            "required": True,
            "validation_type": "quant_ab_validation" if quant else "unit_and_compile_checks",
            "commands": validation_commands,
            "success_criteria": _success_criteria(quant),
        },
        "handoff_protocol": {
            "single_source_of_truth": "task_plan.json",
            "rules": [
                "Each model reads the same task_plan.json.",
                "Each role only updates its own stage_id.",
                "Each action appends evidence and never overwrites history.",
                "Unresolved conflicts block Patch Lab execution.",
            ],
        },
        "execution_log": [
            {
                "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
                "role": "task_plan_generator",
                "stage_id": "",
                "action": "generate_task_plan",
                "result": status,
                "model_aliases": list(context.get("models") or []),
                "notes": "Generated from Command Chat report.",
            }
        ],
        "final_review": {
            "required": True,
            "review_questions": [
                "Did execution follow task_plan.json?",
                "Were unresolved conflicts blocked before patching?",
                "Did validation evidence support the final status?",
            ],
            "status": "pending",
        },
    }


def _split_assets(root: Path, attachments: list[str], report_path: str) -> tuple[list[str], list[str]]:
    target_files: list[str] = []
    reference_logs: list[str] = []
    for raw in attachments:
        path = Path(raw)
        try:
            resolved = path.resolve()
        except OSError:
            reference_logs.append(raw)
            continue
        if not resolved.exists():
            reference_logs.append(raw)
            continue
        if _is_inside(resolved, root) and (resolved.is_dir() or resolved.suffix.lower() in EDITABLE_SUFFIXES):
            target_files.append(_relative_to_root(resolved, root))
        else:
            reference_logs.append(str(resolved))
    if report_path:
        reference_logs.append(report_path)
    return _unique(target_files), _unique(reference_logs)


def _resolve_project_root(project_root: str | Path | None, attachments: Iterable[str]) -> Path:
    supplied_root = Path(project_root or Path.cwd()).resolve()
    attachment_paths: list[Path] = []
    for raw in attachments:
        try:
            path = Path(str(raw)).resolve()
        except OSError:
            continue
        if path.exists():
            attachment_paths.append(path)

    editable_paths = [item for item in attachment_paths if _is_editable_asset(item)]
    if not editable_paths:
        return supplied_root

    inside_supplied = [item for item in editable_paths if _is_inside(item, supplied_root)]
    if inside_supplied:
        return supplied_root

    inferred_roots = [_asset_project_root(item) for item in editable_paths]
    unique_roots = _unique([str(item) for item in inferred_roots])
    if len(unique_roots) == 1:
        return Path(unique_roots[0]).resolve()
    return supplied_root


def _is_editable_asset(path: Path) -> bool:
    return path.is_dir() or path.suffix.lower() in EDITABLE_SUFFIXES


def _asset_project_root(path: Path) -> Path:
    start = path if path.is_dir() else path.parent
    git_root = _find_git_root(start)
    return git_root or start


def _find_git_root(path: Path) -> Path | None:
    current = path.resolve()
    candidates = [current, *current.parents]
    for candidate in candidates:
        if (candidate / ".git").exists():
            return candidate
    return None


def _build_code_scope(root: Path, target_files: list[str], query: str) -> dict[str, Any]:
    abs_files = [root / item for item in target_files if str(item).lower().endswith(".py")]
    if not abs_files:
        notes = ["No Python target files were available for code index scope."]
        return {
            "code_index": {
                "enabled": False,
                "query_terms": [],
                "related_symbols": [],
                "notes": notes,
            },
            "stage_scope": {
                "editable_files": list(target_files),
                "related_symbols": [],
                "must_review_symbols": [],
                "notes": notes,
            },
        }
    try:
        pack = build_code_context_pack(abs_files, query=query, max_snippets=12, context_radius=8)
    except Exception as exc:
        notes = [f"Code index scope generation failed: {exc}"]
        return {
            "code_index": {
                "enabled": False,
                "query_terms": [],
                "related_symbols": [],
                "notes": notes,
            },
            "stage_scope": {
                "editable_files": list(target_files),
                "related_symbols": [],
                "must_review_symbols": [],
                "notes": notes,
            },
        }
    related: list[dict[str, Any]] = []
    for symbol in pack.symbols[:24]:
        file_path = Path(symbol.file_path)
        try:
            rel_file = _relative_to_root(file_path.resolve(), root)
        except Exception:
            rel_file = str(file_path)
        related.append(
            {
                "symbol": symbol.qualified_name,
                "name": symbol.name,
                "kind": symbol.kind,
                "file": rel_file,
                "start_line": symbol.start_line,
                "end_line": symbol.end_line,
                "calls": list(symbol.calls[:12]),
            }
        )
    notes = list(pack.notes)
    if not related:
        notes.append("No query-specific symbols were matched; Patch Lab should inspect target files directly.")
    return {
        "code_index": {
            "enabled": True,
            "query_terms": list(pack.query_terms),
            "related_symbols": related,
            "notes": notes,
        },
        "stage_scope": {
            "editable_files": list(target_files),
            "related_symbols": related,
            "must_review_symbols": [
                f"{item['file']}:{item['start_line']}-{item['end_line']} {item['symbol']}" for item in related[:12]
            ],
            "notes": notes,
        },
    }


def _detect_conflicts(text: str, quant: bool) -> list[dict[str, Any]]:
    clean = text.lower()
    conflicts: list[dict[str, Any]] = []
    has_indbank_all = "indbank(tr_x_all" in clean or "indbank (tr_x_all" in clean
    has_indbank_window = "indbank(tr_x)" in clean or "indbank (tr_x)" in clean
    has_shared_cache = any(
        term in clean for term in ("shared cache", "shared-history", "full-window", "全窗口", "共享缓存")
    )
    if quant and ((has_indbank_all and has_indbank_window) or (has_indbank_all and has_shared_cache)):
        conflicts.append(
            {
                "conflict_id": "C001",
                "conflict_type": "semantic_preservation_vs_shared_cache",
                "description": "Shared full-window indicator bank may change indicator values compared with per-window recalculation.",
                "status": "requires_user_decision",
                "question": "指标缓存应保持原口径，还是接受新的共享历史口径？",
                "decision_options": [
                    {
                        "option": "strict_semantic_preservation",
                        "label": "保持原口径",
                        "consequence": "Do not reuse one full-window bank across different Lx windows.",
                        "recommended": True,
                    },
                    {
                        "option": "accept_new_shared_history_semantics",
                        "label": "接受新口径",
                        "consequence": "Treat shared-history bank as a new strategy version and rerun walk-forward.",
                    },
                ],
            }
        )
    return conflicts


def _semantic_invariants(quant: bool) -> list[dict[str, str]]:
    invariants = [
        {
            "name": "execution_must_follow_task_plan",
            "description": "Patch Lab must execute only the confirmed task_plan.json stage.",
            "validation": "Evidence references the active stage_id.",
        },
        {
            "name": "unresolved_conflicts_block_patch",
            "description": "Unresolved conflicts must block patch execution.",
            "validation": "execution_gatekeeper returns blocked.",
        },
    ]
    if quant:
        invariants.extend(
            [
                {
                    "name": "signals_must_match_baseline",
                    "description": "Signal generation must match the accepted baseline unless a new strategy version is confirmed.",
                    "validation": "Run A/B comparison on fixed symbols, dates, and seed.",
                },
                {
                    "name": "positions_and_pnl_must_match_baseline",
                    "description": "Positions, pnl, and best params must match the baseline for semantic-preserving optimization.",
                    "validation": "Compare baseline and candidate outputs before claiming equivalent acceleration.",
                },
            ]
        )
    return invariants


def _allowed_changes(quant: bool) -> list[str]:
    changes = ["code structure within the confirmed stage", "logging and evidence output", "validation command wiring"]
    if quant:
        changes.extend(
            ["runtime performance", "memory usage", "local cache implementation that preserves accepted semantics"]
        )
    return changes


def _forbidden_changes(quant: bool) -> list[str]:
    changes = ["executing outside the active stage_id", "editing files outside source_assets.target_files"]
    if quant:
        changes.extend(
            [
                "indicator calculation scope changes without explicit user decision",
                "training window semantics changes without explicit user decision",
                "signal generation logic changes without A/B validation",
            ]
        )
    return changes


def _validation_commands(target_files: list[str], quant: bool) -> list[str]:
    py_targets = [item for item in target_files if item.lower().endswith(".py")]
    commands: list[str] = []
    if py_targets:
        commands.append("python -m py_compile " + " ".join(_shell_quote(item) for item in py_targets[:12]))
    if quant:
        commands.append("python -m unittest discover tests")
    if not commands:
        commands.append("python -m unittest discover tests")
    return commands


def _success_criteria(quant: bool) -> list[str]:
    criteria = [
        "All validation commands exit successfully.",
        "Patch evidence is appended to task_plan.json.",
    ]
    if quant:
        criteria.extend(
            [
                "Baseline and candidate use fixed symbols, date range, and seed.",
                "Signals, positions, pnl, and best params match unless a new strategy version was confirmed.",
            ]
        )
    return criteria


def _extract_embedded_task_plan(text: str) -> dict[str, Any]:
    for block in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", flags=re.DOTALL | re.IGNORECASE):
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and _looks_like_task_plan(payload):
            return payload
    return {}


def _looks_like_task_plan(payload: Mapping[str, Any]) -> bool:
    return bool(payload.get("task_id") or payload.get("task_title") or payload.get("workflow"))


def _merge_plan_defaults(defaults: Mapping[str, Any], embedded: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(dict(defaults))
    for key, value in embedded.items():
        if value in (None, "", []):
            continue
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            nested = dict(merged[key])
            nested.update(value)
            merged[key] = nested
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _decision_options(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    options: list[dict[str, Any]] = []
    for item in value[:3]:
        if not isinstance(item, Mapping):
            continue
        option = str(item.get("option") or "").strip()
        consequence = str(item.get("consequence") or item.get("description") or "").strip()
        if not option or not consequence:
            continue
        options.append(
            {
                "option": option,
                "label": str(item.get("label") or option)[:32],
                "consequence": consequence,
                "recommended": bool(item.get("recommended")),
            }
        )
    return options


def _find_option(value: Any, selected: str) -> dict[str, Any]:
    for option in _decision_options(value):
        if option.get("option") == selected:
            return option
    return {}


def _stage_by_id(plan: Mapping[str, Any], stage_id: str) -> Mapping[str, Any] | None:
    workflow = plan.get("workflow") if isinstance(plan, Mapping) else []
    if not isinstance(workflow, list):
        return None
    for stage in workflow:
        if isinstance(stage, Mapping) and str(stage.get("stage_id") or "") == stage_id:
            return stage
    return None


def _is_quant_task(text: str) -> bool:
    clean = (text or "").lower()
    return any(keyword.lower() in clean for keyword in QUANT_KEYWORDS)


def _task_title(user_task: str, report: str) -> str:
    source = user_task.strip() or report.strip() or "Task plan execution"
    first = re.sub(r"\s+", " ", source.splitlines()[0]).strip()
    return _clip(first, 80).rstrip(".") or "Task plan execution"


def _clip(text: str, limit: int) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    return clean if len(clean) <= limit else clean[: limit - 3].rstrip() + "..."


def _shell_quote(value: str) -> str:
    return f'"{value}"' if any(ch.isspace() for ch in value) else value


def _string_items(value: Any) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _relative_to_root(path: Path, root: Path) -> str:
    return str(path.relative_to(root)).replace("\\", "/")


def _unique(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    clean: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            clean.append(text)
    return clean
