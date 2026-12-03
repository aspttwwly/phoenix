"""Authenticated quant architecture task card binding, four-client dispatch, and one-action handoff."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from collaboration.project_adapter import QUANT_DEFAULT_PROJECT
from collaboration.store import CollaborationStore
from web.api.collaboration_auth import CollaborationPrincipal, get_collaboration_owner
from web.api.collaboration_models import CollaborationRequest, Identifier, ShortText, Text, VersionedRequest
from web.api.deps import get_project_root
from web.api.routers.collaboration import (
    CollaborationWriteContext,
    collaboration_call,
    collaboration_write_context,
    get_collaboration_store,
)

router = APIRouter(tags=["quant_tasks"])


def get_quant_task_service(store: CollaborationStore = Depends(get_collaboration_store)) -> Any:
    from collaboration.quant_tasks import QuantTaskService

    return collaboration_call(QuantTaskService, store, get_project_root())


class QuantBindRequest(VersionedRequest):
    project_root: str = Field(default=str(QUANT_DEFAULT_PROJECT), min_length=1, max_length=1024)
    task_db_path: str | None = Field(default=None, max_length=1024)
    read_only_db: bool = False


class QuantCreateCardRequest(CollaborationRequest):
    actor: ShortText
    title: ShortText
    goal: str = Field(default="", max_length=8000)
    node_ids: list[ShortText] = Field(min_length=1, max_length=50)
    boundaries: str = Field(default="", max_length=8000)
    checkpoint: str = Field(default="", max_length=20000)
    unknowns: str = Field(default="", max_length=8000)
    next_step: Text
    acceptance: Text
    evidence: list[Text] = Field(default_factory=list, max_length=100)
    request_id: ShortText | None = None


class QuantDispatchRequest(CollaborationRequest):
    route_id: Identifier
    role: Literal["planner", "implementer", "reviewer", "acceptor"] = "reviewer"
    responsibility: Text
    read_revision: int | None = Field(default=None, ge=1)
    instruction: str = Field(default="", max_length=16000)
    target_files: list[ShortText] = Field(default_factory=list, max_length=20)
    dispatch_origin_cwd: str | None = Field(default=None, max_length=1024)
    session_mode: Literal["new_session", "resume_phoenix_session"] = "new_session"


class QuantHandoffRequest(CollaborationRequest):
    action: Literal["return_to_previous", "submit_for_review"]
    expected_revision: int = Field(strict=True, ge=1)
    card_actor: ShortText
    checkpoint: Text
    evidence: list[Text] | None = Field(default=None, max_length=200)
    unknowns: str = Field(default="", max_length=8000)
    next_step: Text
    target_route_id: Identifier | None = None
    next_role: Literal["planner", "implementer", "reviewer", "acceptor"] | None = None
    next_responsibility: str | None = Field(default=None, max_length=4000)
    next_instruction: str = Field(default="", max_length=16000)
    target_files: list[ShortText] = Field(default_factory=list, max_length=20)
    source_dispatch_id: Identifier | None = None
    card_request_id: ShortText | None = None
    dispatch_origin_cwd: str | None = Field(default=None, max_length=1024)


class QuantRetryDispatchRequest(CollaborationRequest):
    override_route_id: Identifier | None = None
    dispatch_origin_cwd: str | None = Field(default=None, max_length=1024)


@router.get("/routes")
async def list_quant_routes(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(service.routes)


@router.get("/projects/{project_id}")
async def get_quant_project(
    project_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(service.project_overview, project_id)


@router.post("/projects/{project_id}/bind")
async def bind_quant_project(
    project_id: str,
    request: QuantBindRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.bind_project,
        project_id,
        project_root=request.project_root,
        task_db_path=request.task_db_path,
        read_only_db=request.read_only_db,
        expected_version=request.expected_version,
        **context.arguments(),
    )


@router.post("/projects/{project_id}/cards")
async def create_quant_card(
    project_id: str,
    request: QuantCreateCardRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.create_card,
        project_id,
        request.model_dump(exclude_none=True),
        **context.arguments(),
    )


@router.get("/projects/{project_id}/tasks/{external_task_id}")
async def get_quant_card_detail(
    project_id: str,
    external_task_id: str,
    revision: int | None = Query(default=None, ge=1),
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(service.card_detail, project_id, external_task_id, revision=revision)


@router.post("/projects/{project_id}/tasks/{external_task_id}/dispatch", status_code=202)
async def dispatch_quant_card(
    project_id: str,
    external_task_id: str,
    request: QuantDispatchRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.dispatch_card,
        project_id,
        external_task_id,
        route_id=request.route_id,
        role=request.role,
        responsibility=request.responsibility,
        read_revision=request.read_revision,
        instruction=request.instruction,
        target_files=request.target_files,
        dispatch_origin_cwd=request.dispatch_origin_cwd,
        session_mode=request.session_mode,
        **context.arguments(),
    )


@router.post("/projects/{project_id}/tasks/{external_task_id}/handoff")
async def handoff_quant_card(
    project_id: str,
    external_task_id: str,
    request: QuantHandoffRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.handoff_card,
        project_id,
        external_task_id,
        action=request.action,
        expected_revision=request.expected_revision,
        card_actor=request.card_actor,
        checkpoint=request.checkpoint,
        evidence=request.evidence,
        unknowns=request.unknowns,
        next_step=request.next_step,
        target_route_id=request.target_route_id,
        next_role=request.next_role,
        next_responsibility=request.next_responsibility,
        next_instruction=request.next_instruction,
        target_files=request.target_files,
        source_dispatch_id=request.source_dispatch_id,
        card_request_id=request.card_request_id,
        dispatch_origin_cwd=request.dispatch_origin_cwd,
        **context.arguments(),
    )


@router.post("/projects/{project_id}/handoffs/{handoff_id}/retry-dispatch")
async def retry_quant_handoff_dispatch(
    project_id: str,
    handoff_id: str,
    request: QuantRetryDispatchRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_quant_task_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.retry_handoff_dispatch,
        project_id,
        handoff_id,
        override_route_id=request.override_route_id,
        dispatch_origin_cwd=request.dispatch_origin_cwd,
        **context.arguments(),
    )
