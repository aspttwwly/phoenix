"""Authenticated, manual collaboration workflow; no model or command execution."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response

from collaboration.store import CollaborationError, CollaborationStore
from web.api.collaboration_auth import (
    CollaborationPrincipal,
    collaboration_session,
    get_collaboration_owner,
    require_collaboration_write,
)
from web.api.collaboration_models import (
    ApprovalRequest,
    GoalRevisionRequest,
    InboxCreateRequest,
    InboxPromoteRequest,
    MessageRequest,
    PlanRevisionRequest,
    ProjectCreateRequest,
    ReportImportRequest,
    TaskActionRequest,
    TaskCreateRequest,
)
from web.api.deps import get_project_root

router = APIRouter(tags=["collaboration"])


def get_collaboration_store() -> CollaborationStore:
    from collaboration.engineering_store import EngineeringStore

    return collaboration_call(EngineeringStore, get_project_root())


@dataclass(frozen=True)
class CollaborationWriteContext:
    actor: str
    idempotency_key: str

    def arguments(self) -> dict[str, str]:
        return {"actor": self.actor, "idempotency_key": self.idempotency_key}


async def collaboration_write_context(
    request: Request,
    principal: CollaborationPrincipal = Depends(require_collaboration_write),
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
) -> CollaborationWriteContext:
    from collaboration.recovery_guard import assert_workspace_writable

    if request.url.path != "/api/collaboration/operations/recovery/activate":
        collaboration_call(assert_workspace_writable, getattr(request.app.state, "conversation_data_root", get_project_root()))
    if any(ord(character) < 33 or ord(character) > 126 for character in idempotency_key):
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_idempotency_key", "message": "Use a non-empty printable idempotency key."},
        )
    return CollaborationWriteContext(actor=principal.actor, idempotency_key=idempotency_key)


def collaboration_call(operation: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return operation(*args, **kwargs)
    except CollaborationError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": exc.message}
        if isinstance(exc.details, Mapping):
            detail.update({key: value for key, value in exc.details.items() if key not in detail})
        raise HTTPException(status_code=exc.status_code, detail=detail) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(
            status_code=503,
            detail={"code": "storage_unavailable", "message": "Collaboration storage is unavailable."},
        ) from None


@router.get("/session")
async def get_session(
    request: Request,
    response: Response,
    principal: CollaborationPrincipal = Depends(get_collaboration_owner),
) -> dict[str, Any]:
    from collaboration.recovery_guard import recovery_status

    root = getattr(request.app.state, "conversation_data_root", get_project_root())
    return {**collaboration_session(request, response, principal), "recovery": recovery_status(root)}


@router.get("/board")
async def get_board(
    project_id: str | None = None,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    projects = collaboration_call(store.list_projects)
    selected_id = project_id or (projects[0]["project_id"] if projects else None)
    project = collaboration_call(store.get_project, selected_id) if selected_id else None
    return {
        "projects": projects,
        "current_project": project,
        "approved_goal": project.get("approved_goal") if project else None,
        "goal_revisions": project.get("goal_revisions", []) if project else [],
        "tasks": collaboration_call(store.list_tasks, project_id=selected_id) if selected_id else [],
        "inbox": collaboration_call(store.list_inbox),
        "execution_available": False,
    }


@router.get("/projects")
async def list_projects(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> list[dict[str, Any]]:
    return collaboration_call(store.list_projects)


@router.post("/projects")
async def create_project(
    request: ProjectCreateRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(store.create_project, request.model_dump(), **context.arguments())


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(store.get_project, project_id)


@router.post("/projects/{project_id}/goals")
async def create_goal_revision(
    project_id: str,
    request: GoalRevisionRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.create_goal_revision,
        project_id,
        {"content": request.content.model_dump()},
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.get("/tasks")
async def list_tasks(
    project_id: str | None = None,
    status: Literal["planning", "ready", "implementing", "review_pending", "acceptance_pending", "completed"]
    | None = None,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> list[dict[str, Any]]:
    return collaboration_call(store.list_tasks, project_id=project_id, status=status)


@router.post("/tasks")
async def create_task(
    request: TaskCreateRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.create_task,
        request.project_id,
        request.model_dump(exclude={"project_id"}),
        **context.arguments(),
    )


@router.get("/tasks/{task_id}")
async def get_task(
    task_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(store.get_task, task_id)


@router.post("/tasks/{task_id}/plans")
async def create_plan_revision(
    task_id: str,
    request: PlanRevisionRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.create_plan_revision,
        task_id,
        {"content": request.content.model_dump()},
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.post("/approvals")
async def decide_revision(
    request: ApprovalRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.decide_revision,
        request.subject_type,
        request.revision_id,
        request.decision,
        reason=request.reason,
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.post("/tasks/{task_id}/messages")
async def add_message(
    task_id: str,
    request: MessageRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.add_message,
        task_id,
        request.model_dump(exclude={"expected_version"}),
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.post("/tasks/{task_id}/reports/import")
async def import_report(
    task_id: str,
    request: ReportImportRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.import_report,
        task_id,
        request.model_dump(exclude={"expected_version"}, exclude_none=True),
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.post("/tasks/{task_id}/actions")
async def apply_task_action(
    task_id: str,
    request: TaskActionRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.apply_task_action,
        task_id,
        request.action,
        request.model_dump(exclude={"action", "expected_version"}, exclude_none=True),
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.get("/tasks/{task_id}/events")
async def list_task_events(
    task_id: str,
    after_seq: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    collaboration_call(store.get_task, task_id)
    return collaboration_call(store.list_events, task_id=task_id, after_seq=after_seq, limit=limit)


@router.get("/tasks/{task_id}/handoff")
async def get_task_handoff(
    task_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    from collaboration.handoff import build_handoff

    return collaboration_call(build_handoff, store, task_id)


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(store.get_job, job_id)


@router.get("/inbox")
async def list_inbox(
    project_id: str | None = None,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> list[dict[str, Any]]:
    return collaboration_call(store.list_inbox, project_id=project_id)


@router.post("/inbox")
async def create_inbox_item(
    request: InboxCreateRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(store.create_inbox_item, request.model_dump(exclude_none=True), **context.arguments())


@router.post("/inbox/{inbox_id}/promote")
async def promote_inbox_item(
    inbox_id: str,
    request: InboxPromoteRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        store.promote_inbox_item,
        inbox_id,
        request.project_id,
        expected_version=request.expected_version,
        **context.arguments(),
    )
