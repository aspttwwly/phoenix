"""Queue individual engineering commands; HTTP never runs a model or shell."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from collaboration.store import CollaborationStore
from web.api.collaboration_auth import CollaborationPrincipal, get_collaboration_owner
from web.api.deps import get_project_root
from web.api.engineering_models import EngineeringCommandRequest, EngineeringUnknownResolutionRequest
from web.api.routers.collaboration import (
    CollaborationWriteContext,
    collaboration_call,
    collaboration_write_context,
    get_collaboration_store,
)

router = APIRouter(tags=["engineering"])


def get_engineering_service(base: CollaborationStore = Depends(get_collaboration_store)) -> Any:
    from collaboration.engineering_service import EngineeringService
    from collaboration.engineering_store import EngineeringStore

    store = collaboration_call(EngineeringStore, base.project_root)
    return collaboration_call(EngineeringService, store, get_project_root())


@router.get("/profiles")
async def list_profiles(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_engineering_service),
) -> Any:
    return collaboration_call(service.profiles)


@router.get("/tasks/{task_id}")
async def get_engineering(
    task_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_engineering_service),
) -> dict[str, Any]:
    return collaboration_call(service.get, task_id)


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_engineering_service),
) -> dict[str, Any]:
    return collaboration_call(service.get_job, job_id)


@router.get("/tasks/{task_id}/events")
async def list_events(
    task_id: str,
    after_seq: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_engineering_service),
) -> dict[str, Any]:
    return collaboration_call(service.events, task_id, after_seq=after_seq, limit=limit)


@router.get("/tasks/{task_id}/handoff")
async def get_handoff(
    task_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_engineering_service),
) -> dict[str, Any]:
    return collaboration_call(service.handoff, task_id)


@router.post("/tasks/{task_id}/commands", status_code=202)
async def queue_command(
    task_id: str,
    request: EngineeringCommandRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_engineering_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.command, task_id, request.action, request.payload,
        expected_version=request.expected_version, **context.arguments(),
    )


@router.post("/jobs/{job_id}/resolve")
async def resolve_unknown_job(
    job_id: str,
    request: EngineeringUnknownResolutionRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_engineering_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.resolve_unknown, job_id, expected_version=request.expected_version,
        reason=request.reason, **context.arguments(),
    )
