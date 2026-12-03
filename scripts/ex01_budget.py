"""Explicit local-owner EX01 configuration: 240s per discussion, 1200s total.

Run only after each unknown discussion and engineering job has been explicitly
resolved. This command does not resolve, recover, dispatch, refund or retry work.
The data root is fixed; it cannot configure daily or another project's budget.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.domain import CollaborationError, text  # noqa: E402
from collaboration.engineering_store import EngineeringStore  # noqa: E402
from collaboration.ex01_registry import ADAPTER_ID, ALLOWED_PATHS, RUNTIME_FILES  # noqa: E402
from scripts.ex01_step import NOTE, atomic_json  # noqa: E402

DATA = ROOT / ".model_committee_backups/ex01"
PER_RUN_SECONDS = 240


def _read_receipt():
    expected = ROOT.resolve(strict=True) / ".model_committee_backups/ex01"
    selected = DATA.resolve(strict=True)
    if selected != expected:
        raise ValueError("Only the fixed independent EX01 data root may be configured.")
    current = DATA.absolute()
    while current != ROOT:
        if current.is_symlink() or bool(getattr(current.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Linked EX01 data roots are not accepted.")
        current = current.parent
    receipt_path = selected / "ex01-seed.json"
    if receipt_path.is_symlink() or receipt_path.stat().st_size > 500000:
        raise ValueError("The EX01 registration receipt is missing or invalid.")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if (receipt.get("schema") != "phoenix_ex01_seed_v1" or receipt.get("adapter_id") != ADAPTER_ID
            or any(not isinstance(receipt.get(key), str) or not receipt[key]
                   for key in ("task_id", "project_id", "goal_revision_id", "plan_revision_id"))):
        raise ValueError("The registered EX01 project, task, goal and plan identities are required.")
    if not (selected / "collaboration_data/phoenix.sqlite3").is_file():
        raise ValueError("An existing EX01 authority database is required; no fresh budget is created.")
    return selected, receipt


def _require_idle(connection, task_id):
    discussion = connection.execute("SELECT data_json FROM conversation_jobs WHERE task_id=?", (task_id,))
    for row in discussion:
        job = json.loads(row[0])
        status = job.get("status")
        if (job.get("active") or status in {"queued", "claimed", "dispatching", "dispatched", "running", "cancel_requested"}
                or (status == "dispatch_unknown" and not (job.get("resolved_at")
                    and job.get("resolution") == "abandoned_after_manual_check"))):
            raise ValueError("Resolve or finish every in-flight and unknown discussion before budget configuration.")
    engineering = connection.execute("SELECT data_json FROM engineering_jobs WHERE task_id=?", (task_id,))
    for row in engineering:
        job = json.loads(row[0])
        status = job.get("status")
        if (job.get("active") or status in {"queued", "claimed", "running", "cancel_requested"}
                or (status == "state_unknown" and not (job.get("resolved_at")
                    and job.get("resolution") == "abandoned_after_process_check"))):
            raise ValueError("Resolve or finish every in-flight and unknown engineering stage before budget configuration.")
    leases = connection.execute("SELECT data_json FROM engineering_leases WHERE task_id=?", (task_id,))
    if any(json.loads(row[0]).get("state") != "released" for row in leases):
        raise ValueError("An active or unknown engineering lease remains; budget configuration is closed.")


def _checked_budget(store, connection, task_id):
    if not connection.execute("SELECT 1 FROM conversation_budgets WHERE task_id=?", (task_id,)).fetchone():
        raise ValueError("The existing cumulative discussion budget is required; refusing to initialize a replacement.")
    budget = store._budget(connection, task_id)
    if (budget.get("task_id") != task_id or type(budget.get("max_runs")) is not int or budget["max_runs"] != 20
            or type(budget.get("max_total_seconds")) is not int or budget["max_total_seconds"] != 1200
            or type(budget.get("per_run_seconds")) is not int or budget["per_run_seconds"] not in {120, PER_RUN_SECONDS}
            or type(budget.get("runs_used")) is not int or budget["runs_used"] < 0
            or type(budget.get("version")) is not int or budget["version"] < 1
            or any(type(budget.get(field)) not in (int, float) or not math.isfinite(budget[field]) or budget[field] < 0
                   for field in ("seconds_used", "reserved_seconds"))):
        raise ValueError("The existing EX01 budget is invalid or differs from the registered 20-run/1200-second policy.")
    return budget


def configure_budget(*, reason: str, key: str):
    """Write one owner configuration with immutable before/after and idempotency."""
    reason = text(reason, "reason", max_length=4000)
    key = text(key, "key", max_length=128)
    selected, receipt = _read_receipt()
    store = EngineeringStore(selected)
    task_id = receipt["task_id"]

    def action(connection, actor, event_key):
        task = store._read(connection, "tasks", task_id)
        store._ensure_open(task)
        if task["project_id"] != receipt["project_id"] or task["goal_revision_id"] != receipt["goal_revision_id"]:
            raise ValueError("The receipt does not match the current EX01 project and goal.")
        project = store._read(connection, "projects", receipt["project_id"])
        plan = store._active_plan(connection, task)
        if (project["current_goal_revision_id"] != receipt["goal_revision_id"]
                or plan["plan_revision_id"] != receipt["plan_revision_id"]
                or plan.get("decision") != "approved" or plan["content"]["allowed_paths"] != list(ALLOWED_PATHS)
                or set(plan["content"]["forbidden_paths"]) != set(RUNTIME_FILES) - set(ALLOWED_PATHS)
                or store._adapter_for_plan(plan["content"]) != ADAPTER_ID):
            raise ValueError("Only the current approved, exactly scoped EX01 plan may configure this budget.")
        _require_idle(connection, task_id)
        before = _checked_budget(store, connection, task_id)
        after = dict(before)
        changed = after["per_run_seconds"] != PER_RUN_SECONDS
        if changed:
            after["per_run_seconds"] = PER_RUN_SECONDS
            store._save_budget(connection, after)
        if any(after[name] != value for name, value in before.items() if name not in {"per_run_seconds", "version"}):
            raise ValueError("Budget accounting or cumulative limits changed unexpectedly.")
        if after["version"] != before["version"] + int(changed):
            raise ValueError("The budget version must advance without reset.")
        record = {"schema": "phoenix_ex01_discussion_budget_config_v1", "task_id": task_id, "actor": actor,
                  "operator_note": NOTE, "reason": reason, "before": before, "after": after, "changed": changed,
                  "max_total_seconds_unchanged": True, "consumed_and_reserved_unchanged": True,
                  "dispatch_performed": False, "unknown_resolution_performed": False,
                  "automatic_continuation": False}
        store._event(connection, "conversation.budget_configured", record, actor, event_key,
                     project_id=task["project_id"], task_id=task_id, version=task["version"])
        return record

    result = store._write("ex01.configure_discussion_budget_240",
                          {"task_id": task_id, "plan_revision_id": receipt["plan_revision_id"],
                           "per_run_seconds": PER_RUN_SECONDS, "reason": reason}, "local_owner", key, action)
    stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
    output = selected / "manual_steps" / (stamp + "-budget240.json")
    atomic_json(output, result)
    return {**result, "evidence": str(output)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reason", required=True, help="Explicit owner reason; no cumulative limit increase.")
    parser.add_argument("--key", required=True, help="Stable idempotency key for this exact configuration.")
    args = parser.parse_args(argv)
    try:
        result = configure_budget(reason=args.reason, key=args.key)
        print(json.dumps({"configured": True, "task_id": result["data"]["task_id"],
                          "before": result["data"]["before"], "after": result["data"]["after"],
                          "replayed": result["replayed"], "evidence": result["evidence"]}, ensure_ascii=True))
        return 0
    except (CollaborationError, OSError, ValueError) as error:
        print(json.dumps({"configured": False, "error": str(error)}, ensure_ascii=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
