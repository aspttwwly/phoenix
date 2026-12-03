"""Authenticated recovery and read-only legacy-project observation."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import Field

from web.api.collaboration_auth import CollaborationPrincipal, get_collaboration_owner
from web.api.collaboration_models import CollaborationRequest, Identifier, Text, VersionedRequest
from web.api.deps import get_project_root
from web.api.routers.collaboration import (
    CollaborationWriteContext, collaboration_call, collaboration_write_context, get_collaboration_store,
)

router = APIRouter(tags=["operations"])


def service(store=Depends(get_collaboration_store)):
    from collaboration.operations import OperationsService
    return collaboration_call(OperationsService, store, get_project_root())


def projects(store=Depends(get_collaboration_store)):
    from collaboration.project_adapter import ProjectAdapterService
    return collaboration_call(ProjectAdapterService, store, get_project_root())


class ReasonRequest(CollaborationRequest):
    reason: Text


class RestoreRequest(ReasonRequest):
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ConnectRequest(VersionedRequest):
    project_id: Identifier
    adapter_id: Identifier


class AttachRunRequest(VersionedRequest):
    task_id: Identifier
    external_run_id: Identifier
    delivery_id: Identifier | None = None


@router.get("/status")
async def status(task_id: str | None = None, _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
                 manager=Depends(service)):
    return collaboration_call(manager.status, task_id)


@router.get("/backups")
async def backups(_owner: CollaborationPrincipal = Depends(get_collaboration_owner), manager=Depends(service)):
    return collaboration_call(manager.packages)


@router.post("/backups")
async def backup(request: ReasonRequest, context: CollaborationWriteContext = Depends(collaboration_write_context),
                 manager=Depends(service)):
    return collaboration_call(manager.create_backup, request.reason, **context.arguments())


@router.get("/backups/{package_id}/verification")
async def verify_backup(package_id: str, _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
                         manager=Depends(service)):
    return collaboration_call(manager.verify_package, package_id)


@router.post("/backups/{package_id}/restore")
async def restore(package_id: str, request: RestoreRequest,
                  context: CollaborationWriteContext = Depends(collaboration_write_context), manager=Depends(service)):
    return collaboration_call(manager.restore, package_id, request.manifest_sha256, request.reason, **context.arguments())


@router.post("/recovery/activate")
async def activate(request: RestoreRequest, context: CollaborationWriteContext = Depends(collaboration_write_context),
                    manager=Depends(service)):
    return collaboration_call(manager.activate, request.manifest_sha256, request.reason, **context.arguments())


@router.get("/projects/catalog")
async def catalog(_owner: CollaborationPrincipal = Depends(get_collaboration_owner), manager=Depends(projects)):
    return collaboration_call(manager.catalog)


@router.get("/projects/connections")
async def connections(project_id: str | None = None, _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
                       manager=Depends(projects)):
    return collaboration_call(manager.connections, project_id)


@router.post("/projects/connections")
async def connect(request: ConnectRequest, context: CollaborationWriteContext = Depends(collaboration_write_context),
                   manager=Depends(projects)):
    return collaboration_call(manager.connect, request.project_id, request.adapter_id,
                             expected_version=request.expected_version, **context.arguments())


@router.get("/projects/connections/{connection_id}/observation")
async def observe(connection_id: str, _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
                   manager=Depends(projects)):
    return collaboration_call(manager.observe, connection_id)


class RefreshConnectionRequest(VersionedRequest):
    pass


@router.post("/projects/connections/{connection_id}/refresh")
async def refresh_connection(connection_id: str, request: RefreshConnectionRequest,
                              context: CollaborationWriteContext = Depends(collaboration_write_context),
                              manager=Depends(projects)):
    return collaboration_call(manager.refresh_connection, connection_id,
                             expected_version=request.expected_version, **context.arguments())


@router.post("/projects/connections/{connection_id}/execute")
async def execution_guard(connection_id: str, request: ReasonRequest,
                           _context: CollaborationWriteContext = Depends(collaboration_write_context),
                           manager=Depends(projects)):
    return collaboration_call(manager.assert_can_execute, connection_id)


@router.post("/projects/connections/{connection_id}/runs")
async def attach(connection_id: str, request: AttachRunRequest,
                  context: CollaborationWriteContext = Depends(collaboration_write_context), manager=Depends(projects)):
    return collaboration_call(manager.attach_existing_run, connection_id, request.task_id, request.external_run_id,
                             delivery_id=request.delivery_id, expected_version=request.expected_version,
                             **context.arguments())


@router.get("/projects/tasks/{task_id}/links")
async def links(task_id: str, _owner: CollaborationPrincipal = Depends(get_collaboration_owner), manager=Depends(projects)):
    return collaboration_call(manager.links, task_id)


@router.get("/projects/links/{link_id}/verification")
async def verify_link(link_id: str, _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
                       manager=Depends(projects)):
    return collaboration_call(manager.verify_link, link_id)
