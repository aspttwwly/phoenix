"""Read-only P3 evidence export. Never dispatch a command, runner, or model."""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import hashlib
import json
import shutil
import sqlite3
import stat
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from collaboration.domain import canonical_json, content_hash  # noqa: E402
from collaboration.engineering_store import EngineeringStore  # noqa: E402
from collaboration.engineering_workspace import delivery_bundle_hash, digest  # noqa: E402
from collaboration.handoff import build_handoff  # noqa: E402
from collaboration.redaction import redact  # noqa: E402


def confined(path: Path, root: Path, *, existing=False) -> Path:
    path = path if path.is_absolute() else root / path
    candidate = path.absolute()
    resolved = candidate.resolve(strict=existing)
    resolved.relative_to(root.resolve())
    candidate.relative_to(root.resolve())
    current = candidate
    while current != root.resolve():
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("Export paths cannot contain links or junctions.")
        current = current.parent
    return resolved


def sha256(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for part in iter(lambda: stream.read(1048576), b""):
            value.update(part)
    return value.hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(redact(value), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


class ReadOnlyEngineeringStore(EngineeringStore):
    def __init__(self, project_root, database=None):
        # Do not call the normal constructor: even CREATE IF NOT EXISTS would
        # violate the export's read-only source contract.
        self.project_root = Path(project_root).resolve()
        self.root = self.project_root / "collaboration_data"
        self.db_path = Path(database or self.root / "phoenix.sqlite3").resolve(strict=True)

    @contextlib.contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        try:
            yield connection
        finally:
            connection.close()


def capture(store, connection, task_id):
    task = store._get_task(connection, task_id)
    count = connection.execute("SELECT COUNT(*) FROM events WHERE task_id=?", (task_id,)).fetchone()[0]
    return {
        "task": task,
        "project": store._get_project(connection, task["project_id"]),
        "events": store._events(connection, task_id=task_id, limit=max(count, 1))["events"],
        "event_seq": connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0],
        "conversation": store._conversation(connection, task_id),
        "engineering": store._view(connection, task_id),
    }


def database_fingerprint(connection):
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    records = {}
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        rows = [list(row) for row in connection.execute("SELECT * FROM " + quoted)]
        rows.sort(key=canonical_json)
        records[table] = {"rows": len(rows), "sha256": content_hash(rows)}
    return {"tables": records, "sha256": content_hash(records)}


def assert_check(checks, errors, name, ok, details=None):
    checks[name] = {"passed": ok is True, "details": details}
    if ok is not True:
        errors.append({"code": name, "details": details})


def verify_artifact(store, descriptor, output):
    store._artifact(descriptor)
    source = confined(store.project_root / descriptor["path"], store.project_root, existing=True)
    # Content-addressed names never trust a model-provided artifact_id as a path.
    suffix = source.suffix.lower() if source.suffix.lower() in {".json", ".txt", ".md"} else ".bin"
    destination = output / "artifacts" / (descriptor["sha256"] + suffix)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        shutil.copyfile(source, destination)
    if sha256(destination) != descriptor["sha256"]:
        raise ValueError("Copied artifact does not match its fixed fingerprint.")
    return {**descriptor, "export_path": destination.relative_to(output).as_posix()}


def backup_reconstruction(delivery, deliveries, store, output):
    """Rebuild a manifest in memory; never run rollback or change the source."""
    backup_ref = delivery.get("backup_dir") or delivery.get("backup_ref")
    if not backup_ref:
        return {"delivery_id": delivery["delivery_id"], "applicable": False}
    workspace = store.root / "engineering_workspaces"
    backup = confined(Path(backup_ref), workspace, existing=True)
    files = {}
    for path in sorted(backup.rglob("*")):
        confined(path, backup, existing=True)
        if path.is_file():
            files[path.relative_to(backup).as_posix()] = sha256(path)
    if files != delivery.get("backup_files"):
        raise ValueError("Patch backup files changed.")
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    if (
        not isinstance(manifest, list)
        or len(manifest) != 1
        or manifest[0].get("relative_path") != "strategy.py"
        or manifest[0].get("existed") is not True
    ):
        raise ValueError("Backup manifest exceeds the fixed strategy scope.")
    strategy_backup = confined(Path(manifest[0]["backup_path"]), backup, existing=True)
    raw = strategy_backup.read_bytes()
    reconstructed = copy.deepcopy(delivery["manifest"])
    reconstructed["strategy.py"] = {
        "kind": "file",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
        "binary": b"\0" in raw,
    }
    restored_tree = digest(reconstructed)
    parent = deliveries.get(delivery.get("parent_delivery_id"))
    if restored_tree != delivery.get("base_tree_hash") or not parent or restored_tree != parent["tree_hash"]:
        raise ValueError("Backup reconstruction does not match the recorded parent tree.")
    copied = output / "patch_backups" / delivery["delivery_id"]
    copied.mkdir(parents=True, exist_ok=True)
    for relative in files:
        destination = copied / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backup / relative, destination)
    return {
        "delivery_id": delivery["delivery_id"],
        "applicable": True,
        "parent_delivery_id": parent["delivery_id"],
        "reconstructed_tree_hash": restored_tree,
        "expected_parent_tree_hash": parent["tree_hash"],
        "backup_files": files,
        "export_path": copied.relative_to(output).as_posix(),
        "verified": True,
    }


def summarize(snapshot, store, output, sample):
    state, conversation = snapshot["engineering"], snapshot["conversation"]
    checks, errors, warnings = {}, [], []
    deliveries = {item["delivery_id"]: item for item in state["deliveries"]}
    lineage, fixed = [], []
    for delivery in deliveries.values():
        valid = (
            delivery_bundle_hash(delivery) == delivery["delivery_bundle_hash"]
            and digest(delivery["manifest"]) == delivery["tree_hash"] == delivery["manifest_hash"]
        )
        assert_check(checks, errors, "delivery:" + delivery["delivery_id"], valid)
        parent = deliveries.get(delivery.get("parent_delivery_id"))
        assert_check(
            checks,
            errors,
            "parent:" + delivery["delivery_id"],
            parent is not None or delivery.get("parent_delivery_id") is None,
        )
        fixed.append({path: value for path, value in delivery["manifest"].items() if path != "strategy.py"})
        lineage.append(
            {
                key: delivery.get(key)
                for key in (
                    "delivery_id",
                    "parent_delivery_id",
                    "rolled_back_delivery_id",
                    "tree_hash",
                    "code_hash",
                    "data_hash",
                    "config_hash",
                    "environment_hash",
                    "command_registry_hash",
                    "delivery_bundle_hash",
                    "stale",
                    "stale_reasons",
                )
            }
        )
    assert_check(
        checks,
        errors,
        "fixed_manifests_equal",
        bool(fixed) and all(item == fixed[0] for item in fixed),
        {"deliveries": len(fixed), "fixed_paths": sorted(fixed[0]) if fixed else []},
    )
    restorations = []
    for delivery in deliveries.values():
        try:
            restoration = backup_reconstruction(delivery, deliveries, store, output)
            restorations.append(restoration)
            if restoration["applicable"]:
                assert_check(checks, errors, "backup:" + delivery["delivery_id"], restoration["verified"])
            if delivery.get("rolled_back_delivery_id"):
                rolled = deliveries[delivery["rolled_back_delivery_id"]]
                assert_check(
                    checks,
                    errors,
                    "rollback_tree:" + delivery["delivery_id"],
                    delivery["tree_hash"] == rolled.get("base_tree_hash"),
                )
        except (OSError, ValueError, KeyError) as error:
            assert_check(checks, errors, "backup:" + delivery["delivery_id"], False, str(error))
    artifacts = {}
    for collection in (state["jobs"], state["validations"], state["reviews"], state["acceptances"]):
        for record in collection:
            for artifact in record.get("artifacts", []):
                identity = (artifact.get("path"), artifact.get("sha256"))
                if identity in artifacts:
                    continue
                try:
                    artifacts[identity] = verify_artifact(store, artifact, output)
                except (OSError, ValueError) as error:
                    assert_check(checks, errors, "artifact:" + str(artifact.get("artifact_id")), False, str(error))
    oracles = []
    for validation in state["validations"]:
        if validation["kind"] != "backtest":
            continue
        delivery = deliveries[validation["delivery_id"]]
        try:
            # Historical deliveries retain identical frozen data/config; their
            # oracle checks do not run their historical strategy implementation.
            receipt = store._check_oracle(state, delivery, validation, validation.get("artifacts", []))
            oracles.append({"validation_id": validation["validation_id"], "receipt": receipt, "verified": True})
            assert_check(checks, errors, "oracle_receipt:" + validation["validation_id"], True)
        except (OSError, ValueError) as error:
            if validation.get("stale") and not validation.get("oracle_artifact"):
                warnings.append(
                    {
                        "code": "historical_pre_oracle_record",
                        "validation_id": validation["validation_id"],
                        "message": str(error),
                    }
                )
            else:
                assert_check(checks, errors, "oracle_receipt:" + validation["validation_id"], False, str(error))
    runs = {item["run_id"]: item for item in conversation["runs"]}
    children = {item["job_id"]: item for item in conversation["jobs"]}
    sessions = {item["session_id"]: item for item in conversation["sessions"]}
    stages = []
    for job in state["jobs"]:
        child = children.get(job.get("conversation_job_id"))
        run = runs.get(child.get("run_id")) if child else None
        session = sessions.get(child.get("session_id")) if child else None
        validation = job.get("validation") or (job.get("result") or {}).get("validation") or {}
        expected = job.get("profile_snapshot") or {}
        stages.append(
            {
                "job_id": job["job_id"],
                "action": job["action"],
                "status": job["status"],
                "executed": job.get("executed"),
                "reason": job.get("reason"),
                "resolved_at": job.get("resolved_at"),
                "resolution": job.get("resolution"),
                "exit_code_observed": validation.get("exit_code")
                if validation
                else (run.get("exit_code") if run else None),
                "exit_code_notice": "null means unavailable or not applicable; success is never inferred as exit zero",
                "validation_id": validation.get("validation_id"),
                "validation_status": job.get("validation", {}).get("status"),
                "verification_status": job.get("validation", {}).get(
                    "verification_status", validation.get("verification_status")
                ),
                "oracle_status": job.get("validation", {}).get("oracle_status", validation.get("oracle_status")),
                "expected_profile": expected or None,
                "conversation_job_id": child.get("job_id") if child else None,
                "conversation_session_id": session.get("session_id") if session else None,
                "actual_model": run.get("actual_model") if run else None,
                "actual_provider": run.get("provider") if run else None,
                "native_session_id": run.get("native_session_id") if run else None,
                "usage": run.get("usage") if run else None,
            }
        )
    command_events = [
        item
        for item in snapshot["events"]
        if item["event_type"].startswith("engineering.")
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("action")
    ]
    manual_links = []
    for job in state["jobs"]:
        commands = [event for event in command_events if event["payload"].get("job", {}).get("job_id") == job["job_id"]]
        claims = [
            event
            for event in snapshot["events"]
            if event["event_type"] == "engineering.job_claimed" and event["payload"].get("job_id") == job["job_id"]
        ]
        valid = (
            len(commands) == 1
            and commands[0]["actor"] == job.get("created_by") == "local_owner"
            and (not claims or commands[0]["seq"] < claims[0]["seq"])
        )
        manual_links.append(
            {
                "job_id": job["job_id"],
                "command_event_seq": commands[0]["seq"] if commands else None,
                "claim_event_seq": claims[0]["seq"] if claims else None,
                "verified_explicit_owner_command": valid,
            }
        )
    manual = bool(manual_links) and all(item["verified_explicit_owner_command"] for item in manual_links)
    assert_check(
        checks,
        errors,
        "all_steps_manual",
        manual,
        {
            "meaning": "Each stage has a distinct owner command before worker claim; not proof of personal human clicks.",
            "links": manual_links,
        },
    )
    required = {
        "prepare_workspace",
        "apply_proposal",
        "run_tests",
        "run_backtest",
        "request_review",
        "request_rework",
        "rollback",
        "request_model_proposal",
        "request_acceptance",
    }
    observed = {event["payload"]["action"] for event in command_events}
    pending = sorted(required - observed)
    active = [
        job["job_id"]
        for job in state["jobs"]
        if job["status"] in {"queued", "running"} or (job["status"] == "state_unknown" and not job.get("resolved_at"))
    ]
    complete = (
        state["engineering_result"] == "passed"
        and not active
        and not pending
        and any(item["verdict"] == "pass" and not item["stale"] for item in state["acceptances"])
        and all(item["status"] == "resolved" for item in state["findings"])
    )
    assert_check(
        checks,
        errors,
        "release_not_authorized",
        state["release_authorized"] is False and snapshot["task"].get("release_authorized") is False,
    )
    raw_reports = []
    for kind in ("reviews", "acceptances"):
        for record in state[kind]:
            identifier = record["review_id" if kind == "reviews" else "acceptance_id"]
            try:
                parsed = json.loads(record.get("raw_report", ""))
            except ValueError:
                parsed = None
            exported = {"record": record, "original_json": parsed, "raw_report": record.get("raw_report")}
            report_path = output / kind / (hashlib.sha256(identifier.encode()).hexdigest()[:20] + ".json")
            write_json(report_path, exported)
            raw_reports.append({"kind": kind, "id": identifier, "path": report_path.relative_to(output).as_posix()})
    return {
        "schema": "phoenix_p3_evidence_summary_v1",
        "task_id": state["task_id"],
        "event_seq": snapshot["event_seq"],
        "task_version": snapshot["task"]["version"],
        "engineering_version": state["version"],
        "state": state["state"],
        "engineering_result": state["engineering_result"],
        "research_result": state["research_result"],
        "release_authorized": False,
        "current_delivery_id": state["current_delivery_id"],
        "deliveries": lineage,
        "stages": stages,
        "sessions": list(sessions.values()),
        "conversation_budget": conversation["budget"],
        "findings": state["findings"],
        "reviews": state["reviews"],
        "acceptances": state["acceptances"],
        "raw_reports": raw_reports,
        "oracles": oracles,
        "backup_reconstructions": restorations,
        "artifacts": list(artifacts.values()),
        "all_steps_manual": manual,
        "user_personally_approved_each_step": False,
        "approval_provenance": sample.get("approval_note")
        or "Development agent simulated local_owner under user authorization; no evidence of personal human approval of each record.",
        "operator_identity_authenticated_beyond_local_owner": False,
        "workflow_closed": complete,
        "pending_required_steps": pending,
        "active_or_unknown_jobs": active,
        "assertions": checks,
        "errors": errors,
        "warnings": warnings,
        "successful": complete and not errors,
    }


def export_evidence(project_root=ROOT, *, sample_path=None, data_root=None, output_root=None):
    project_root = Path(project_root).resolve(strict=True)
    sample_path = confined(
        Path(sample_path or project_root / ".model_committee_backups/p3_verification/sample.json"),
        project_root,
        existing=True,
    )
    data_root = confined(
        Path(data_root or project_root / ".model_committee_backups/p3_preview"), project_root, existing=True
    )
    output_root = confined(Path(output_root or project_root / "docs/verification/P3_20261027"), project_root)
    sample = json.loads(sample_path.read_text(encoding="utf-8"))
    store = ReadOnlyEngineeringStore(data_root)
    output_root.mkdir(parents=True, exist_ok=True)
    with store._connection() as connection:
        connection.execute("BEGIN")
        snapshot = capture(store, connection, sample["task_id"])
        name = (
            "export-"
            + dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            + "-"
            + str(snapshot["event_seq"])
            + "-"
            + uuid.uuid4().hex[:6]
        )
        output = confined(output_root / name, project_root)
        output.mkdir()
        source_fingerprint = database_fingerprint(connection)
        backup_path = output / "phoenix.sqlite3"
        with sqlite3.connect(backup_path) as backup:
            connection.backup(backup)
        connection.commit()
    handoff = build_handoff(SimpleNamespace(read_handoff_snapshot=lambda _task_id: snapshot), sample["task_id"])
    write_json(output / "handoff.json", handoff)
    (output / "handoff.md").write_text(handoff["markdown"], encoding="utf-8")
    summary = summarize(snapshot, store, output, sample)
    restored_store = ReadOnlyEngineeringStore(data_root, backup_path)
    with restored_store._connection() as connection:
        connection.execute("BEGIN")
        restored_fingerprint = database_fingerprint(connection)
        restored = capture(restored_store, connection, sample["task_id"])
        integrity = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        foreign_keys = [list(row) for row in connection.execute("PRAGMA foreign_key_check")]
        connection.commit()
    restore_equal = source_fingerprint == restored_fingerprint
    original_lineage = [
        {key: item.get(key) for key in ("delivery_id", "parent_delivery_id", "tree_hash", "delivery_bundle_hash")}
        for item in snapshot["engineering"]["deliveries"]
    ]
    restored_lineage = [
        {key: item.get(key) for key in ("delivery_id", "parent_delivery_id", "tree_hash", "delivery_bundle_hash")}
        for item in restored["engineering"]["deliveries"]
    ]
    assert_check(summary["assertions"], summary["errors"], "sqlite_restore_rows_equal", restore_equal)
    assert_check(
        summary["assertions"],
        summary["errors"],
        "sqlite_integrity",
        integrity == ["ok"] and not foreign_keys,
        {"integrity": integrity, "foreign_key_errors": foreign_keys},
    )
    assert_check(
        summary["assertions"],
        summary["errors"],
        "restored_parent_child_fingerprints",
        original_lineage == restored_lineage,
    )
    summary["sqlite_backup"] = {
        "path": "phoenix.sqlite3",
        "sha256": sha256(backup_path),
        "size_bytes": backup_path.stat().st_size,
        "source_snapshot": source_fingerprint,
        "restored_snapshot": restored_fingerprint,
        "scope": "Complete isolated preview database; filesystem evidence copied and checked separately.",
    }
    summary["handoff"] = {
        "json": "handoff.json",
        "markdown": "handoff.md",
        "snapshot_sha256": handoff["snapshot_sha256"],
    }
    summary["read_only_source"] = True
    summary["model_or_engineering_commands_dispatched"] = False
    summary["successful"] = summary["workflow_closed"] and not summary["errors"]
    summary["output_directory"] = output.relative_to(project_root).as_posix()
    write_json(output / "summary.json", summary)
    write_json(
        output_root / "latest-export.json",
        {
            "task_id": sample["task_id"],
            "event_seq": snapshot["event_seq"],
            "summary": (output / "summary.json").relative_to(project_root).as_posix(),
            "successful": summary["successful"],
            "workflow_closed": summary["workflow_closed"],
        },
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()
    summary = export_evidence(sample_path=args.sample, data_root=args.data_root, output_root=args.output)
    print(
        json.dumps(
            {
                key: summary[key]
                for key in (
                    "task_id",
                    "event_seq",
                    "output_directory",
                    "workflow_closed",
                    "successful",
                    "errors",
                    "pending_required_steps",
                )
            },
            ensure_ascii=False,
        )
    )
    raise SystemExit(1 if args.require_complete and not summary["successful"] else 0)


if __name__ == "__main__":
    main()
