"""Private, consistent local backups and quarantined recovery of collaboration data.

No constructor here opens a writable source database, starts a worker, or calls a
model. Original authoritative JSON is retained. Relocation is an explicit runtime
path mapping, never a rewrite of approved content or historical evidence.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from contextlib import closing
import json
import os
import re
import shutil
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any

from .domain import CollaborationError, canonical_json, content_hash
from .redaction import redact
from .worker_runtime import process_identity, recorded_process_check

SCHEMA = "phoenix_consistent_backup_v1"
MAX_FILES = 50_000
MAX_BYTES = 2_147_483_648
MAX_FILE_BYTES = 268_435_456
HASH = re.compile(r"[0-9a-f]{64}\Z")
_EPHEMERAL = {
    "phoenix.sqlite3", "phoenix.sqlite3-wal", "phoenix.sqlite3-shm",
    "conversation_worker.lock", "engineering_worker.lock",
    "conversation_worker.json", "engineering_worker.json",
    "conversation_worker.log", "engineering_worker.log",
    "recovery_state.json", "recovery_manifest.json", "recovery_verification.json",
}
_CREDENTIAL_NAMES = {"auth.json", "credentials.json", "deepseek_api_key.txt", ".env", ".netrc"}
_ACTIVE = {"claimed", "dispatching", "dispatched", "running", "cancel_requested"}
_UNKNOWN = {"dispatch_unknown", "state_unknown", "needs_confirmation"}


class RecoveryBackupError(CollaborationError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, 409)


def _fail(code: str, message: str):
    raise RecoveryBackupError(code, message)


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _logical(path) -> Path:
    raw = str(path)
    if raw.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + raw[8:])
    return Path(raw[4:]) if raw.startswith("\\\\?\\") else Path(path)


def _io(path) -> Path:
    """Use extended Windows paths for I/O, without changing logical identities.

    Native agents can leave deeply nested cache files in their managed working
    directories. Moving those into a backup must not depend on an OS long-path
    registry setting or silently omit them.
    """
    path = Path(path)
    if os.name != "nt" or str(path).startswith("\\\\?\\"):
        return path
    raw = str(path.absolute())
    return Path("\\\\?\\UNC\\" + raw[2:]) if raw.startswith("\\\\") else Path("\\\\?\\" + raw)


def file_sha256(path: Path) -> str:
    value = hashlib.sha256()
    with _io(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1_048_576), b""):
            value.update(chunk)
    return value.hexdigest()


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _confined(path, allowed_root, *, existing=False) -> Path:
    allowed = _logical(allowed_root).absolute()
    candidate = _logical(path).absolute()
    try:
        candidate.relative_to(allowed)
        current = candidate
        while True:
            if _io(current).exists() or _io(current).is_symlink():
                info = _io(current).lstat()
                if _linked(info):
                    _fail("recovery_linked_path", "恢复路径不能包含符号链接或目录联接。")
                if not stat.S_ISDIR(info.st_mode) and not stat.S_ISREG(info.st_mode):
                    _fail("recovery_special_file", "恢复仅支持普通文件与目录。")
                if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                    _fail("recovery_hardlink", "恢复文件不能是硬链接。")
            if current == allowed:
                break
            if current.parent == current:
                _fail("recovery_outside_root", "恢复路径不在指定项目目录中。")
            current = current.parent
        resolved = _logical(_io(candidate).resolve(strict=existing))
        resolved.relative_to(_logical(_io(allowed).resolve(strict=True)))
        return resolved
    except (OSError, ValueError) as error:
        if isinstance(error, RecoveryBackupError):
            raise
        _fail("recovery_outside_root", "恢复路径不存在或越过指定项目目录。")


def _relative(value: Any) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\0" in value or ":" in value:
        _fail("recovery_invalid_manifest_path", "备份清单包含无效路径。")
    parts = value.split("/")
    if PurePosixPath(value).is_absolute() or any(part in {"", ".", ".."} or part.endswith((".", " ")) for part in parts):
        _fail("recovery_invalid_manifest_path", "备份清单路径不是受管相对路径。")
    reserved = {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
    if any(part.split(".")[0].upper() in reserved for part in parts):
        _fail("recovery_invalid_manifest_path", "备份清单包含系统保留名称。")
    return value


def _descriptor(path: Path) -> dict:
    before = _io(path).lstat()
    if _linked(before) or not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        _fail("recovery_linked_file", "备份不能包含链接或特殊文件。")
    if before.st_size > MAX_FILE_BYTES:
        _fail("recovery_file_too_large", "单个恢复文件超过本地备份上限。")
    result = {"sha256": file_sha256(path), "size_bytes": before.st_size}
    after = _io(path).lstat()
    if _linked(after) or after.st_nlink != 1 or (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        _fail("recovery_source_changed", "备份读取期间源文件发生变化。")
    return result


def _inventory(root: Path, *, managed=False) -> dict[str, dict]:
    result, total = {}, 0
    for parent, directories, names in os.walk(_io(root), followlinks=False):
        parent = _logical(parent)
        for name in directories:
            _confined(Path(parent) / name, root, existing=True)
        for name in sorted(names):
            path = _confined(Path(parent) / name, root, existing=True)
            relative = path.relative_to(root).as_posix()
            if managed and "/" not in relative and (name in _EPHEMERAL or name.startswith(".worker-status-")):
                continue
            if managed and name.casefold() in _CREDENTIAL_NAMES:
                _fail("recovery_credential_file", "受管目录包含凭据文件；请先移入专用凭据存储。")
            _relative(relative)
            descriptor = _descriptor(path)
            total += descriptor["size_bytes"]
            if len(result) >= MAX_FILES or total > MAX_BYTES:
                _fail("recovery_backup_too_large", "备份超过本地文件数或总大小上限。")
            result[relative] = descriptor
    return result


@contextmanager
def _database(path: Path):
    _descriptor(path)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    try:
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def _tables(connection):
    return [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND (name NOT LIKE 'sqlite_%' OR name='sqlite_sequence') ORDER BY name"
    )]


def _json_value(value):
    return {"blob_sha256": hashlib.sha256(value).hexdigest(), "size_bytes": len(value)} if isinstance(value, bytes) else value


def database_fingerprint(connection) -> dict:
    result = {}
    for table in _tables(connection):
        quoted = '"' + table.replace('"', '""') + '"'
        rows = [[_json_value(value) for value in row] for row in connection.execute("SELECT * FROM " + quoted)]
        rows.sort(key=canonical_json)
        result[table] = {"rows": len(rows), "sha256": content_hash(rows)}
    schema = [list(row) for row in connection.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
    )]
    protected = {
        "tables": result, "schema_sha256": content_hash(schema),
        "user_version": connection.execute("PRAGMA user_version").fetchone()[0],
        "application_id": connection.execute("PRAGMA application_id").fetchone()[0],
    }
    return {**protected, "sha256": content_hash(protected)}


def _records(connection, table):
    quoted = '"' + table.replace('"', '""') + '"'
    result = []
    for row in connection.execute("SELECT * FROM " + quoted):
        value = {}
        # sqlite3.Row iterates values, unlike dict; retain its explicit columns.
        for key in tuple(row.keys()):
            item = row[key]
            if key.endswith("_json"):
                try:
                    item = json.loads(item)
                except (TypeError, ValueError):
                    _fail("recovery_invalid_database", "数据库中的结构化记录无法读取。")
            value[key] = _json_value(item)
        result.append(value)
    return result


def _job_state(connection):
    tables = set(_tables(connection))
    queued, active, unknown, processes = [], [], [], []
    for table in ("conversation_jobs", "engineering_jobs"):
        if table not in tables:
            continue
        for row in _records(connection, table):
            record = row.get("data_json", {})
            entry = {"table": table, "job_id": row.get("job_id"), "task_id": row.get("task_id"), "status": row.get("status")}
            if entry["status"] == "queued":
                queued.append(entry)
            elif entry["status"] in _ACTIVE:
                active.append(entry)
            elif entry["status"] in _UNKNOWN and not record.get("resolved_at"):
                unknown.append(entry)
                if isinstance(record.get("process_info"), dict):
                    processes.append(record["process_info"])
                processes.extend(record.get("execution_processes", []))
    if "engineering_leases" in tables:
        for row in _records(connection, "engineering_leases"):
            record = row.get("data_json", {})
            if row.get("state") == "active":
                active.append({"table": "engineering_leases", "job_id": row.get("job_id"), "task_id": row.get("task_id"), "status": "active_lease"})
            if row.get("state") in {"active", "frozen"}:
                processes.extend(record.get("processes", []))
    return {"queued_jobs": queued, "active_jobs": active, "unknown_jobs": unknown, "recorded_processes": processes}


def _assert_quiescent(state, data_root):
    if state["active_jobs"] or state["queued_jobs"]:
        _fail("recovery_not_quiescent", "有正在运行或等待派发的作业，不能创建一致性备份。")
    for process in state["recorded_processes"]:
        observed = process_identity(process.get("pid")) if isinstance(process, dict) else None
        check = recorded_process_check(process, observed)
        if not check["stopped"]:
            _fail("recovery_old_process_unverified", "未知作业的原进程仍存活或无法核实，备份前需核查。")
    for namespace in ("conversation", "engineering"):
        path = data_root / "collaboration_data" / (namespace + "_worker.json")
        if not _io(path).exists():
            continue
        try:
            value = json.loads(_io(_confined(path, data_root, existing=True)).read_text(encoding="utf-8"))
            if value.get("active_job_id"):
                observed = process_identity(value.get("pid"))
                if not recorded_process_check(value, observed)["stopped"]:
                    _fail("recovery_worker_busy", "后台仍持有活动作业或身份无法核实，不能创建一致性备份。")
        except (OSError, ValueError) as error:
            if isinstance(error, RecoveryBackupError):
                raise
            _fail("recovery_worker_unverified", "后台状态文件无法核实。")


def _evidence(connection, inventory):
    required = {}

    def visit(value):
        if isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, dict):
            complete_artifact = {"artifact_id", "kind", "path", "sha256", "size_bytes"} <= value.keys()
            managed_path = isinstance(value.get("path"), str) and value["path"].replace("\\", "/").startswith("collaboration_data/")
            if complete_artifact and not managed_path:
                _fail("recovery_evidence_unsafe", "权威证据引用越过受管数据目录。")
            if {"path", "sha256", "size_bytes"} <= value.keys() and managed_path:
                relative = _relative(value["path"].replace("\\", "/"))
                expected = {"sha256": value["sha256"], "size_bytes": value["size_bytes"]}
                if not HASH.fullmatch(str(expected["sha256"])) or type(expected["size_bytes"]) is not int or inventory.get(relative[len("collaboration_data/"):]) != expected:
                    _fail("recovery_evidence_changed", "数据库引用的受管证据缺失或指纹不符。")
                required[relative] = expected
            for child in value.values():
                visit(child)

    for table in _tables(connection):
        for row in _records(connection, table):
            visit(row)
    return required


def _write_json(path: Path, value):
    _io(path.parent).mkdir(parents=True, exist_ok=True)
    with _io(path).open("x", encoding="utf-8", newline="\n") as target:
        target.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n")


def _copy(source: Path, destination: Path, expected: dict):
    _io(destination.parent).mkdir(parents=True, exist_ok=True)
    with _io(source).open("rb") as input_file, _io(destination).open("xb") as output_file:
        info = os.fstat(input_file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            _fail("recovery_linked_file", "复制的源文件不是独立普通文件。")
        shutil.copyfileobj(input_file, output_file, 1_048_576)
    if _descriptor(destination) != expected:
        _fail("recovery_copy_changed", "复制结果与固定备份清单不一致。")


def create_backup(data_root, output_directory, *, allowed_root, source_root=None, code_root=None) -> dict:
    """Create a new private backup; ``source_root`` is a compatibility alias for code_root."""
    data_root = _confined(data_root, allowed_root, existing=True)
    output = _confined(output_directory, allowed_root)
    managed = _confined(data_root / "collaboration_data", allowed_root, existing=True)
    database = _confined(managed / "phoenix.sqlite3", allowed_root, existing=True)
    if output.exists() or output.is_relative_to(managed) or data_root.is_relative_to(output):
        _fail("recovery_destination_exists", "备份必须使用受管数据目录之外的全新独立目录。")
    # Deterministic refusals leave no output directory, so the same manual
    # request can be retried after its queue/evidence problem is resolved.
    with _database(database) as preflight:
        _assert_quiescent(_job_state(preflight), data_root)
        _evidence(preflight, _inventory(managed, managed=True))
    source_inventory = _inventory(managed, managed=True)
    output.mkdir(parents=True)
    os.chmod(output, 0o700)
    payload = output / "payload" / "collaboration_data"
    payload.mkdir(parents=True)
    mappings = []
    recovery_state = managed / "recovery_state.json"
    if recovery_state.exists():
        try:
            mappings = json.loads(recovery_state.read_text(encoding="utf-8")).get("path_mappings", [])
        except (OSError, ValueError):
            _fail("recovery_state_invalid", "既有恢复映射无法读取。")
    with _database(database) as connection:
        state = _job_state(connection)
        _assert_quiescent(state, data_root)
        fingerprint = database_fingerprint(connection)
        evidence = _evidence(connection, source_inventory)
        snapshot_database = payload / "phoenix.sqlite3"
        with closing(sqlite3.connect(snapshot_database)) as target, target:
            connection.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
        handoff_tables = {
            table: _records(connection, table)
            for table in _tables(connection)
            if table not in {"idempotency", "conversation_runner_events", "sqlite_sequence"}
        }
        event_seq = connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0] if "events" in _tables(connection) else 0
        for relative, descriptor in source_inventory.items():
            _copy(_confined(managed / relative, managed, existing=True), payload / relative, descriptor)
    if source_inventory != _inventory(managed, managed=True):
        _fail("recovery_source_changed", "备份期间受管文件发生变化，请核查后重做备份。")
    with _database(database) as current:
        _assert_quiescent(_job_state(current), data_root)
        if database_fingerprint(current) != fingerprint:
            _fail("recovery_source_changed", "备份期间权威数据库发生变化，请重做备份。")
    with _database(snapshot_database) as copied:
        if database_fingerprint(copied) != fingerprint or [row[0] for row in copied.execute("PRAGMA integrity_check")] != ["ok"] or list(copied.execute("PRAGMA foreign_key_check")):
            _fail("recovery_database_copy_invalid", "数据库恢复副本完整性核对失败。")
    # Runner permission receipts are support files, never credentials or inherited model configuration.
    support_root = code_root or source_root
    if support_root is not None:
        support_root = _confined(support_root, allowed_root, existing=True)
        probes = support_root / "collaboration_data" / "runner_probes"
        if probes.exists() and support_root != data_root:
            probe_inventory = _inventory(_confined(probes, allowed_root, existing=True), managed=True)
            for relative, descriptor in probe_inventory.items():
                _copy(probes / relative, output / "support" / "runner_probes" / relative, descriptor)
            if probe_inventory != _inventory(probes, managed=True):
                _fail("recovery_source_changed", "权限核验材料在备份期间发生变化。")
    handoff = redact({"schema": "phoenix_recovery_handoff_v1", "authoritative": False, "workflow_mode": "manual", "event_seq": event_seq, "unknown_jobs": state["unknown_jobs"], "tables": handoff_tables})
    _write_json(output / "handoff.json", handoff)
    (output / "handoff.md").write_text(
        f"# Phoenix 恢复交接\n\n事件序号：{event_seq}\n\n这是脱敏只读快照，不能导入覆盖权威状态。完整记录见 handoff.json。\n\n"
        "恢复后后台默认停用；先核对进程、批准版本、未决作业和证据，再明确激活。未知作业不自动重派。\n",
        encoding="utf-8",
    )
    manifest = {
        "schema": SCHEMA, "created_at": _now(), "source_root": str(data_root), "code_root": str(support_root) if support_root else None,
        "database_path": "payload/collaboration_data/phoenix.sqlite3", "database_fingerprint": fingerprint,
        "event_seq": event_seq, "unknown_jobs": state["unknown_jobs"], "queued_jobs": state["queued_jobs"],
        "active_jobs": state["active_jobs"], "referenced_evidence": evidence, "prior_path_mappings": mappings,
        "files": _inventory(output), "private_restore_archive": True,
        "handoff_authoritative": False, "workflow_mode": "manual", "workers_enabled_on_restore": False,
    }
    _write_json(output / "manifest.json", manifest)
    pinned = file_sha256(output / "manifest.json")
    verify_backup(output, expected_manifest_sha256=pinned, allowed_root=allowed_root)
    return {"schema": SCHEMA, "backup_directory": str(output), "source_root": str(data_root), "manifest_sha256": pinned, "event_seq": event_seq, "file_count": len(manifest["files"]), "unknown_jobs": state["unknown_jobs"], "complete": True, "workers_enabled": False}


def verify_backup(backup_directory, *, expected_manifest_sha256, allowed_root) -> dict:
    backup = _confined(backup_directory, allowed_root, existing=True)
    manifest_path = _confined(backup / "manifest.json", backup, existing=True)
    if not HASH.fullmatch(str(expected_manifest_sha256)) or file_sha256(manifest_path) != expected_manifest_sha256:
        _fail("recovery_manifest_changed", "备份清单不匹配可信操作回执中的 SHA-256。")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _fail("recovery_manifest_invalid", "备份清单无法读取。")
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if (
        not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA
        or not isinstance(files, dict) or len(files) > MAX_FILES
        or manifest.get("database_path") != "payload/collaboration_data/phoenix.sqlite3"
        or not isinstance(manifest.get("source_root"), str)
        or not isinstance(manifest.get("database_fingerprint"), dict)
        or not isinstance(manifest.get("referenced_evidence"), dict)
        or type(manifest.get("event_seq")) is not int or manifest["event_seq"] < 0
        or any(not isinstance(manifest.get(name), list) for name in ("unknown_jobs", "queued_jobs", "active_jobs", "prior_path_mappings"))
    ):
        _fail("recovery_manifest_invalid", "备份清单格式或版本不受支持。")
    for relative, descriptor in files.items():
        _relative(relative)
        if not isinstance(descriptor, dict) or set(descriptor) != {"sha256", "size_bytes"} or not HASH.fullmatch(str(descriptor.get("sha256"))) or type(descriptor.get("size_bytes")) is not int or not 0 <= descriptor["size_bytes"] <= MAX_FILE_BYTES:
            _fail("recovery_manifest_invalid", "备份文件指纹或大小无效。")
        if not (relative.startswith("payload/collaboration_data/") or relative.startswith("support/runner_probes/") or relative in {"handoff.json", "handoff.md"}):
            _fail("recovery_invalid_manifest_path", "备份包含未登记类型的文件。")
    actual = _inventory(backup)
    actual.pop("manifest.json", None)
    if actual != files:
        _fail("recovery_files_changed", "备份文件缺失、增加或指纹不符。")
    with _database(backup / manifest["database_path"]) as connection:
        if database_fingerprint(connection) != manifest.get("database_fingerprint") or [row[0] for row in connection.execute("PRAGMA integrity_check")] != ["ok"] or list(connection.execute("PRAGMA foreign_key_check")):
            _fail("recovery_database_invalid", "备份数据库内容或完整性不匹配。")
        payload_inventory = {key[len("payload/collaboration_data/"):]: value for key, value in files.items() if key.startswith("payload/collaboration_data/") and key != manifest["database_path"]}
        if _evidence(connection, payload_inventory) != manifest.get("referenced_evidence"):
            _fail("recovery_evidence_changed", "备份证据索引不匹配。")
    return manifest


def _restored_path(relative, target):
    if relative.startswith("payload/"):
        return target / relative[len("payload/"):]
    if relative.startswith("support/runner_probes/"):
        return target / "collaboration_data" / "runner_probes" / relative[len("support/runner_probes/"):]
    return target / ("recovery_" + relative)


def restore_backup(backup_directory, target_root, *, expected_manifest_sha256, allowed_root) -> dict:
    backup = _confined(backup_directory, allowed_root, existing=True)
    target = _confined(target_root, allowed_root)
    if target.exists() or target.is_relative_to(backup) or backup.is_relative_to(target):
        _fail("recovery_restore_destination_exists", "恢复必须使用全新独立目录，不能覆盖现有数据或备份。")
    manifest = verify_backup(backup, expected_manifest_sha256=expected_manifest_sha256, allowed_root=allowed_root)
    _confined(manifest["source_root"], allowed_root)  # A package cannot redirect a recovery mapping outside this project.
    target.mkdir(parents=True)
    os.chmod(target, 0o700)
    for relative, descriptor in manifest["files"].items():
        destination = _restored_path(relative, target)
        _confined(destination, target)
        if destination.exists():
            if _descriptor(destination) != descriptor:
                _fail("recovery_restore_collision", "恢复支持材料与权威副本发生路径冲突。")
            continue
        _copy(_confined(backup / relative, backup, existing=True), destination, descriptor)
    _copy(backup / "manifest.json", target / "collaboration_data" / "recovery_manifest.json", _descriptor(backup / "manifest.json"))
    mappings = [{"source_root": manifest["source_root"], "restored_root": str(target)}]
    for item in manifest.get("prior_path_mappings", []):
        if not isinstance(item, dict) or not isinstance(item.get("source_root"), str):
            _fail("recovery_mapping_invalid", "旧恢复映射无法核实。")
        _confined(item["source_root"], allowed_root)
        if item["source_root"] != manifest["source_root"]:
            mappings.append({"source_root": item["source_root"], "restored_root": str(target)})
    state = {
        "schema": "phoenix_recovery_quarantine_v1", "state": "quarantined", "restored_at": _now(),
        "source_root": manifest["source_root"], "restored_root": str(target), "backup_directory": str(backup),
        "manifest_sha256": expected_manifest_sha256, "workers_enabled": False,
        "path_mapping": mappings[0], "path_mappings": mappings,
        "unknown_jobs": manifest.get("unknown_jobs", []), "manual_activation_required": True,
    }
    _write_json(target / "collaboration_data" / "recovery_state.json", state)
    result = verify_restored(target, expected_manifest_sha256=expected_manifest_sha256, allowed_root=allowed_root)
    return {**state, "complete": result["complete"], "database_fingerprint": result["database_fingerprint"], "event_seq": manifest["event_seq"]}


def verify_restored(restored_root, *, allowed_root, expected_manifest_sha256=None) -> dict:
    target = _confined(restored_root, allowed_root, existing=True)
    state_path = _confined(target / "collaboration_data" / "recovery_state.json", target, existing=True)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _fail("recovery_state_invalid", "恢复隔离状态无法读取。")
    if not isinstance(state, dict):
        _fail("recovery_state_invalid", "恢复隔离状态格式无效。")
    pinned = expected_manifest_sha256 or state.get("manifest_sha256")
    manifest_path = _confined(target / "collaboration_data" / "recovery_manifest.json", target, existing=True)
    if not HASH.fullmatch(str(pinned)) or file_sha256(manifest_path) != pinned or state.get("manifest_sha256") != pinned or state.get("restored_root") != str(target):
        _fail("recovery_manifest_changed", "恢复目录与固定清单不匹配。")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != SCHEMA or state.get("source_root") != manifest.get("source_root"):
        _fail("recovery_state_invalid", "恢复来源与清单不匹配。")
    expected_files = {}
    for relative, descriptor in manifest["files"].items():
        _relative(relative)
        destination = _confined(_restored_path(relative, target), target, existing=True)
        actual_descriptor = _descriptor(destination)
        # A normal Store may switch DELETE to WAL without changing authority rows.
        # The immutable backup still requires byte equality; a recovery is checked
        # against the complete logical SQLite fingerprint below.
        if relative != manifest["database_path"] and actual_descriptor != descriptor:
            _fail("recovery_files_changed", "恢复文件与原始清单不一致。")
        expected_files[destination.relative_to(target).as_posix()] = descriptor
    managed_expected = {
        key[len("collaboration_data/"):]: value for key, value in expected_files.items()
        if key.startswith("collaboration_data/") and key != "collaboration_data/phoenix.sqlite3"
    }
    if _inventory(target / "collaboration_data", managed=True) != managed_expected:
        _fail("recovery_files_changed", "恢复后的受管目录存在额外、缺失或被替换的文件。")
    with _database(target / "collaboration_data" / "phoenix.sqlite3") as connection:
        fingerprint = database_fingerprint(connection)
        jobs = _job_state(connection)
        if fingerprint != manifest["database_fingerprint"] or [row[0] for row in connection.execute("PRAGMA integrity_check")] != ["ok"] or list(connection.execute("PRAGMA foreign_key_check")):
            _fail("recovery_database_invalid", "恢复后的权威记录或数据库完整性不符。")
        evidence = _evidence(connection, {key[len("collaboration_data/"):]: value for key, value in expected_files.items() if key.startswith("collaboration_data/")})
        if evidence != manifest.get("referenced_evidence"):
            _fail("recovery_evidence_changed", "恢复后的证据关联不符。")
    return {"schema": "phoenix_recovery_verification_v1", "complete": True, "source_root": manifest["source_root"], "restored_root": str(target), "state": state["state"], "manifest_sha256": pinned, "database_fingerprint": fingerprint, "event_seq": manifest["event_seq"], "unknown_jobs": jobs["unknown_jobs"], "queued_jobs": jobs["queued_jobs"], "active_jobs": jobs["active_jobs"], "referenced_evidence_count": len(evidence), "workers_enabled": state.get("workers_enabled") is True, "authoritative_json_rewritten": False}
