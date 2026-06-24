"""Autopilot API router — control autonomous iteration loops."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from web.api.auth import verify_api_key
from web.api.deps import get_stage_plan_store
from web.api.models import AutopilotStartRequest, AutopilotStatusResponse

router = APIRouter(tags=["autopilot"])

# In-memory autopilot state (a full implementation would persist this)
_autopilot_state: dict[str, Any] = {
    "running": False,
    "current_cycle": 0,
    "max_cycles": 0,
    "stage_plan_id": "",
    "last_action": "idle",
}


@router.post("/start")
async def start_autopilot(
    request: AutopilotStartRequest,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Start an autopilot loop.

    Note: Full autopilot execution is complex and stateful.  This endpoint
    records the intent and returns the current status.  A full implementation
    would run the loop in a background task and push updates via WebSocket.
    """
    _autopilot_state.update(
        {
            "running": True,
            "current_cycle": 0,
            "max_cycles": request.max_cycles,
            "stage_plan_id": request.stage_plan_id or "",
            "last_action": "starting",
        }
    )
    return _autopilot_state


@router.post("/stop")
async def stop_autopilot(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Stop the running autopilot loop."""
    _autopilot_state.update(
        {
            "running": False,
            "last_action": "stopped by user",
        }
    )
    return _autopilot_state


@router.get("/status", response_model=AutopilotStatusResponse)
async def autopilot_status(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get current autopilot status."""
    return _autopilot_state


@router.get("/stage-plans")
async def list_stage_plans(
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """List all stage plans."""
    store = get_stage_plan_store()
    plans = store.list_plans()
    return [
        {"plan_id": p.get("plan_id", ""), "title": p.get("title", ""), "stages": len(p.get("stages", []))}
        for p in plans
    ]
