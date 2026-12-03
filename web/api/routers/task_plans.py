"""Task Plans API router — manage task plan lifecycle."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from task_plan_store import MAX_TASK_PLAN_LIST_LIMIT, TaskPlanReadError, TaskPlanStore
from web.api.auth import verify_api_key
from web.api.deps import get_project_root

router = APIRouter(tags=["task-plans"])


def _get_store() -> TaskPlanStore:
    return TaskPlanStore(get_project_root())


@router.get("")
async def list_task_plans(
    limit: int = Query(20, ge=1, le=MAX_TASK_PLAN_LIST_LIMIT),
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """List recent task plans."""
    store = _get_store()
    try:
        return store.list_latest(limit)
    except TaskPlanReadError:
        raise HTTPException(status_code=500, detail="Stored task plan catalog could not be read.") from None


@router.get("/{task_plan_id}")
async def get_task_plan(
    task_plan_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get a specific task plan."""
    store = _get_store()
    try:
        return store.load(task_plan_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Task plan not found.") from None
    except TaskPlanReadError:
        raise HTTPException(status_code=500, detail="Stored task plan could not be read.") from None
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid task plan ID or path.") from None
