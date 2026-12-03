"""Prevent legacy JSON writers from changing tasks adopted by collaboration."""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

_held = threading.local()
MARKER_NAME = ".phoenix-collaboration.json"
LOCK_NAME = ".phoenix-legacy-write.lock"


class LegacyPlanReadOnlyError(RuntimeError):
    """The old entry point cannot mutate this task."""


def managed_source(path: str | Path, task_id: str | None = None) -> tuple[Path, Path] | None:
    candidate = Path(path).resolve()
    for parent in candidate.parents:
        if parent.name != "task_plans":
            continue
        relative = candidate.relative_to(parent)
        if len(relative.parts) >= 2:
            source = parent / relative.parts[0] / "task_plan.json"
        elif candidate.name == "latest.json" and task_id:
            if task_id in {".", ".."} or any(c in task_id for c in "/\\:"):
                raise LegacyPlanReadOnlyError("Invalid legacy task identity.")
            source = parent / task_id / "task_plan.json"
        else:
            return None
        source = source.resolve()
        source.relative_to(parent)
        return parent.parent, source
    return None


def _assert_writable(project_root: Path, source: Path) -> None:
    if (source.parent / MARKER_NAME).exists():
        raise LegacyPlanReadOnlyError("此任务已冻结或迁入协作服务，旧文件入口不可写入。")
    database = project_root / "collaboration_data" / "phoenix.sqlite3"
    if not database.exists():
        return
    try:
        with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=3)) as connection:
            table = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='legacy_imports'"
            ).fetchone()
            if table and connection.execute(
                "SELECT 1 FROM legacy_imports WHERE source_path=? AND status='authoritative'", (str(source),)
            ).fetchone():
                raise LegacyPlanReadOnlyError("此任务由协作数据库管理，旧文件入口不可写入。")
    except sqlite3.Error as exc:
        raise LegacyPlanReadOnlyError("无法核查任务迁移状态，请先核查协作数据库。") from exc


def assert_legacy_execution_allowed(path: str | Path, *, task_id: str | None = None) -> None:
    managed = managed_source(path, task_id)
    if managed is not None:
        _assert_writable(*managed)


@contextlib.contextmanager
def legacy_write_guard(path: str | Path, *, task_id: str | None = None, migration: bool = False):
    managed = managed_source(path, task_id)
    if managed is None:
        yield
        return
    project_root, source = managed
    key = str(source)
    held = getattr(_held, "paths", None)
    if held is None:
        held = _held.paths = {}
    if key in held:
        if not migration:
            _assert_writable(project_root, source)
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    source.parent.mkdir(parents=True, exist_ok=True)
    lock_path = source.parent / LOCK_NAME
    lock_path.resolve().relative_to(project_root)
    try:
        descriptor = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise LegacyPlanReadOnlyError("旧任务正在写入或待迁移核查，不能并发接管。") from exc
    os.close(descriptor)
    held[key] = 1
    try:
        if not migration:
            _assert_writable(project_root, source)
        yield
    finally:
        held.pop(key, None)
        lock_path.unlink(missing_ok=True)


def guard_legacy_file_write(function):
    signature = inspect.signature(function)

    @functools.wraps(function)
    def guarded(*args: Any, **kwargs: Any):
        bound = signature.bind(*args, **kwargs)
        if bound.arguments.get("write", True) is False:
            return function(*args, **kwargs)
        path = bound.arguments.get("task_plan_path")
        if path is None:
            return function(*args, **kwargs)
        task_id = _task_id_for_pointer(path)
        with legacy_write_guard(path, task_id=task_id):
            return function(*args, **kwargs)

    return guarded


def guard_bound_legacy_action(function):
    """Hold the migration lock across a GUI action that can change code or run commands."""
    @functools.wraps(function)
    def guarded(self, *args: Any, **kwargs: Any):
        source = getattr(self, "patch_task_plan_path", "")
        if not source:
            return function(self, *args, **kwargs)
        try:
            with legacy_write_guard(source, task_id=_task_id_for_pointer(source)):
                return function(self, *args, **kwargs)
        except LegacyPlanReadOnlyError as exc:
            message = str(exc)
            self._patch_set_status(message)
            self._update_patch_run_progress({"stage": "gate", "status": "blocked", "message": message})
            if function.__name__ == "_patch_verify":
                return {"ok": False, "status": "blocked", "message": message, "executed": False}
            return None

    return guarded


def _task_id_for_pointer(path: str | Path) -> str | None:
    candidate = Path(path)
    if candidate.name != "latest.json":
        return None
    try:
        task_id = json.loads(candidate.read_text(encoding="utf-8")).get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("Missing task identity.")
        return task_id
    except (OSError, ValueError, AttributeError) as exc:
        raise LegacyPlanReadOnlyError("无法核查旧任务指针，请先检查任务记录。") from exc
