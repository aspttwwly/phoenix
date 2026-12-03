"""Persistent task-wide stage limits, including conservative interrupted reservations."""

from __future__ import annotations

import datetime as dt
import json
import math

from .domain import CollaborationError, canonical_json

DEFAULT_MAX_RUNS = 60
DEFAULT_TOTAL_SECONDS = 3600
DEFAULT_STAGE_SECONDS = 360


def _duration(job):
    value = (job.get("result") or {}).get("elapsed_seconds")
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return float(value)
    try:
        start = dt.datetime.fromisoformat(job["started_at"])
        end = dt.datetime.fromisoformat(job["finished_at"])
        seconds = (end - start).total_seconds()
        return seconds if math.isfinite(seconds) and seconds >= 0 else None
    except (KeyError, TypeError, ValueError):
        return None


def _validate(budget):
    counts = ("max_runs", "per_run_seconds", "max_total_seconds", "runs_used", "version", "recovery_runs_used")
    durations = ("seconds_used", "reserved_seconds", "recovery_seconds_used", "recovery_reserved_seconds")
    if (
        not isinstance(budget, dict)
        or any(type(budget.get(key)) is not int or budget[key] < 0 for key in counts)
        or any(type(budget.get(key)) not in (int, float) or not math.isfinite(budget[key]) or budget[key] < 0 for key in durations)
        or min(budget["max_runs"], budget["per_run_seconds"], budget["max_total_seconds"]) < 1
    ):
        raise CollaborationError("engineering_budget_invalid", "Stage budget cannot be verified; execution is closed.", 409)
    return budget


def read_budget(connection, task_id, *, persist=False):
    row = connection.execute("SELECT data_json FROM engineering_budgets WHERE task_id=?", (task_id,)).fetchone()
    if row:
        try:
            budget = _validate(json.loads(row[0]))
            if budget.get("task_id") != task_id:
                raise CollaborationError("engineering_budget_invalid", "Stage budget belongs to a different task.", 409)
            return budget
        except (TypeError, ValueError) as error:
            raise CollaborationError("engineering_budget_invalid", "Stage budget cannot be verified; execution is closed.", 409) from error
    budget = {
        "task_id": task_id,
        "max_runs": DEFAULT_MAX_RUNS,
        "max_total_seconds": DEFAULT_TOTAL_SECONDS,
        "per_run_seconds": DEFAULT_STAGE_SECONDS,
        "runs_used": 0,
        "seconds_used": 0.0,
        "reserved_seconds": 0.0,
        "recovery_runs_used": 0,
        "recovery_seconds_used": 0.0,
        "recovery_reserved_seconds": 0.0,
        "version": 1,
        "policy": "task_stages_and_conservative_unknown_reservations_v1",
        "recovery_policy": "one_explicit_rollback_after_normal_budget_exhaustion",
        "legacy_usage_backfilled": True,
    }
    # A migration must not grant existing tasks a fresh allowance. Jobs remain
    # the source of historical attempts; unmeasured/unknown attempts reserve a
    # full stage and explicit reconciliation never refunds that reservation.
    for record in connection.execute("SELECT data_json FROM engineering_jobs WHERE task_id=?", (task_id,)):
        job = json.loads(record[0])
        if not job.get("run_id"):
            continue
        budget["runs_used"] += 1
        duration = _duration(job)
        if job.get("status") in {"running", "state_unknown"} or duration is None:
            budget["reserved_seconds"] += DEFAULT_STAGE_SECONDS
        else:
            budget["seconds_used"] += duration
    if persist:
        connection.execute("INSERT INTO engineering_budgets VALUES(?,?)", (task_id, canonical_json(budget)))
    return budget


def budget_view(budget):
    value = dict(_validate(budget))
    value["remaining_runs"] = max(0, value["max_runs"] - value["runs_used"])
    value["remaining_seconds"] = max(0.0, round(value["max_total_seconds"] - value["seconds_used"] - value["reserved_seconds"], 6))
    value["remaining_recovery_runs"] = max(0, 1 - value["recovery_runs_used"])
    value["exhausted"] = value["remaining_runs"] <= 0 or value["remaining_seconds"] < 1
    return value


def can_start(budget, action):
    view = budget_view(budget)
    return not view["exhausted"] or (action == "rollback" and view["remaining_recovery_runs"] > 0)


def _save(connection, budget):
    _validate(budget)
    budget["version"] += 1
    connection.execute("UPDATE engineering_budgets SET data_json=? WHERE task_id=?", (canonical_json(budget), budget["task_id"]))


def reserve_stage(connection, task_id, action):
    budget = read_budget(connection, task_id, persist=True)
    view = budget_view(budget)
    if not can_start(budget, action):
        raise CollaborationError("engineering_budget_exhausted", "Task stage budget is exhausted; an owner decision is required.", 409)
    recovery = view["exhausted"]
    reserve = DEFAULT_STAGE_SECONDS if recovery else math.floor(min(budget["per_run_seconds"], view["remaining_seconds"]))
    if recovery:
        budget["recovery_runs_used"] += 1
        budget["recovery_reserved_seconds"] += reserve
    else:
        budget["runs_used"] += 1
        budget["reserved_seconds"] += reserve
    _save(connection, budget)
    return {"budget_reservation_seconds": reserve, "timeout_seconds": reserve, "recovery_exempt": recovery}


def settle_stage(connection, job, result, *, known_terminal):
    if "budget_reservation_seconds" not in job or job.get("budget_settled"):
        return
    budget = read_budget(connection, job["task_id"], persist=True)
    elapsed = result.get("elapsed_seconds")
    # Invalid/missing measurements never create a refund. Existing callers may
    # omit time; keep their reservation conservative rather than invent zero.
    measured = type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0
    if known_terminal and measured:
        prefix = "recovery_" if job.get("recovery_exempt") else ""
        key = prefix + "reserved_seconds"
        budget[key] = max(0.0, round(budget[key] - job["budget_reservation_seconds"], 6))
        budget[prefix + "seconds_used"] = round(budget[prefix + "seconds_used"] + elapsed, 6)
        _save(connection, budget)
    job["budget_settled"] = True
    job["budget_accounting"] = "measured_terminal" if known_terminal and measured else "conservative_reservation_retained"
