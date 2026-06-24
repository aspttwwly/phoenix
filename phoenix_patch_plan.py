from __future__ import annotations

import datetime as _dt
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

try:
    from .model_committee_patch import ControlledPatchWorkflow
except ImportError:  # pragma: no cover - supports running as a script.
    from model_committee_patch import ControlledPatchWorkflow


PATCH_WORK_ORDER_SCHEMA_VERSION = "phoenix_patch_work_order_v1"
WORK_ORDER_QUEUE_SCHEMA_VERSION = "phoenix_work_order_queue_v1"
WORK_ORDER_QUEUE_DOSSIER_SCHEMA_VERSION = "phoenix_work_order_queue_dossier_v1"


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_.-]+", "-", value.strip()).strip("-")
    return clean[:80] or "patch-work-order"


def _clean_list(values: Iterable[Any] | None) -> list[str]:
    return [str(item).strip() for item in values or [] if str(item).strip()]


def _unique_preserving_order(values: Iterable[Any]) -> list[str]:
    seen = set()
    unique: list[str] = []
    for raw in values:
        item = str(raw or "").strip()
        if not item or item in seen:
            continue
        seen.add(item)
        unique.append(item)
    return unique


def _eval_summary_has_failure(summary: str) -> bool:
    values = re.findall(r"failed=(\d+)", str(summary or ""))
    return any(int(value) > 0 for value in values)


class PhoenixPatchPlanStore:
    """Writes local, auditable patch work orders without applying any patch."""

    blocked_top_level_paths = ControlledPatchWorkflow.blocked_top_level_paths | {
        ".secrets",
        "provider_health",
        "research_projects",
        "stage_plans",
    }
    blocked_file_names = ControlledPatchWorkflow.blocked_file_names | {
        "autopilot_config.json",
    }

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.work_orders_root = self.root / "patch_sessions" / "work_orders"
        self.work_order_queue_root = self.root / "patch_sessions" / "work_order_queue"

    def normalize_editable_paths(self, paths: Iterable[str | Path]) -> tuple[list[str], list[dict[str, str]]]:
        safe: list[str] = []
        rejected: list[dict[str, str]] = []
        for raw in paths:
            value = str(raw).strip()
            if not value:
                continue
            try:
                rel = self.safe_relative_path(value)
            except Exception as exc:
                rejected.append({"path": value, "reason": str(exc)})
                continue
            if rel not in safe:
                safe.append(rel)
        return safe, rejected

    def safe_relative_path(self, raw: str | Path) -> str:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.root / path
        resolved = path.resolve()
        try:
            rel = resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path escapes Phoenix root: {raw}") from exc
        rel_parts = tuple(part for part in rel.parts if part)
        lower_parts = {part.lower() for part in rel_parts}
        if lower_parts & {item.lower() for item in self.blocked_top_level_paths}:
            blocked = sorted(lower_parts & {item.lower() for item in self.blocked_top_level_paths})[0]
            raise ValueError(f"Runtime or managed path is not editable: {blocked}")
        if rel.name.lower() in {item.lower() for item in self.blocked_file_names}:
            raise ValueError(f"Private or configuration file is not editable: {rel.as_posix()}")
        return rel.as_posix()

    def build_work_order(
        self,
        *,
        stage_plan: dict[str, Any] | None = None,
        stage_plan_state: dict[str, Any] | None = None,
        target_version: str,
        active_stage: str,
        requirement: str = "",
        editable_paths: Iterable[str | Path] | None = None,
        source: str = "autopilot",
    ) -> dict[str, Any]:
        plan = stage_plan or {}
        state = stage_plan_state or {}
        state_stage = state.get("active_stage") or {}
        plan_stages = [item for item in plan.get("stages") or [] if isinstance(item, dict)]
        matching_stage = next(
            (item for item in plan_stages if str(item.get("id") or "") == active_stage),
            state_stage if isinstance(state_stage, dict) else {},
        )
        safe_paths, rejected_paths = self.normalize_editable_paths(editable_paths or [])
        title = str(matching_stage.get("title") or active_stage or target_version).strip()
        objective = str(matching_stage.get("objective") or plan.get("objective") or "").strip()
        criteria = _clean_list(matching_stage.get("acceptance_criteria") or plan.get("acceptance_criteria") or [])
        safety_limits = _clean_list(plan.get("safety_limits") or [])
        open_blockers = state.get("open_blockers") or []
        default_requirement = (
            f"Advance Phoenix {target_version} for stage {active_stage}: {objective or title}. "
            "Generate a small, reviewable patch proposal only; do not apply changes automatically."
        )
        now = _utc_now()
        work_order_id = _slug(f"{active_stage}-{_dt.datetime.now().strftime('%Y%m%d-%H%M%S')}")
        return {
            "schema": PATCH_WORK_ORDER_SCHEMA_VERSION,
            "work_order_id": work_order_id,
            "created_at": now,
            "source": source,
            "target_version": target_version,
            "active_stage": active_stage,
            "stage_title": title,
            "plan_id": str(state.get("plan_id") or plan.get("plan_id") or ""),
            "plan_status": str(state.get("status") or plan.get("status") or ""),
            "objective": objective,
            "requirement": requirement.strip() or default_requirement,
            "next_action": str(state.get("next_action") or f"Continue {title}."),
            "open_blocker_count": len(open_blockers),
            "open_blockers": open_blockers,
            "acceptance_criteria": criteria,
            "safety_limits": safety_limits
            or [
                "Generate unified diff only.",
                "Apply only after explicit approval.",
                "Modify only files listed in editable_paths.",
                "Run local verification before release tagging.",
            ],
            "editable_paths": safe_paths,
            "rejected_paths": rejected_paths,
            "workflow": [
                "Plan: models propose the smallest repair/design slice.",
                "Patch Proposal: create a unified diff against editable_paths only.",
                "Review: another model reviews patch risk and acceptance fit.",
                "Approve: user or release gate marks the patch as approved.",
                "Apply Patch: Patch Lab writes only inside the allowed root.",
                "Verify: run compile/tests/dry-run.",
                "Rollback: restore backup if verification fails.",
            ],
            "status": "planned" if safe_paths else "blocked",
            "blockers": [] if safe_paths else ["No safe editable paths were available for this work order."],
        }

    def write_work_order(self, work_order: dict[str, Any]) -> dict[str, str]:
        work_order_id = _slug(str(work_order.get("work_order_id") or "patch-work-order"))
        order_dir = (self.work_orders_root / work_order_id).resolve()
        try:
            order_dir.relative_to(self.work_orders_root.resolve())
        except ValueError as exc:
            raise ValueError("Patch work order path escapes managed root.") from exc
        order_dir.mkdir(parents=True, exist_ok=True)
        json_path = order_dir / "work_order.json"
        md_path = order_dir / "work_order.md"
        json_path.write_text(json.dumps(work_order, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_work_order_markdown(work_order), encoding="utf-8")
        latest_json = self.work_orders_root / "latest.json"
        latest_md = self.work_orders_root / "latest.md"
        latest_json.write_text(json.dumps(work_order, ensure_ascii=False, indent=2), encoding="utf-8")
        latest_md.write_text(self.format_work_order_markdown(work_order), encoding="utf-8")
        return {
            "work_order_id": work_order_id,
            "json_path": str(json_path),
            "summary_path": str(md_path),
            "latest_json_path": str(latest_json),
            "latest_summary_path": str(latest_md),
        }

    def build_work_order_queue(
        self,
        work_orders: Iterable[dict[str, Any]],
        *,
        title: str = "Phoenix Work Order Queue",
        source: str = "autopilot",
    ) -> dict[str, Any]:
        now = _utc_now()
        queue_id = _slug(f"queue-{_dt.datetime.now().strftime('%Y%m%d-%H%M%S')}")
        items: list[dict[str, Any]] = []
        for idx, work_order in enumerate(work_orders, start=1):
            order = dict(work_order)
            work_order_id = str(order.get("work_order_id") or f"work-order-{idx}")
            blockers = _clean_list(order.get("blockers") or [])
            status = "blocked" if blockers else "queued"
            items.append(
                {
                    "task_id": _slug(f"{idx}-{work_order_id}"),
                    "position": idx,
                    "status": status,
                    "work_order_id": work_order_id,
                    "work_order_source": str(order.get("source") or ""),
                    "target_version": str(order.get("target_version") or ""),
                    "active_stage": str(order.get("active_stage") or ""),
                    "work_order": order,
                    "blockers": blockers,
                    "attempts": 0,
                    "retry_count": 0,
                    "last_attempt_at": "",
                    "skip_reason": "",
                    "recovery_action": "",
                    "evidence_chain": [
                        {
                            "kind": "work_order",
                            "summary": f"Queued Work Order {work_order_id}.",
                            "work_order_id": work_order_id,
                        }
                    ],
                    "result_summary": "",
                    "created_at": now,
                    "started_at": "",
                    "completed_at": "",
                    "updated_at": now,
                }
            )
        queue_blockers = [
            f"{item['work_order_id']}: " + "; ".join(item["blockers"]) for item in items if item.get("blockers")
        ]
        return {
            "schema": WORK_ORDER_QUEUE_SCHEMA_VERSION,
            "queue_id": queue_id,
            "created_at": now,
            "updated_at": now,
            "title": title.strip() or "Phoenix Work Order Queue",
            "source": source,
            "status": "blocked" if queue_blockers else ("queued" if items else "empty"),
            "items": items,
            "blockers": queue_blockers,
            "evidence_chain": [],
            "next_action": "Run queued Work Orders." if items and not queue_blockers else "Resolve queue blockers.",
        }

    def write_work_order_queue(self, queue: dict[str, Any]) -> dict[str, str]:
        queue_id = _slug(str(queue.get("queue_id") or "work-order-queue"))
        queue["queue_id"] = queue_id
        queue["updated_at"] = _utc_now()
        queue_dir = (self.work_order_queue_root / queue_id).resolve()
        try:
            queue_dir.relative_to(self.work_order_queue_root.resolve())
        except ValueError as exc:
            raise ValueError("Work Order queue path escapes managed root.") from exc
        queue_dir.mkdir(parents=True, exist_ok=True)
        json_path = queue_dir / "queue.json"
        md_path = queue_dir / "queue.md"
        json_path.write_text(json.dumps(queue, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_work_order_queue_markdown(queue), encoding="utf-8")
        latest_json = self.work_order_queue_root / "latest.json"
        latest_md = self.work_order_queue_root / "latest.md"
        latest_json.write_text(json.dumps(queue, ensure_ascii=False, indent=2), encoding="utf-8")
        latest_md.write_text(self.format_work_order_queue_markdown(queue), encoding="utf-8")
        return {
            "queue_id": queue_id,
            "json_path": str(json_path),
            "summary_path": str(md_path),
            "latest_json_path": str(latest_json),
            "latest_summary_path": str(latest_md),
        }

    def read_work_order_queue(self, path_or_id: str | Path) -> dict[str, Any]:
        raw = Path(path_or_id)
        if raw.suffix.lower() == ".json":
            path = raw.expanduser()
            if not path.is_absolute():
                path = self.root / path
        else:
            path = self.work_order_queue_root / _slug(str(path_or_id)) / "queue.json"
        resolved = path.resolve()
        try:
            resolved.relative_to(self.work_order_queue_root.resolve())
        except ValueError as exc:
            raise ValueError("Work Order queue path escapes managed root.") from exc
        if not resolved.exists():
            raise FileNotFoundError(f"Work Order queue not found: {path_or_id}")
        data = json.loads(resolved.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Work Order queue JSON must be an object.")
        if data.get("schema") != WORK_ORDER_QUEUE_SCHEMA_VERSION:
            raise ValueError(f"Unsupported Work Order queue schema: {data.get('schema')}")
        return data

    def read_latest_work_order_queue(self) -> dict[str, Any]:
        return self.read_work_order_queue(self.work_order_queue_root / "latest.json")

    def build_work_order_queue_dossier(
        self,
        queue: dict[str, Any],
        *,
        target_version: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        items = [dict(item) for item in queue.get("items") or []]
        counts: dict[str, int] = {}
        blockers: list[str] = list(queue.get("blockers") or [])
        evidence_chain: list[dict[str, Any]] = []
        memory_summaries: list[str] = []
        eval_summaries: list[str] = []
        failed_eval_tasks: list[str] = []
        recovery_actions: list[dict[str, Any]] = []
        skipped_tasks: list[dict[str, str]] = []
        for item in items:
            status = str(item.get("status") or "unknown")
            counts[status] = counts.get(status, 0) + 1
            work_order_id = str(item.get("work_order_id") or "")
            task_blockers = [str(blocker) for blocker in item.get("blockers") or [] if str(blocker).strip()]
            blockers.extend(f"{work_order_id}: {blocker}" for blocker in task_blockers)
            if item.get("memory_summary"):
                memory_summaries.append(str(item.get("memory_summary")))
            eval_summary = str(item.get("eval_regression_summary") or "").strip()
            if eval_summary:
                eval_summaries.append(eval_summary)
                if _eval_summary_has_failure(eval_summary):
                    failed_eval_tasks.append(work_order_id)
            if item.get("skip_reason"):
                skipped_tasks.append(
                    {
                        "task_id": str(item.get("task_id") or ""),
                        "work_order_id": work_order_id,
                        "reason": str(item.get("skip_reason") or ""),
                    }
                )
            if status not in {"completed", "skipped", "queued", "retry_ready"} or task_blockers:
                recovery_actions.append(
                    {
                        "task_id": str(item.get("task_id") or ""),
                        "work_order_id": work_order_id,
                        "status": status,
                        "action": "retry_or_skip",
                        "reason": "; ".join(task_blockers) or str(item.get("result_summary") or status),
                    }
                )
            for evidence in item.get("evidence_chain") or []:
                evidence_chain.append(
                    {
                        "task_id": str(item.get("task_id") or ""),
                        "work_order_id": work_order_id,
                        "kind": str(evidence.get("kind") or "evidence"),
                        "summary": str(evidence.get("summary") or ""),
                        "json_path": str(evidence.get("json_path") or ""),
                        "summary_path": str(evidence.get("summary_path") or ""),
                        "path": str(evidence.get("path") or ""),
                    }
                )
        total = len(items)
        completed = counts.get("completed", 0)
        skipped = counts.get("skipped", 0)
        runnable = counts.get("queued", 0) + counts.get("retry_ready", 0)
        blocked_count = len(recovery_actions)
        completion_percent = round((completed / total) * 100, 1) if total else 0.0
        settled_percent = round(((completed + skipped) / total) * 100, 1) if total else 0.0
        readiness = "empty"
        if total:
            if blocked_count:
                readiness = "blocked"
            elif runnable:
                readiness = "incomplete"
            elif failed_eval_tasks:
                readiness = "needs_eval_review"
            elif skipped:
                readiness = "needs_skip_review"
            elif completed == total:
                readiness = "ready"
            else:
                readiness = "needs_review"
        recommended_actions: list[str] = []
        if readiness == "empty":
            recommended_actions.append("Create a Work Order Queue before running autonomous patch work.")
        if recovery_actions:
            first = recovery_actions[0]
            recommended_actions.append(
                f"Retry or skip blocked task {first.get('work_order_id') or first.get('task_id')} before resuming the queue."
            )
        if runnable and not recovery_actions:
            recommended_actions.append("Resume the queue to continue queued or retry-ready Work Orders.")
        if skipped_tasks:
            recommended_actions.append("Review skipped tasks before release acceptance.")
        if failed_eval_tasks:
            recommended_actions.append(
                "Inspect failed Research Memory eval regression signals before release acceptance."
            )
        if readiness == "ready":
            recommended_actions.append(
                "Proceed to candidate commit and release preflight when other release evidence is ready."
            )
        if not recommended_actions:
            recommended_actions.append(str(queue.get("next_action") or "Inspect the queue evidence before continuing."))
        return {
            "schema": WORK_ORDER_QUEUE_DOSSIER_SCHEMA_VERSION,
            "queue_id": str(queue.get("queue_id") or ""),
            "created_at": _utc_now(),
            "target_version": target_version or str(queue.get("target_version") or ""),
            "title": title.strip() or f"Queue dossier for {queue.get('queue_id') or 'latest'}",
            "queue_status": str(queue.get("status") or ""),
            "readiness": readiness,
            "completion_percent": completion_percent,
            "settled_percent": settled_percent,
            "counts": {
                "total": total,
                "completed": completed,
                "skipped": skipped,
                "runnable": runnable,
                "blocked": blocked_count,
                "by_status": counts,
            },
            "blockers": _unique_preserving_order(blockers),
            "recovery_actions": recovery_actions,
            "skipped_tasks": skipped_tasks,
            "memory_summaries": _unique_preserving_order(memory_summaries),
            "eval_regression_summaries": _unique_preserving_order(eval_summaries),
            "failed_eval_tasks": _unique_preserving_order(failed_eval_tasks),
            "evidence_count": len(evidence_chain),
            "evidence_chain": evidence_chain,
            "recommended_actions": recommended_actions,
            "next_action": recommended_actions[0],
        }

    def write_work_order_queue_dossier(self, dossier: dict[str, Any]) -> dict[str, str]:
        queue_id = _slug(str(dossier.get("queue_id") or "latest"))
        dossier["queue_id"] = queue_id
        dossier_dir = (self.work_order_queue_root / queue_id).resolve()
        try:
            dossier_dir.relative_to(self.work_order_queue_root.resolve())
        except ValueError as exc:
            raise ValueError("Work Order queue dossier path escapes managed root.") from exc
        dossier_dir.mkdir(parents=True, exist_ok=True)
        json_path = dossier_dir / "dossier.json"
        md_path = dossier_dir / "dossier.md"
        json_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_work_order_queue_dossier_markdown(dossier), encoding="utf-8")
        latest_json = self.work_order_queue_root / "latest_dossier.json"
        latest_md = self.work_order_queue_root / "latest_dossier.md"
        latest_json.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")
        latest_md.write_text(self.format_work_order_queue_dossier_markdown(dossier), encoding="utf-8")
        return {
            "queue_id": queue_id,
            "json_path": str(json_path),
            "summary_path": str(md_path),
            "latest_json_path": str(latest_json),
            "latest_summary_path": str(latest_md),
        }

    def format_work_order_queue_dossier_markdown(self, dossier: dict[str, Any]) -> str:
        counts = dossier.get("counts") or {}
        lines = [
            f"# Phoenix Work Order Queue Dossier: {dossier.get('queue_id')}",
            "",
            f"- Schema: `{dossier.get('schema')}`",
            f"- Readiness: `{dossier.get('readiness')}`",
            f"- Queue status: `{dossier.get('queue_status')}`",
            f"- Target: `{dossier.get('target_version') or '(none)'}`",
            f"- Created: `{dossier.get('created_at')}`",
            f"- Completion: `{dossier.get('completion_percent')}%`",
            f"- Settled: `{dossier.get('settled_percent')}%`",
            f"- Evidence items: `{dossier.get('evidence_count', 0)}`",
            "",
            "## Counts",
            "",
            f"- Total: `{counts.get('total', 0)}`",
            f"- Completed: `{counts.get('completed', 0)}`",
            f"- Skipped: `{counts.get('skipped', 0)}`",
            f"- Runnable: `{counts.get('runnable', 0)}`",
            f"- Blocked: `{counts.get('blocked', 0)}`",
            "",
            "## Recommended Actions",
            "",
        ]
        for action in dossier.get("recommended_actions") or []:
            lines.append(f"- {action}")
        blockers = dossier.get("blockers") or []
        if blockers:
            lines.extend(["", "## Blockers", ""])
            lines.extend(f"- {item}" for item in blockers)
        recovery = dossier.get("recovery_actions") or []
        if recovery:
            lines.extend(["", "## Recovery Actions", ""])
            for item in recovery:
                lines.append(
                    f"- `{item.get('action')}` for `{item.get('work_order_id') or item.get('task_id')}`: {item.get('reason')}"
                )
        skipped = dossier.get("skipped_tasks") or []
        if skipped:
            lines.extend(["", "## Skipped Tasks", ""])
            for item in skipped:
                lines.append(f"- `{item.get('work_order_id')}`: {item.get('reason')}")
        memory = dossier.get("memory_summaries") or []
        if memory:
            lines.extend(["", "## Research Memory", ""])
            lines.extend(f"- {item}" for item in memory)
        evals = dossier.get("eval_regression_summaries") or []
        if evals:
            lines.extend(["", "## Eval Regression", ""])
            lines.extend(f"- {item}" for item in evals)
        evidence = dossier.get("evidence_chain") or []
        lines.extend(["", "## Evidence Chain", ""])
        if not evidence:
            lines.append("- (none)")
        for item in evidence:
            path = item.get("summary_path") or item.get("json_path") or item.get("path") or ""
            suffix = f" -> `{path}`" if path else ""
            lines.append(f"- `{item.get('kind')}` task `{item.get('work_order_id')}`: {item.get('summary')}{suffix}")
        return "\n".join(lines).rstrip() + "\n"

    def format_work_order_queue_markdown(self, queue: dict[str, Any]) -> str:
        items = queue.get("items") or []
        lines = [
            f"# Phoenix Work Order Queue: {queue.get('queue_id')}",
            "",
            f"- Schema: `{queue.get('schema')}`",
            f"- Status: `{queue.get('status')}`",
            f"- Title: `{queue.get('title')}`",
            f"- Source: `{queue.get('source')}`",
            f"- Created: `{queue.get('created_at')}`",
            f"- Updated: `{queue.get('updated_at')}`",
            f"- Items: `{len(items)}`",
            "",
            "## Next Action",
            "",
            str(queue.get("next_action") or "").strip() or "(empty)",
        ]
        blockers = queue.get("blockers") or []
        if blockers:
            lines.extend(["", "## Queue Blockers", ""])
            lines.extend(f"- {item}" for item in blockers)
        lines.extend(["", "## Tasks", ""])
        if not items:
            lines.append("- (none)")
        for item in items:
            lines.extend(
                [
                    f"### {item.get('position')}. {item.get('work_order_id')}",
                    "",
                    f"- Task: `{item.get('task_id')}`",
                    f"- Status: `{item.get('status')}`",
                    f"- Target: `{item.get('target_version')}`",
                    f"- Stage: `{item.get('active_stage')}`",
                    f"- Started: `{item.get('started_at') or '(not started)'}`",
                    f"- Attempts: `{item.get('attempts', 0)}`",
                    f"- Retries: `{item.get('retry_count', 0)}`",
                    f"- Completed: `{item.get('completed_at') or '(not completed)'}`",
                    f"- Result: {item.get('result_summary') or '(none)'}",
                ]
            )
            if item.get("skip_reason"):
                lines.append(f"- Skip reason: {item.get('skip_reason')}")
            if item.get("memory_summary"):
                lines.append(f"- Memory: {item.get('memory_summary')}")
            if item.get("eval_regression_summary"):
                lines.append(f"- Eval regression: {item.get('eval_regression_summary')}")
            task_blockers = item.get("blockers") or []
            if task_blockers:
                lines.extend(["", "Blockers:"])
                lines.extend(f"- {blocker}" for blocker in task_blockers)
            evidence = item.get("evidence_chain") or []
            if evidence:
                lines.extend(["", "Evidence chain:"])
                for evidence_item in evidence:
                    label = evidence_item.get("kind") or "evidence"
                    summary = evidence_item.get("summary") or ""
                    path = (
                        evidence_item.get("path")
                        or evidence_item.get("summary_path")
                        or evidence_item.get("json_path")
                        or ""
                    )
                    lines.append(f"- `{label}`: {summary}{(' -> `' + str(path) + '`') if path else ''}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def read_work_order(self, path_or_id: str | Path) -> dict[str, Any]:
        raw = Path(path_or_id)
        if raw.suffix.lower() == ".json":
            path = raw.expanduser()
            if not path.is_absolute():
                path = self.root / path
        else:
            path = self.work_orders_root / _slug(str(path_or_id)) / "work_order.json"
        resolved = path.resolve()
        try:
            resolved.relative_to(self.work_orders_root.resolve())
        except ValueError as exc:
            raise ValueError("Patch work order path escapes managed root.") from exc
        if not resolved.exists():
            raise FileNotFoundError(f"Patch work order not found: {path_or_id}")
        data = json.loads(resolved.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Patch work order JSON must be an object.")
        if data.get("schema") != PATCH_WORK_ORDER_SCHEMA_VERSION:
            raise ValueError(f"Unsupported patch work order schema: {data.get('schema')}")
        return data

    def read_latest_work_order(self) -> dict[str, Any]:
        return self.read_work_order(self.work_orders_root / "latest.json")

    def patch_lab_inputs(self, work_order: dict[str, Any]) -> dict[str, Any]:
        safe_paths, rejected_paths = self.normalize_editable_paths(work_order.get("editable_paths") or [])
        if not safe_paths:
            raise ValueError("Patch work order has no safe editable paths.")
        requirement_sections = [
            f"Patch Work Order: {work_order.get('work_order_id')}",
            f"Target: {work_order.get('target_version')} / Stage: {work_order.get('active_stage')}",
            "",
            "Requirement:",
            str(work_order.get("requirement") or "").strip(),
            "",
            "Next action:",
            str(work_order.get("next_action") or "").strip(),
        ]
        criteria = _clean_list(work_order.get("acceptance_criteria") or [])
        if criteria:
            requirement_sections.extend(["", "Acceptance criteria:"])
            requirement_sections.extend(f"- {item}" for item in criteria)
        safety_limits = _clean_list(work_order.get("safety_limits") or [])
        if safety_limits:
            requirement_sections.extend(["", "Safety limits:"])
            requirement_sections.extend(f"- {item}" for item in safety_limits)
        open_blockers = work_order.get("open_blockers") or []
        if open_blockers:
            requirement_sections.extend(["", "Open blockers to consider:"])
            requirement_sections.extend(f"- {item}" for item in open_blockers)
        repair_context = work_order.get("repair_context") or {}
        if repair_context:
            requirement_sections.extend(["", "Repair context:"])
            requirement_sections.append(json.dumps(repair_context, ensure_ascii=False, indent=2))
        if rejected_paths:
            requirement_sections.extend(["", "Rejected editable paths:"])
            requirement_sections.extend(f"- {item.get('path')}: {item.get('reason')}" for item in rejected_paths)
        return {
            "allowed_root": str(self.root),
            "target_files": [str((self.root / path).resolve()) for path in safe_paths],
            "editable_paths": safe_paths,
            "requirement": "\n".join(requirement_sections).strip(),
            "work_order_id": str(work_order.get("work_order_id") or ""),
            "target_version": str(work_order.get("target_version") or ""),
            "active_stage": str(work_order.get("active_stage") or ""),
            "rejected_paths": rejected_paths,
        }

    def build_repair_work_order_from_failure(
        self,
        *,
        original_work_order: dict[str, Any] | None,
        failure_sample: dict[str, Any],
        editable_paths: Iterable[str | Path] | None = None,
        source: str = "verification_failure_repair",
    ) -> dict[str, Any]:
        original = original_work_order or {}
        verify_result = failure_sample.get("verify_result") or {}
        touched = list(editable_paths or failure_sample.get("touched_files") or original.get("editable_paths") or [])
        command = str(verify_result.get("command") or "").strip()
        stderr = str(verify_result.get("stderr") or "").strip()
        stdout = str(verify_result.get("stdout") or "").strip()
        safe_paths, rejected_paths = self.normalize_editable_paths(touched)
        target_version = str(original.get("target_version") or "repair")
        active_stage = str(original.get("active_stage") or target_version)
        parent_id = str(original.get("work_order_id") or "")
        failure_id = _slug(f"verify-failure-{_dt.datetime.now().strftime('%Y%m%d-%H%M%S')}")
        requirement_lines = [
            "Repair the verification failure from the previous Patch Lab attempt.",
            "",
            f"Parent work order: {parent_id or '(none)'}",
            f"Verification command: {command or '(default)'}",
            "",
            "Original requirement:",
            str(original.get("requirement") or failure_sample.get("requirement") or "").strip() or "(empty)",
            "",
            "Verification stderr:",
            stderr or "(empty)",
        ]
        if stdout:
            requirement_lines.extend(["", "Verification stdout:", stdout])
        work_order = {
            "schema": PATCH_WORK_ORDER_SCHEMA_VERSION,
            "work_order_id": _slug(
                f"repair-{parent_id or active_stage}-{_dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
            ),
            "created_at": _utc_now(),
            "source": source,
            "target_version": target_version,
            "active_stage": active_stage,
            "stage_title": f"Repair verification failure for {active_stage}",
            "plan_id": str(original.get("plan_id") or ""),
            "plan_status": str(original.get("plan_status") or ""),
            "objective": str(original.get("objective") or ""),
            "requirement": "\n".join(requirement_lines).strip(),
            "next_action": "Generate a minimal repair diff that makes verification pass; do not apply automatically.",
            "open_blocker_count": 1,
            "open_blockers": ["Previous patch verification failed."],
            "acceptance_criteria": [
                "The same verification command passes.",
                "The repair diff stays within editable_paths.",
                "The repair preserves the original work order behavior.",
            ],
            "safety_limits": [
                "Generate unified diff only.",
                "Apply only after explicit approval.",
                "Modify only files listed in editable_paths.",
                "Do not broaden scope to private, config, runtime, or secret-bearing files.",
            ],
            "editable_paths": safe_paths,
            "rejected_paths": rejected_paths,
            "workflow": [
                "Patch Proposal: generate a minimal repair diff.",
                "Review: inspect why the previous verification failed.",
                "Approve: user confirms the repair patch.",
                "Apply Patch: write only inside editable_paths.",
                "Verify: rerun the same verification command.",
                "Rollback: restore backup if the repair is not acceptable.",
            ],
            "status": "planned" if safe_paths else "blocked",
            "blockers": [] if safe_paths else ["No safe editable paths were available for the repair work order."],
            "parent_work_order_id": parent_id,
            "failure_sample_id": failure_id,
            "repair_context": {
                "failure_sample_schema": failure_sample.get("schema"),
                "verification_command": command,
                "verification_ok": bool(verify_result.get("ok")),
                "failure_stderr": stderr,
                "failure_stdout": stdout,
                "failure_artifacts": failure_sample.get("failure_files") or {},
            },
        }
        return work_order

    def format_work_order_markdown(self, work_order: dict[str, Any]) -> str:
        lines = [
            f"# Phoenix Patch Work Order: {work_order.get('work_order_id')}",
            "",
            f"- Schema: `{work_order.get('schema')}`",
            f"- Status: `{work_order.get('status')}`",
            f"- Target: `{work_order.get('target_version')}`",
            f"- Stage: `{work_order.get('active_stage')}`",
            f"- Plan: `{work_order.get('plan_id')}`",
            f"- Created: `{work_order.get('created_at')}`",
            "",
            "## Requirement",
            "",
            str(work_order.get("requirement") or "").strip() or "(empty)",
            "",
            "## Next Action",
            "",
            str(work_order.get("next_action") or "").strip() or "(empty)",
            "",
            "## Editable Paths",
            "",
        ]
        editable_paths = work_order.get("editable_paths") or []
        lines.extend(f"- `{item}`" for item in editable_paths)
        if not editable_paths:
            lines.append("- (none)")
        rejected = work_order.get("rejected_paths") or []
        if rejected:
            lines.extend(["", "## Rejected Paths", ""])
            for item in rejected:
                lines.append(f"- `{item.get('path')}`: {item.get('reason')}")
        criteria = work_order.get("acceptance_criteria") or []
        if criteria:
            lines.extend(["", "## Acceptance Criteria", ""])
            lines.extend(f"- {item}" for item in criteria)
        safety = work_order.get("safety_limits") or []
        if safety:
            lines.extend(["", "## Safety Limits", ""])
            lines.extend(f"- {item}" for item in safety)
        blockers = work_order.get("blockers") or []
        if blockers:
            lines.extend(["", "## Blockers", ""])
            lines.extend(f"- {item}" for item in blockers)
        repair_context = work_order.get("repair_context") or {}
        if repair_context:
            lines.extend(["", "## Repair Context", "", "```json"])
            lines.append(json.dumps(repair_context, ensure_ascii=False, indent=2))
            lines.append("```")
        lines.extend(["", "## Workflow", ""])
        lines.extend(f"- {item}" for item in work_order.get("workflow") or [])
        return "\n".join(lines).rstrip() + "\n"
