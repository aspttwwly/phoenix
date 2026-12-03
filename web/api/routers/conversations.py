"""Queue and observe read-only conversations; never run a model in HTTP requests."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from collaboration.store import CollaborationStore
from web.api.collaboration_auth import CollaborationPrincipal, get_collaboration_owner
from web.api.conversation_models import (
    AgentCancelRequest,
    AgentMessageRequest,
    AgentRecoveryRequest,
    AgentSessionRequest,
    AgentUnknownResolutionRequest,
)
from web.api.deps import get_project_root
from web.api.routers.collaboration import (
    CollaborationWriteContext,
    collaboration_call,
    collaboration_write_context,
    get_collaboration_store,
)

router = APIRouter(tags=["conversations"])


def get_conversation_service(base: CollaborationStore = Depends(get_collaboration_store)) -> Any:
    from collaboration.conversation_service import ConversationService
    from collaboration.conversation_store import ConversationStore

    store = collaboration_call(ConversationStore, base.project_root)
    return collaboration_call(ConversationService, store, get_project_root())


@router.get("/profiles")
async def list_profiles(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_conversation_service),
) -> Any:
    return collaboration_call(service.profiles)


@router.get("/tasks/{task_id}")
async def get_conversation(
    task_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(service.get, task_id)


@router.post("/tasks/{task_id}/sessions")
async def create_agent_session(
    task_id: str,
    request: AgentSessionRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.create_session,
        task_id,
        request.role,
        request.profile_id,
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.post("/tasks/{task_id}/messages", status_code=202)
async def enqueue_agent_message(
    task_id: str,
    request: AgentMessageRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.send,
        task_id,
        request.session_id,
        request.text,
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.post("/tasks/{task_id}/sessions/{session_id}/recover")
async def recover_agent_session(
    task_id: str,
    session_id: str,
    request: AgentRecoveryRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.recover,
        task_id,
        session_id,
        request.profile_id,
        reason=request.reason,
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.get("/jobs/{job_id}")
async def get_conversation_job(
    job_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(service.get_job, job_id)


@router.get("/tasks/{task_id}/handoff")
async def get_conversation_handoff(
    task_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(service.handoff, task_id)


@router.post("/jobs/{job_id}/cancel", status_code=202)
async def cancel_conversation_job(
    job_id: str,
    request: AgentCancelRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.cancel,
        job_id,
        expected_version=request.expected_version,
        reason=request.reason,
        **context.arguments(),
    )


@router.post("/jobs/{job_id}/resolve")
async def resolve_unknown_dispatch(
    job_id: str,
    request: AgentUnknownResolutionRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.resolve_unknown,
        job_id,
        decision=request.decision,
        reason=request.reason,
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.get("/tasks/{task_id}/events")
async def list_conversation_events(
    task_id: str,
    after_seq: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_conversation_service),
) -> dict[str, Any]:
    return collaboration_call(service.events, task_id, after_seq=after_seq, limit=limit)
