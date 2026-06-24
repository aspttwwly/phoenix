"""Metrics aggregation for Phoenix committee runs.

Aggregates data from ``runs/*/committee.json``, ``provider_health/``,
and research memory to produce dashboard-ready summaries.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class RunMetrics:
    """Aggregate metrics across all committee runs."""

    total_runs: int
    successful_runs: int
    failed_runs: int
    dry_run_count: int
    success_rate: float
    avg_elapsed_seconds: float
    total_elapsed_seconds: float
    total_tokens: int
    avg_tokens_per_run: int
    total_cost_usd: float
    avg_cost_per_run: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_runs": self.total_runs,
            "successful_runs": self.successful_runs,
            "failed_runs": self.failed_runs,
            "dry_run_count": self.dry_run_count,
            "success_rate": round(self.success_rate, 4),
            "avg_elapsed_seconds": round(self.avg_elapsed_seconds, 2),
            "total_elapsed_seconds": round(self.total_elapsed_seconds, 2),
            "total_tokens": self.total_tokens,
            "avg_tokens_per_run": self.avg_tokens_per_run,
            "total_cost_usd": round(self.total_cost_usd, 6),
            "avg_cost_per_run": round(self.avg_cost_per_run, 6),
        }


@dataclass
class ModelMetrics:
    """Per-model breakdown of usage across runs."""

    alias: str
    model: str
    provider: str
    call_count: int
    success_count: int
    failure_count: int
    success_rate: float
    avg_elapsed_seconds: float
    total_tokens: int
    total_cost_usd: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "model": self.model,
            "provider": self.provider,
            "call_count": self.call_count,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "success_rate": round(self.success_rate, 4),
            "avg_elapsed_seconds": round(self.avg_elapsed_seconds, 2),
            "total_tokens": self.total_tokens,
            "total_cost_usd": round(self.total_cost_usd, 6),
        }


@dataclass
class ModeMetrics:
    """Per-mode (review/plan/debug) breakdown."""

    mode: str
    run_count: int
    avg_elapsed_seconds: float
    avg_tokens: int
    avg_cost_usd: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "run_count": self.run_count,
            "avg_elapsed_seconds": round(self.avg_elapsed_seconds, 2),
            "avg_tokens": self.avg_tokens,
            "avg_cost_usd": round(self.avg_cost_usd, 6),
        }


def _empty_run_metrics() -> RunMetrics:
    """Return a zeroed-out RunMetrics for empty data."""
    return RunMetrics(
        total_runs=0,
        successful_runs=0,
        failed_runs=0,
        dry_run_count=0,
        success_rate=0.0,
        avg_elapsed_seconds=0.0,
        total_elapsed_seconds=0.0,
        total_tokens=0,
        avg_tokens_per_run=0,
        total_cost_usd=0.0,
        avg_cost_per_run=0.0,
    )


def _read_committee_jsons(runs_dir: Path) -> list[dict[str, Any]]:
    """Read all committee.json files from the runs directory."""
    if not runs_dir.exists():
        return []
    results = []
    for cj_path in runs_dir.glob("*/committee.json"):
        try:
            data = json.loads(cj_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                results.append(data)
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            continue
    return results


def aggregate_run_metrics(runs_dir: Path) -> RunMetrics:
    """Aggregate metrics across all runs in the given directory."""
    runs = _read_committee_jsons(runs_dir)
    if not runs:
        return _empty_run_metrics()

    total_elapsed = 0.0
    total_tokens = 0
    total_cost = 0.0
    successful = 0
    dry_count = 0

    for run in runs:
        elapsed = run.get("elapsed_seconds", 0.0)
        total_elapsed += elapsed
        if run.get("dry_run"):
            dry_count += 1

        results = run.get("results") or []
        run_ok = all(r.get("ok") for r in results) if results else False
        if run_ok:
            successful += 1

        for r in results:
            total_tokens += r.get("total_tokens", 0)

        cost_summary = run.get("cost_summary") or {}
        total_cost += cost_summary.get("total_cost_usd", 0.0)

    n = len(runs)
    return RunMetrics(
        total_runs=n,
        successful_runs=successful,
        failed_runs=n - successful,
        dry_run_count=dry_count,
        success_rate=successful / n if n else 0.0,
        avg_elapsed_seconds=total_elapsed / n if n else 0.0,
        total_elapsed_seconds=total_elapsed,
        total_tokens=total_tokens,
        avg_tokens_per_run=total_tokens // n if n else 0,
        total_cost_usd=total_cost,
        avg_cost_per_run=total_cost / n if n else 0.0,
    )


def aggregate_model_metrics(runs_dir: Path) -> list[ModelMetrics]:
    """Aggregate per-model metrics across all runs."""
    runs = _read_committee_jsons(runs_dir)

    model_data: dict[str, dict[str, Any]] = {}

    for run in runs:
        for result in run.get("results") or []:
            alias = result.get("alias", "unknown")
            if alias not in model_data:
                model_data[alias] = {
                    "model": result.get("model", ""),
                    "provider": result.get("provider", ""),
                    "call_count": 0,
                    "success_count": 0,
                    "failure_count": 0,
                    "total_elapsed": 0.0,
                    "total_tokens": 0,
                    "total_cost": 0.0,
                }
            entry = model_data[alias]
            entry["call_count"] += 1
            if result.get("ok"):
                entry["success_count"] += 1
            else:
                entry["failure_count"] += 1
            entry["total_elapsed"] += result.get("elapsed_seconds", 0.0)
            entry["total_tokens"] += result.get("total_tokens", 0)
            entry["total_cost"] += result.get("cost_usd", 0.0)

    metrics = []
    for alias, data in sorted(model_data.items()):
        n = data["call_count"]
        metrics.append(
            ModelMetrics(
                alias=alias,
                model=data["model"],
                provider=data["provider"],
                call_count=n,
                success_count=data["success_count"],
                failure_count=data["failure_count"],
                success_rate=data["success_count"] / n if n else 0.0,
                avg_elapsed_seconds=data["total_elapsed"] / n if n else 0.0,
                total_tokens=data["total_tokens"],
                total_cost_usd=data["total_cost"],
            )
        )
    return metrics


def aggregate_mode_metrics(runs_dir: Path) -> list[ModeMetrics]:
    """Aggregate per-mode metrics across all runs."""
    runs = _read_committee_jsons(runs_dir)

    mode_data: dict[str, dict[str, Any]] = {}

    for run in runs:
        mode = run.get("mode", "unknown")
        if mode not in mode_data:
            mode_data[mode] = {
                "count": 0,
                "total_elapsed": 0.0,
                "total_tokens": 0,
                "total_cost": 0.0,
            }
        entry = mode_data[mode]
        entry["count"] += 1
        entry["total_elapsed"] += run.get("elapsed_seconds", 0.0)

        for r in run.get("results") or []:
            entry["total_tokens"] += r.get("total_tokens", 0)

        cost_summary = run.get("cost_summary") or {}
        entry["total_cost"] += cost_summary.get("total_cost_usd", 0.0)

    metrics = []
    for mode, data in sorted(mode_data.items()):
        n = data["count"]
        metrics.append(
            ModeMetrics(
                mode=mode,
                run_count=n,
                avg_elapsed_seconds=data["total_elapsed"] / n if n else 0.0,
                avg_tokens=data["total_tokens"] // n if n else 0,
                avg_cost_usd=data["total_cost"] / n if n else 0.0,
            )
        )
    return metrics


def dashboard_summary(runs_dir: Path) -> dict[str, Any]:
    """Build a complete dashboard summary dict for GUI consumption."""
    run_metrics = aggregate_run_metrics(runs_dir)
    model_metrics = aggregate_model_metrics(runs_dir)
    mode_metrics = aggregate_mode_metrics(runs_dir)

    return {
        "runs": run_metrics.to_dict(),
        "models": [m.to_dict() for m in model_metrics],
        "modes": [m.to_dict() for m in mode_metrics],
    }
