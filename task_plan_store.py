from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from collaboration.legacy_guard import guard_legacy_file_write, legacy_write_guard
from task_plan_generator import resolve_task_plan_decision, task_plan_decision_prompts
from task_plan_schema import load_task_plan, validate_task_plan

HASH_EXCLUDED_FIELDS = {"plan_hash", "confirmed_at", "confirmed_by"}
MAX_TASK_PLAN_LIST_LIMIT = 100


class TaskPlanReadError(RuntimeError):
    """A stored task plan cannot be read as a matching JSON object."""


@dataclass
class TaskPlanWriteResult:
    ok: bool
    task_plan_path: str = ""
    latest_path: str = ""
    version_path: str = ""
    plan_hash: str = ""
    message: str = ""
    task_plan: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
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
        try:
            task_dir = self._task_dir(task_id)
            task_path = self._managed_path(task_dir / "task_plan.json")
            version_path = self._managed_path(
                task_dir / "versions" / f"{_timestamp_for_path()}_{_status_for_path(plan)}.json"
            )
            latest_path = self._managed_path(self.latest_path)
        except ValueError:
            return TaskPlanWriteResult(False, message="Task plan path is invalid.", task_plan=plan)
        plan_hash = hash_task_plan(plan)
        plan["plan_hash"] = plan_hash
        with legacy_write_guard(task_path):
            task_dir.mkdir(parents=True, exist_ok=True)
            version_path.parent.mkdir(parents=True, exist_ok=True)
            _write_json(task_path, plan)
            _write_json(version_path, plan)
            self.root.mkdir(parents=True, exist_ok=True)
            _write_json(latest_path, plan)
        return TaskPlanWriteResult(
            True,
            task_plan_path=str(task_path),
            latest_path=str(self.latest_path),
            version_path=str(version_path),
            plan_hash=plan_hash,
            message="Task plan saved.",
            task_plan=plan,
        )

    @guard_legacy_file_write
    def confirm_plan(
        self,
        task_plan_path: str | Path,
        *,
        confirmed_by: str = "user",
        now: _dt.datetime | None = None,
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

    @guard_legacy_file_write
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

    def load_latest(self) -> dict[str, Any]:
        return load_task_plan(self.latest_path)

    def load(self, task_id: str) -> dict[str, Any]:
        """Read a task's current snapshot without accepting arbitrary paths."""
        task_path = self._managed_path(self._task_dir(task_id) / "task_plan.json")
        try:
            plan = load_task_plan(task_path)
        except FileNotFoundError:
            raise
        except (OSError, ValueError, UnicodeError) as exc:
            raise TaskPlanReadError("Stored task plan is unreadable.") from exc
        stored_id = plan.get("task_id")
        if not isinstance(stored_id, str) or not stored_id.strip() or _safe_task_id(stored_id) != task_id:
            raise TaskPlanReadError("Stored task plan does not match the requested ID.")
        return plan

    def list_latest(self, limit: int = 20) -> list[dict[str, Any]]:
        """List current task snapshots, newest first; do not hide corrupt records."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_TASK_PLAN_LIST_LIMIT:
            raise ValueError(f"Limit must be between 1 and {MAX_TASK_PLAN_LIST_LIMIT}.")
        try:
            root = self._managed_path(self.root)
            if not root.exists():
                return []
            if not root.is_dir():
                raise TaskPlanReadError("Task plan store is not a directory.")
            snapshots: list[tuple[int, str]] = []
            for path in root.glob("*/task_plan.json"):
                task_id = path.parent.name
                task_path = self._managed_path(self._task_dir(task_id) / "task_plan.json")
                try:
                    modified_at = task_path.stat().st_mtime_ns
                except FileNotFoundError:
                    continue  # A snapshot removed during enumeration is no longer current.
                snapshots.append((modified_at, task_id))
            snapshots.sort(reverse=True)
            return [self.load(task_id) for _, task_id in snapshots[:limit]]
        except (OSError, ValueError, UnicodeError) as exc:
            raise TaskPlanReadError("Stored task plan catalog is unreadable.") from exc

    def _task_dir(self, task_id: str) -> Path:
        if (
            not isinstance(task_id, str)
            or task_id in {".", ".."}
            or re.fullmatch(r"[A-Za-z0-9_.-]+", task_id) is None
            or task_id.endswith(".")
            or PureWindowsPath(task_id).is_reserved()
        ):
            raise ValueError("Invalid task plan ID.")
        task_dir = self._managed_path(self.root / task_id)
        if task_dir.parent != self.root.resolve():
            raise ValueError("Task plan directory is outside the task plan store.")
        return task_dir

    def _managed_path(self, path: Path) -> Path:
        root = self.root.resolve()
        resolved = path.resolve()
        if root.parent != self.project_root or not resolved.is_relative_to(root):
            raise ValueError("Task plan path is outside the task plan store.")
        return resolved


def hash_task_plan(task_plan: Mapping[str, Any]) -> str:
    payload = _strip_hash_fields(copy.deepcopy(dict(task_plan)))
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _strip_hash_fields(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _strip_hash_fields(item) for key, item in value.items() if key not in HASH_EXCLUDED_FIELDS}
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
