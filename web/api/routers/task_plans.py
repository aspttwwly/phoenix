"""Task Plans API router — manage task plan lifecycle."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from task_plan_store import TaskPlanStore
from web.api.auth import verify_api_key
from web.api.deps import get_project_root

router = APIRouter(tags=["task-plans"])


def _get_store() -> TaskPlanStore:
    return TaskPlanStore(get_project_root() / "task_plans")


@router.get("")
async def list_task_plans(
    limit: int = 20,
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """List recent task plans."""
    store = _get_store()
    plans = store.list_latest(limit)
    return plans


@router.get("/{task_plan_id}")
async def get_task_plan(
    task_plan_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get a specific task plan."""
    store = _get_store()
    plan = store.load(task_plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail=f"Task plan {task_plan_id} not found")
    return plan
