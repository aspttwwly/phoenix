"""Autopilot API router — control autonomous iteration loops."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from web.api.auth import verify_api_key
from web.api.deps import get_stage_plan_store
from web.api.models import AutopilotStartRequest, AutopilotStatusResponse

router = APIRouter(tags=["autopilot"])

# This Web API does not yet control a worker or observe the desktop GUI loop.
_autopilot_state: dict[str, Any] = {
    "running": False,
    "current_cycle": 0,
    "max_cycles": 0,
    "stage_plan_id": "",
    "last_action": "not_implemented",
    "execution_available": False,
    "message": "网页自动执行尚未接通；此接口不会启动或停止任务，也未核验桌面端的运行状态。",
}


@router.post("/start")
async def start_autopilot(
    request: AutopilotStartRequest,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Fail explicitly until Web execution is connected to a real worker."""
    raise HTTPException(
        status_code=501,
        detail={"code": "not_implemented", "operation": "autopilot.start", "message": _autopilot_state["message"]},
    )


@router.post("/stop")
async def stop_autopilot(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Do not claim that an unobserved process has been stopped."""
    raise HTTPException(
        status_code=501,
        detail={"code": "not_implemented", "operation": "autopilot.stop", "message": _autopilot_state["message"]},
    )


@router.get("/status", response_model=AutopilotStatusResponse)
async def autopilot_status(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Describe Web capability, not the unobserved desktop Autopilot state."""
    return dict(_autopilot_state)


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
