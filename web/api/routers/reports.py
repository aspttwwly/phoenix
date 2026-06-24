"""Reports API router — search and browse report index."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from phoenix_report_index import build_report_index, search_reports
from web.api.auth import verify_api_key
from web.api.deps import get_runs_dir
from web.api.models import ReportEntry

router = APIRouter(tags=["reports"])


@router.get("", response_model=list[ReportEntry])
async def search_reports_endpoint(
    query: str = "",
    mode: str = "",
    dry_run: bool | None = None,
    limit: int = 100,
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """Search the report index.

    Supports filtering by query text (substring match), mode, and dry_run flag.
    """
    runs_dir = get_runs_dir()
    index = build_report_index(runs_dir)
    results = search_reports(index, query=query, mode=mode, dry_run=dry_run)
    return [entry.to_dict() for entry in results[:limit]]


@router.get("/latest")
async def latest_report(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get the most recent report."""
    runs_dir = get_runs_dir()
    index = build_report_index(runs_dir)
    if not index:
        raise HTTPException(status_code=404, detail="No reports found")
    entry = index[0]
    result = entry.to_dict()
    # Include report content if available
    if entry.report_path and entry.report_path.exists():
        result["content"] = entry.report_path.read_text(encoding="utf-8")
    return result


@router.get("/{run_id}", response_model=ReportEntry)
async def get_report(
    run_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get a specific report by run ID."""
    runs_dir = get_runs_dir()
    index = build_report_index(runs_dir)
    for entry in index:
        if entry.run_id == run_id:
            return entry.to_dict()
    raise HTTPException(status_code=404, detail=f"Report for run {run_id} not found")
