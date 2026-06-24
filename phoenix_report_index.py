"""Structured report index for Phoenix committee runs.

Reads ``committee.json`` files from the ``runs/`` directory to build a
searchable index with structured metadata (task, mode, models, cost,
success rate, etc.) — much richer than Markdown-only parsing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class ReportIndexEntry:
    """One entry in the report index, derived from a single committee run."""

    run_id: str
    timestamp: datetime | None
    task: str
    mode: str
    models: list[str]
    dry_run: bool
    elapsed_seconds: float
    total_cost_usd: float
    total_tokens: int
    success_count: int
    failure_count: int
    report_path: Path | None
    committee_json_path: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "task": self.task,
            "mode": self.mode,
            "models": self.models,
            "dry_run": self.dry_run,
            "elapsed_seconds": self.elapsed_seconds,
            "total_cost_usd": self.total_cost_usd,
            "total_tokens": self.total_tokens,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "report_path": str(self.report_path) if self.report_path else None,
            "committee_json_path": str(self.committee_json_path),
        }


def _parse_run_timestamp(run_id: str) -> datetime | None:
    """Extract timestamp from a run_id like ``20260621_130509``."""
    for _fmt in ("%Y%m%d_%H%M%S", "autopilot_%Y%m%d_%H%M%S"):
        try:
            # Strip prefix if present
            clean = run_id
            if "autopilot_" in run_id:
                clean = run_id.split("autopilot_", 1)[1]
            return datetime.strptime(clean, "%Y%m%d_%H%M%S")
        except (ValueError, IndexError):
            continue
    return None


def _read_committee_json(path: Path) -> dict[str, Any] | None:
    """Read and parse a committee.json file, returning None on failure."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        pass
    return None


def build_report_index(runs_dir: Path) -> list[ReportIndexEntry]:
    """Scan ``runs/*/committee.json`` and build a structured index.

    Returns entries sorted by timestamp descending (newest first).
    Falls back to file modification time when the run_id has no timestamp.
    """
    if not runs_dir.exists():
        return []

    entries: list[ReportIndexEntry] = []
    for run_dir in runs_dir.iterdir():
        if not run_dir.is_dir():
            continue
        cj_path = run_dir / "committee.json"
        if not cj_path.exists():
            continue

        data = _read_committee_json(cj_path)
        if not data:
            continue

        run_id = data.get("run_id") or run_dir.name
        results = data.get("results") or []

        success_count = sum(1 for r in results if r.get("ok"))
        failure_count = sum(1 for r in results if not r.get("ok"))
        total_tokens = sum(r.get("total_tokens", 0) for r in results)

        cost_summary = data.get("cost_summary") or {}
        total_cost = cost_summary.get("total_cost_usd", 0.0)

        report_path = run_dir / "report.md"
        if not report_path.exists():
            report_path = None

        timestamp = _parse_run_timestamp(run_id)
        if timestamp is None:
            try:
                mtime = cj_path.stat().st_mtime
                timestamp = datetime.fromtimestamp(mtime)
            except OSError:
                timestamp = None

        entries.append(
            ReportIndexEntry(
                run_id=run_id,
                timestamp=timestamp,
                task=data.get("task", ""),
                mode=data.get("mode", ""),
                models=data.get("models", []),
                dry_run=data.get("dry_run", False),
                elapsed_seconds=data.get("elapsed_seconds", 0.0),
                total_cost_usd=total_cost,
                total_tokens=total_tokens,
                success_count=success_count,
                failure_count=failure_count,
                report_path=report_path,
                committee_json_path=cj_path,
            )
        )

    # Sort by timestamp descending (newest first)
    entries.sort(key=lambda e: e.timestamp or datetime.min, reverse=True)
    return entries


def search_reports(
    index: list[ReportIndexEntry],
    query: str = "",
    mode: str = "",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    dry_run: bool | None = None,
) -> list[ReportIndexEntry]:
    """Filter a report index by query text, mode, date range, and dry_run flag.

    - ``query``: case-insensitive substring match against task, run_id, and model names
    - ``mode``: exact match against mode (review/plan/debug)
    - ``date_from`` / ``date_to``: inclusive timestamp range
    - ``dry_run``: if set, filter to dry-run or non-dry-run entries
    """
    results = list(index)
    lower_query = query.strip().lower()

    if lower_query:
        filtered = []
        for entry in results:
            search_text = " ".join(
                [
                    entry.run_id,
                    entry.task,
                    entry.mode,
                    *entry.models,
                ]
            ).lower()
            if lower_query in search_text:
                filtered.append(entry)
        results = filtered

    if mode:
        results = [e for e in results if e.mode == mode]

    if date_from is not None:
        results = [e for e in results if e.timestamp and e.timestamp >= date_from]

    if date_to is not None:
        results = [e for e in results if e.timestamp and e.timestamp <= date_to]

    if dry_run is not None:
        results = [e for e in results if e.dry_run == dry_run]

    return results


def report_candidates_from_index(index: list[ReportIndexEntry]) -> list[Path]:
    """Return report.md paths from the index (helper for GUI integration)."""
    return [e.report_path for e in index if e.report_path is not None]


def latest_report_from_index(index: list[ReportIndexEntry]) -> Path | None:
    """Return the most recent report.md path (helper for GUI integration)."""
    for entry in index:
        if entry.report_path is not None:
            return entry.report_path
    return None
