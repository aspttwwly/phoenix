"""Runs API router — start and query committee runs."""

from __future__ import annotations

import json
import shutil
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from phoenix_report_index import build_report_index
from web.api.auth import verify_api_key
from web.api.deps import get_committee_runner, get_runs_dir
from web.api.models import RunListItem, RunRequest, RunResponse

router = APIRouter(tags=["runs"])


@router.post("", response_model=RunResponse)
async def start_run(
    request: RunRequest,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Start a new committee run.

    Calls ``CommitteeRunner.run()`` synchronously.  For long-running tasks
    use the WebSocket endpoint to receive progress updates.
    """
    runner = get_committee_runner()
    payload = runner.run(
        task=request.task,
        mode=request.mode,
        model_aliases=request.model_aliases,
        files=request.files,
        dry_run=request.dry_run,
    )
    return payload


@router.get("", response_model=list[RunListItem])
async def list_runs(
    limit: int = 50,
    offset: int = 0,
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """List all committee runs, newest first."""
    runs_dir = get_runs_dir()
    index = build_report_index(runs_dir)
    items = []
    for entry in index[offset : offset + limit]:
        items.append(
            {
                "run_id": entry.run_id,
                "mode": entry.mode,
                "task": entry.task,
                "dry_run": entry.dry_run,
                "elapsed_seconds": entry.elapsed_seconds,
                "models": entry.models,
                "success_count": entry.success_count,
                "failure_count": entry.failure_count,
                "total_cost_usd": entry.total_cost_usd,
                "total_tokens": entry.total_tokens,
            }
        )
    return items


@router.get("/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get full details of a specific run."""
    runs_dir = get_runs_dir()
    cj_path = runs_dir / run_id / "committee.json"
    if not cj_path.exists():
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    data = json.loads(cj_path.read_text(encoding="utf-8"))
    return data


@router.get("/{run_id}/report")
async def get_run_report(
    run_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Get the Markdown report for a specific run."""
    runs_dir = get_runs_dir()
    report_path = runs_dir / run_id / "report.md"
    if not report_path.exists():
        raise HTTPException(status_code=404, detail=f"Report for run {run_id} not found")
    return {"report": report_path.read_text(encoding="utf-8")}


@router.delete("/{run_id}")
async def delete_run(
    run_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Delete a run's data directory."""
    runs_dir = get_runs_dir()
    run_dir = runs_dir / run_id
    if not run_dir.exists():
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    shutil.rmtree(run_dir)
    return {"status": "deleted", "run_id": run_id}
