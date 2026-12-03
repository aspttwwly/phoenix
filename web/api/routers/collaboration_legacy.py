"""Owner-triggered migration of fixed legacy task IDs, never arbitrary paths."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from collaboration.legacy import import_legacy_plan
from collaboration.store import CollaborationStore
from web.api.collaboration_models import CollaborationRequest, Identifier
from web.api.routers.collaboration import (
    CollaborationWriteContext,
    collaboration_call,
    collaboration_write_context,
    get_collaboration_store,
)

router = APIRouter(tags=["collaboration"])


class LegacyImportRequest(CollaborationRequest):
    project_id: Identifier
    legacy_task_id: Identifier


@router.post("/imports/legacy-plans")
async def import_plan(
    request: LegacyImportRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    store: CollaborationStore = Depends(get_collaboration_store),
) -> dict[str, Any]:
    return collaboration_call(
        import_legacy_plan, store, request.project_id, request.legacy_task_id, **context.arguments()
    )
