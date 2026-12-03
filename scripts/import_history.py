"""Manually merge completed local histories from verified backup packages.

No agents are started. Approved JSON and finalized evidence retain their bytes.
Run without --apply to review collisions, resources and record counts first.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.domain import CollaborationError
from collaboration.recovery_backup import (
    _assert_quiescent, _confined, _copy, _database, _descriptor, _evidence,
    _inventory, _io, _job_state, _now, database_fingerprint, file_sha256, verify_backup,
)
from collaboration.worker_runtime import WorkerLock

RESOURCES = frozenset({
    "agent_workspaces", "conversation_evidence", "engineering_evidence",
    "engineering_workspaces", "pilot_isolation_journal", "po", "xp",
})
METADATA = {"conversation_metadata", "engineering_metadata"}
PATHS_FILE = "history_paths.json"


def fail(message):
    raise CollaborationError("history_import_refused", message, 409)


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def tables(connection):
    return dict(connection.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ))


def snapshot(root, package):
    package = _confined(package, root, existing=True)
    manifest = verify_backup(package, expected_manifest_sha256=file_sha256(package / "manifest.json"), allowed_root=root)
    source = _confined(manifest["source_root"], root, existing=True)
    with _database(source / "collaboration_data/phoenix.sqlite3") as current:
        if database_fingerprint(current) != manifest["database_fingerprint"]:
            fail("Source changed after its backup; preserve and back up again.")
        _assert_quiescent(_job_state(current), source)
    return package, manifest, source


def archived(connection, source):
    for row in connection.execute("SELECT data_json FROM tasks"):
        if json.loads(row[0]).get("status") != "completed":
            fail("Only completed task histories can be imported.")
    _assert_quiescent(_job_state(connection), source)


def atomic_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("x", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


def merge_history(project_root, target_root, source_backups, receipt, *, apply=False, target_backup=None):
    root = Path(project_root).resolve()
    target = _confined(target_root, root, existing=True)
    managed = target / "collaboration_data"
    database = managed / "phoenix.sqlite3"
    receipt = _confined(receipt, root)
    if receipt.exists() or receipt.with_suffix(".pending.json").exists():
        fail("Import receipt or pending import exists; verify it before retrying.")
    packages = [snapshot(root, Path(package)) for package in source_backups]
    if not packages or len({source for _, _, source in packages}) != len(packages):
        fail("Choose distinct, existing history sources.")
    if any(source == target for _, _, source in packages):
        fail("A history source cannot be the target.")
    if target_backup:
        _, baseline, baseline_root = snapshot(root, Path(target_backup))
        if baseline_root != target:
            fail("Target backup belongs to a different workspace.")
    else:
        baseline = None

    copies, seen_files, source_info, event_ids, keys = [], {}, [], set(), {}
    with ExitStack() as stack:
        current = stack.enter_context(_database(database))
        _assert_quiescent(_job_state(current), target)
        before = database_fingerprint(current)
        if baseline and baseline["database_fingerprint"] != before:
            fail("Target changed after its backup.")
        schema = tables(current)
        for table in schema:
            info = list(current.execute("PRAGMA table_info(" + quote(table) + ")"))
            pk = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
            unique_keys = [pk] if pk else []
            for index in current.execute("PRAGMA index_list(" + quote(table) + ")"):
                # Partial indexes are enforced by SQLite on their own predicate.
                if index[2] and not index[4]:
                    columns = [row[2] for row in current.execute("PRAGMA index_info(" + quote(index[1]) + ")")]
                    if columns and all(columns) and columns not in unique_keys:
                        unique_keys.append(columns)
            if not unique_keys:
                fail("Every imported table must have an explicit primary key.")
            keys[table] = [(columns, {
                tuple(str(value).casefold() if name == "source_path" else value for name, value in zip(columns, row))
                for row in current.execute("SELECT " + ",".join(map(quote, columns)) + " FROM " + quote(table))
                if all(value is not None for value in row)
            }) for columns in unique_keys]
        event_ids.update(row[0] for row in current.execute("SELECT event_id FROM events"))
        for package, manifest, source in packages:
            connection = stack.enter_context(_database(package / manifest["database_path"]))
            if tables(connection) != schema:
                fail("History and target schemas differ.")
            archived(connection, source)
            counts = {}
            for table in schema:
                rows = list(connection.execute("SELECT * FROM " + quote(table)))
                counts[table] = len(rows)
                if table in METADATA:
                    if set(map(tuple, rows)) != set(map(tuple, current.execute("SELECT * FROM " + quote(table)))):
                        fail("History schema metadata differs.")
                    continue
                for row in rows:
                    if table == "events":
                        if row["event_id"] in event_ids:
                            fail("Event identifier collision; nothing was overwritten.")
                        event_ids.add(row["event_id"])
                    else:
                        for columns, seen in keys[table]:
                            identity = tuple(str(row[column]).casefold() if column == "source_path" else row[column] for column in columns)
                            if any(value is None for value in identity):
                                continue
                            if identity in seen:
                                fail("Record identifier collision in " + table + "; nothing was overwritten.")
                            seen.add(identity)
            files, archive_only = {}, {}
            prefix = "payload/collaboration_data/"
            for name, expected in manifest["files"].items():
                if not name.startswith(prefix):
                    continue
                relative = name[len(prefix):]
                if relative.split("/")[0] not in RESOURCES:
                    continue
                # Old patch-engine backups contain very long nested names. Keep
                # them intact in the pinned package, not in the live workspace.
                if relative.startswith("engineering_workspaces/") and "/.model_committee_backups/" in relative:
                    archive_only[relative] = expected
                    continue
                destination = _confined(managed / relative, managed)
                if len(str(destination).encode("utf-16-le")) // 2 > 180:
                    fail("A live history resource exceeds the 180-character path limit: " + relative)
                if destination.exists() and _descriptor(destination) != expected:
                    fail("History resource conflicts with an existing file: " + relative)
                if relative in seen_files and seen_files[relative] != expected:
                    fail("History sources have different bytes at " + relative)
                seen_files[relative] = expected
                files[relative] = expected
                if not destination.exists():
                    copies.append((package / name, destination, expected))
            required = _evidence(connection, {
                name[len(prefix):]: value for name, value in manifest["files"].items() if name.startswith(prefix)
            })
            if any(path[len("collaboration_data/"):] not in files for path in required):
                fail("An authoritative artifact is outside the supported history resource directories.")
            source_info.append({"source_root": str(source), "backup": str(package),
                                "manifest_sha256": file_sha256(package / "manifest.json"),
                                "task_ids": [row[0] for row in connection.execute("SELECT task_id FROM tasks")],
                                "counts": counts, "resource_files": len(files), "files": files,
                                "archive_only_files": archive_only})

    plan = {"schema": "phoenix_history_import_v1", "target_root": str(target), "created_at": _now(),
            "complete": False, "sources": source_info, "before": before,
            "event_sequences": {}, "automatic_execution": False,
            "nested_event_coordinates": "Original source-local coordinates; use event_sequences to translate. Historical JSON is unchanged.",
            "max_copied_path": max((len(str(path)) for _, path, _ in copies), default=0)}
    if not apply:
        return plan
    locks = []
    try:
        for namespace in ("conversation", "engineering"):
            lock = WorkerLock(target, namespace=namespace)
            if not lock.acquire():
                fail("Stop target workers before importing history.")
            locks.append(lock)
        with _database(database) as check:
            if database_fingerprint(check) != before:
                fail("Target changed while planning the import.")
        receipt.parent.mkdir(parents=True, exist_ok=True)
        pending = receipt.with_suffix(".pending.json")
        atomic_json(pending, {**plan, "phase": "prepared"})
        for source_path, destination, expected in copies:
            if destination.exists():
                if _descriptor(destination) != expected:
                    fail("Resource changed during import.")
            else:
                _copy(source_path, destination, expected)
        paths_file = managed / PATHS_FILE
        aliases = json.loads(paths_file.read_text(encoding="utf-8")) if paths_file.exists() else {
            "schema": "phoenix_history_paths_v1", "path_mappings": [], "read_only_task_ids": []}
        if aliases.get("schema") != "phoenix_history_paths_v1" or not isinstance(aliases.get("path_mappings"), list):
            fail("Existing history path registry is invalid.")
        for info in source_info:
            alias = {"source_root": info["source_root"]}
            if alias not in aliases["path_mappings"]:
                aliases["path_mappings"].append(alias)
            aliases.setdefault("read_only_task_ids", []).extend(
                task for task in info["task_ids"] if task not in aliases.get("read_only_task_ids", [])
            )
        connection = sqlite3.connect(database, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("PRAGMA defer_foreign_keys=ON")
            if database_fingerprint(connection) != before:
                fail("Target changed before acquiring the import transaction.")
            for package, manifest, source in packages:
                with _database(package / manifest["database_path"]) as original:
                    seq_map = {}
                    for row in original.execute("SELECT * FROM events ORDER BY seq"):
                        columns = [name for name in row.keys() if name != "seq"]
                        cursor = connection.execute("INSERT INTO events (" + ",".join(map(quote, columns)) + ") VALUES (" + ",".join("?" for _ in columns) + ")", [row[name] for name in columns])
                        seq_map[str(row["seq"])] = cursor.lastrowid
                    plan["event_sequences"][str(source)] = seq_map
                    for table in schema:
                        if table in METADATA or table == "events":
                            continue
                        for row in original.execute("SELECT * FROM " + quote(table)):
                            values = list(row)
                            if table == "idempotency":
                                position = row.keys().index("result_json")
                                result = json.loads(values[position])
                                if "event_seq" in result and str(result["event_seq"]) in seq_map:
                                    result["event_seq"] = seq_map[str(result["event_seq"])]
                                    values[position] = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                            connection.execute("INSERT INTO " + quote(table) + " VALUES (" + ",".join("?" for _ in values) + ")", values)
            if list(connection.execute("PRAGMA foreign_key_check")) or [row[0] for row in connection.execute("PRAGMA integrity_check")] != ["ok"]:
                fail("Merged database integrity check failed.")
            _assert_quiescent(_job_state(connection), target)
            _evidence(connection, _inventory(managed, managed=True))
            atomic_json(paths_file, aliases)
            connection.commit()
            plan.update(complete=True, after=database_fingerprint(connection))
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        atomic_json(pending, {**plan, "phase": "committed"})
        atomic_json(receipt, plan)
        return plan
    finally:
        for lock in reversed(locks):
            lock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--source-backup", type=Path, action="append", required=True)
    parser.add_argument("--target-backup", type=Path)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = merge_history(ROOT, args.target, args.source_backup, args.receipt, apply=args.apply, target_backup=args.target_backup)
    print(json.dumps({key: result[key] for key in ("target_root", "complete", "max_copied_path", "automatic_execution")}, ensure_ascii=False))
    for source in result["sources"]:
        print(json.dumps({"source_root": source["source_root"], "counts": source["counts"], "resource_files": source["resource_files"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
