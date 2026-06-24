"""Metrics API router — dashboard data and aggregations."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from phoenix_metrics import (
    aggregate_mode_metrics,
    aggregate_model_metrics,
    aggregate_run_metrics,
    dashboard_summary,
)
from web.api.auth import verify_api_key
from web.api.deps import get_runs_dir
from web.api.models import (
    DashboardSummaryResponse,
    ModelMetricsResponse,
    ModeMetricsResponse,
    RunMetricsResponse,
)

router = APIRouter(tags=["metrics"])


@router.get("/summary", response_model=DashboardSummaryResponse)
async def get_summary(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get complete dashboard summary (runs, models, modes)."""
    runs_dir = get_runs_dir()
    return dashboard_summary(runs_dir)


@router.get("/runs", response_model=RunMetricsResponse)
async def get_run_metrics(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get aggregate run metrics."""
    runs_dir = get_runs_dir()
    return aggregate_run_metrics(runs_dir).to_dict()


@router.get("/models", response_model=list[ModelMetricsResponse])
async def get_model_metrics(
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """Get per-model metrics."""
    runs_dir = get_runs_dir()
    return [m.to_dict() for m in aggregate_model_metrics(runs_dir)]


@router.get("/modes", response_model=list[ModeMetricsResponse])
async def get_mode_metrics(
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """Get per-mode metrics."""
    runs_dir = get_runs_dir()
    return [m.to_dict() for m in aggregate_mode_metrics(runs_dir)]


@router.get("/cost")
async def get_cost_metrics(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get cost metrics aggregated from all runs.

    Reads cost_summary from each committee.json.
    """
    runs_dir = get_runs_dir()
    run_metrics = aggregate_run_metrics(runs_dir)
    return {
        "total_cost_usd": round(run_metrics.total_cost_usd, 6),
        "avg_cost_per_run": round(run_metrics.avg_cost_per_run, 6),
        "total_tokens": run_metrics.total_tokens,
        "avg_tokens_per_run": run_metrics.avg_tokens_per_run,
    }
