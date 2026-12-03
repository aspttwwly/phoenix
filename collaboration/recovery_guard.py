"""A restored workspace stays read-only until an explicit verified activation.

Path aliases relocate only managed evidence/workspaces. Authority records and
their approval/delivery hashes retain their original bytes.
"""
from __future__ import annotations

import json
import os
import re
import stat
import uuid
from pathlib import Path

from .domain import CollaborationError

STATE_NAME = "recovery_state.json"


def _safe_path(path: Path, root: Path) -> Path:
    path = path.absolute()
    try:
        path.relative_to(root)
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise CollaborationError("recovery_path_unsafe", "恢复路径越出受管目录。", 409) from exc
    current = path
    while True:
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise CollaborationError("recovery_path_unsafe", "恢复路径不能包含链接或目录联接。", 409)
        if current == root:
            break
        current = current.parent
    return path


def recovery_status(data_root: str | Path) -> dict:
    root = Path(data_root).resolve()
    path = _safe_path(root / "collaboration_data" / STATE_NAME, root)
    if not path.exists():
        return {"state": "original", "writable": True, "workers_allowed": True}
    try:
        if path.stat().st_size > 262144 or path.stat().st_nlink != 1:
            raise ValueError("Invalid recovery record")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("schema") != "phoenix_recovery_quarantine_v1":
            raise ValueError("Unknown recovery schema")
        if Path(value.get("restored_root", "")).resolve() != root:
            raise ValueError("Recovery directory does not match")
        if not re.fullmatch(r"[a-f0-9]{64}", str(value.get("manifest_sha256", ""))):
            raise ValueError("Recovery anchor is missing")
        if value.get("state") not in {"quarantined", "active"}:
            raise ValueError("Unknown recovery state")
        if value["state"] == "active" and not isinstance(value.get("activation"), dict):
            raise ValueError("Activation proof is missing")
    except (OSError, ValueError, TypeError) as exc:
        raise CollaborationError("recovery_state_invalid", "恢复登记损坏，写入和执行保持关闭。", 409) from exc
    writable = value["state"] == "active"
    return {**value, "writable": writable, "workers_allowed": writable}


def assert_workspace_writable(data_root: str | Path) -> None:
    if not recovery_status(data_root)["writable"]:
        raise CollaborationError(
            "recovery_quarantined", "恢复副本处于只读核查状态。请在运行与恢复页面核验后明确启用。", 409
        )


def assert_history_writable(data_root, request, connection) -> None:
    """An imported archive cannot resume old jobs or mutate source history."""
    root = Path(data_root).resolve()
    path = _safe_path(root / "collaboration_data" / "history_paths.json", root)
    if not path.exists():
        return
    try:
        if path.stat().st_size > 262144 or path.stat().st_nlink != 1:
            raise ValueError("Invalid history registry")
        history = json.loads(path.read_text(encoding="utf-8"))
        identifiers = history.get("read_only_task_ids", [])
        if history.get("schema") != "phoenix_history_paths_v1" or not isinstance(identifiers, list) or any(not isinstance(item, str) for item in identifiers):
            raise ValueError("Invalid imported task registry")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise CollaborationError("history_registry_invalid", "历史导入登记无效，写入保持关闭。", 409) from exc
    task_id = request.get("task_id")
    job_id = request.get("job_id")
    if job_id and not task_id:
        for table in ("conversation_jobs", "engineering_jobs"):
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                row = connection.execute(f"SELECT task_id FROM {table} WHERE job_id=?", (job_id,)).fetchone()
                if row:
                    task_id = row[0]
                    break
    if task_id in identifiers:
        raise CollaborationError("history_read_only", "该任务是已归档的导入历史，仅供查看；继续工作请新建任务。", 409)


def map_recovery_path(data_root: str | Path, recorded_path: str | Path) -> Path:
    root = Path(data_root).resolve()
    path = Path(recorded_path)
    if not path.is_absolute():
        return _safe_path(root / path, root)
    try:
        path.absolute().relative_to(root)
        return _safe_path(path, root)
    except ValueError:
        pass
    state = recovery_status(root)
    mappings = state.get("path_mappings") or [state.get("path_mapping", {})]
    # Imported completed histories keep their original approved absolute paths.
    # Only their managed relative suffix is relocated; the source is never read.
    history_path = _safe_path(root / "collaboration_data" / "history_paths.json", root)
    if history_path.exists():
        try:
            if history_path.stat().st_size > 262144 or history_path.stat().st_nlink != 1:
                raise ValueError("Invalid history path registry")
            history = json.loads(history_path.read_text(encoding="utf-8"))
            if history.get("schema") != "phoenix_history_paths_v1" or not isinstance(history.get("path_mappings"), list):
                raise ValueError("Invalid history path schema")
            mappings = [*mappings, *history["path_mappings"]]
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise CollaborationError("recovery_state_invalid", "历史导入路径登记无效，不能访问旧路径。", 409) from exc
    if not isinstance(mappings, list):
        raise CollaborationError("recovery_state_invalid", "恢复路径映射无效。", 409)
    if any(not isinstance(mapping, dict) for mapping in mappings):
        raise CollaborationError("recovery_state_invalid", "恢复路径映射无效。", 409)
    for mapping in sorted(mappings, key=lambda item: len(str(item.get("source_root", ""))), reverse=True):
        if not isinstance(mapping, dict) or not mapping.get("source_root"):
            continue
        try:
            relative = path.absolute().relative_to(Path(mapping["source_root"]).absolute())
        except ValueError:
            continue
        if not relative.parts or relative.parts[0] != "collaboration_data" or ".." in relative.parts:
            raise CollaborationError("recovery_path_unsafe", "恢复映射仅适用于受管工作区和证据。", 409)
        return _safe_path(root / relative, root)
    raise CollaborationError("recovery_path_unmapped", "旧路径未在恢复副本中登记，不能访问原目录。", 409)


def activate_restored_workspace(data_root: str | Path, *, allowed_root: str | Path,
                                expected_manifest_sha256: str, actor: str, reason: str) -> dict:
    from .recovery_backup import verify_restored
    from .store import _now
    from .worker_runtime import WorkerLock

    root = Path(data_root).resolve()
    _safe_path(root, Path(allowed_root).resolve())
    if not actor or not isinstance(reason, str) or not reason.strip():
        raise CollaborationError("activation_reason_required", "启用恢复副本需要明确的核查说明。", 422)
    state = recovery_status(root)
    if state["state"] == "original":
        raise CollaborationError("not_restored", "当前目录不是恢复副本。", 409)
    if state["manifest_sha256"] != expected_manifest_sha256:
        raise CollaborationError("recovery_anchor_mismatch", "备份指纹不一致，不能启用。", 409)
    if state["state"] == "active":
        return state
    locks = []
    try:
        for namespace in ("conversation", "engineering"):
            lock = WorkerLock(root, namespace=namespace)
            if not lock.acquire():
                raise CollaborationError("recovery_worker_active", "恢复目录已有后台进程占用，请先人工停止后核查。", 409)
            locks.append(lock)
        verification = verify_restored(root, allowed_root=allowed_root,
                                       expected_manifest_sha256=expected_manifest_sha256)
        if verification.get("active_jobs") or verification.get("queued_jobs"):
            raise CollaborationError("recovery_jobs_pending", "恢复副本仍有在途或排队作业，不能直接启用。", 409)
        state = {key: value for key, value in state.items() if key not in {"writable", "workers_allowed"}}
        state.update(state="active", workers_enabled=False, activation={
            "actor": actor, "reason": reason.strip()[:2000], "activated_at": _now(),
            "manifest_sha256": expected_manifest_sha256,
            "unknown_jobs_preserved": verification.get("unknown_jobs", []),
            "automatic_replay": False,
        })
        path = _safe_path(root / "collaboration_data" / STATE_NAME, root)
        temporary = path.with_name(f".recovery-{uuid.uuid4().hex}.json")
        temporary.write_text(json.dumps(state, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        return recovery_status(root)
    finally:
        for lock in reversed(locks):
            lock.close()
