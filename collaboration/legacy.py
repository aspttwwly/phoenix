"""Explicitly freeze and import a legacy task into the SQLite authority."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from .domain import CollaborationError
from .legacy_guard import MARKER_NAME, LegacyPlanReadOnlyError, legacy_write_guard


def _marker(path: Path, value: dict[str, Any]) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".migration-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def import_legacy_plan(
    store,
    project_id: str,
    legacy_task_id: str,
    *,
    actor: str,
    idempotency_key: str,
) -> dict[str, Any]:
    from task_plan_store import TaskPlanReadError, TaskPlanStore

    legacy_store = TaskPlanStore(store.project_root)
    try:
        source = legacy_store._task_dir(legacy_task_id) / "task_plan.json"
    except ValueError as exc:
        raise CollaborationError("invalid_legacy_id", "Invalid legacy task ID.") from exc
    store.get_project(project_id)
    if not source.is_file():
        raise CollaborationError("not_found", "Legacy task plan was not found.", 404)
    try:
        with legacy_write_guard(source, migration=True):
            raw = source.read_bytes()
            source_hash = hashlib.sha256(raw).hexdigest()
            try:
                payload = legacy_store.load(legacy_task_id)
            except TaskPlanReadError as exc:
                raise CollaborationError("invalid_legacy_record", "Legacy task plan is unreadable.") from exc
            marker_path = source.parent / MARKER_NAME
            if marker_path.exists():
                try:
                    state = json.loads(marker_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise CollaborationError("migration_conflict", "Migration marker needs inspection.", 409) from exc
                if state.get("source_sha256") != source_hash or state.get("project_id") != project_id:
                    raise CollaborationError("migration_conflict", "Legacy source changed or belongs to another migration.", 409)
            else:
                state = {
                    "schema": "phoenix_legacy_authority_v1",
                    "status": "frozen",
                    "source_path": str(source.resolve()),
                    "source_sha256": source_hash,
                    "project_id": project_id,
                    "import_id": "import_" + uuid.uuid4().hex,
                    "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                }
                _marker(marker_path, state)
            result = store.import_legacy_task(
                project_id, str(source.resolve()), source_hash, payload,
                actor=actor, idempotency_key=idempotency_key, import_id=state["import_id"],
            )
            # A database commit is authoritative even if marker finalization fails.
            # The old writers also check legacy_imports, and a retry is idempotent.
            if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
                raise CollaborationError("migration_conflict", "Legacy source changed during migration; inspect both records.", 409)
            task = result["data"]["task"]
            state.update(status="authoritative", task_id=task["task_id"])
            _marker(marker_path, state)
            return result
    except LegacyPlanReadOnlyError as exc:
        raise CollaborationError("migration_busy", str(exc), 409) from exc
