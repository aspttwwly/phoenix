"""Read-only attachment of the registered 4173 research project and frozen runs.

The old controller remains the execution owner. This adapter has no start/stop,
shell, model, or ownership-transfer implementation. Imported evidence never
establishes Phoenix engineering acceptance.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any

from .domain import CollaborationError, canonical_json, content_hash
from .redaction import redact
from .store import _id, _now

ADAPTER_ID = "inverse_oscillation_4173_v1"
BOARD_URL = "http://127.0.0.1:4173"
DEFAULT_PROJECT = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation")
QUANT_ADAPTER_ID = "quant_stock_architecture_v1"
QUANT_DEFAULT_PROJECT = Path(r"D:\quant_stock")
_OWNER = "legacy_4173"
_QUANT_OWNER = "quant_stock_9950"
_MAX_FILE = 4 * 1024 * 1024
_MAX_TOTAL = 32 * 1024 * 1024
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_RUN = re.compile(r"[0-9a-f]{12}\Z")
_REL_FILES = {
    "registry": "osc_optimizer/research_board_control.json",
    "controller": "osc_optimizer/scripts/research_board_service.py",
    "recorder": "osc_optimizer/scripts/research_board.py",
}
_QUANT_REL_FILES = {
    "cli": "architecture-task.cmd",
    "model": "maintenance/architecture-v1/model.py",
    "store": "maintenance/architecture-v1/task_store.py",
    "atlas": "maintenance/architecture-v1/atlas.py",
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS project_connections(
 connection_id TEXT PRIMARY KEY, project_id TEXT NOT NULL UNIQUE REFERENCES projects(project_id),
 version INTEGER NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS project_run_links(
 link_id TEXT PRIMARY KEY, connection_id TEXT NOT NULL REFERENCES project_connections(connection_id),
 task_id TEXT NOT NULL REFERENCES tasks(task_id), external_run_id TEXT NOT NULL,
 data_json TEXT NOT NULL, UNIQUE(connection_id, task_id, external_run_id));
CREATE TRIGGER IF NOT EXISTS immutable_project_run_links_update BEFORE UPDATE ON project_run_links
 BEGIN SELECT RAISE(ABORT,'immutable project run attachment'); END;
CREATE TRIGGER IF NOT EXISTS immutable_project_run_links_delete BEFORE DELETE ON project_run_links
 BEGIN SELECT RAISE(ABORT,'immutable project run attachment'); END;
"""
_RUN_FIELDS = {
    "id", "taskId", "controlJobId", "stage", "status", "startedAt", "finishedAt", "exitCode",
    "scriptPath", "outputPath", "completedUnits", "totalUnits", "unit", "resultNote", "durationSeconds",
    "currentTaskId", "currentStage", "stageMessage", "fingerprint", "scriptSha256",
}
_JOB_FIELDS = {"id", "taskId", "title", "reason", "scriptPath", "totalUnits", "unit"}


def _error(code: str, message: str, status: int = 409):
    return CollaborationError(code, message, status)


def _relative(value: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or "\x00" in value:
        raise _error("unsafe_project_path", "Research evidence requires a normalized relative path.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise _error("unsafe_project_path", "Research evidence cannot leave its registered directory.")
    if any(re.search(r"(?i)(?:api[_-]?key|password|credential|secret|token|^\.env)", part) for part in path.parts):
        raise _error("credential_path_blocked", "Credential files are not research evidence.")
    return path.as_posix()


def _no_links(root: Path, path: Path) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise _error("unsafe_project_path", "Research evidence is outside the registered root.") from exc
    current = root
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise _error("linked_project_path", "Linked evidence paths require separate investigation.")


def _read_file(root: Path, relative: str, *, limit: int = _MAX_FILE) -> bytes:
    path = root / _relative(relative)
    try:
        _no_links(root, path)
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
            raise _error("unsupported_project_file", "Evidence must be a bounded ordinary file with one link.")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
                raise _error("project_file_changed", "Evidence changed while it was being opened.")
            data = stream.read(limit + 1)
            final = os.fstat(stream.fileno())
        _no_links(root, path)
        after = path.lstat()
        def identity(value):
            return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_nlink)
        if len(data) > limit or identity(before) != identity(final) or identity(before) != identity(after):
            raise _error("project_file_changed", "Evidence changed during capture; no attachment was accepted.")
        return data
    except OSError as exc:
        raise _error("project_file_unavailable", "Registered research evidence is unavailable.") from exc


def _json(data: bytes) -> dict[str, Any]:
    try:
        def invalid_constant(_value):
            raise ValueError("Nonfinite JSON is unsupported.")
        value = json.loads(data.decode("utf-8-sig"), parse_constant=invalid_constant)
    except (UnicodeError, ValueError) as exc:
        raise _error("invalid_project_evidence", "Research evidence must contain valid UTF-8 JSON.") from exc
    if not isinstance(value, dict):
        raise _error("invalid_project_evidence", "Research evidence must be an object.")
    return value


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _projection(value: dict[str, Any], fields: set[str]) -> dict[str, Any]:
    # Explicit allowlists prevent live controller tokens, arguments and nested
    # vendor payloads from entering Phoenix storage or responses.
    return redact({key: item for key, item in value.items() if key in fields and
                   (item is None or isinstance(item, (str, int, float, bool))) and
                   (not isinstance(item, float) or math.isfinite(item))})


def _mkdir(root: Path, directory: Path) -> None:
    """Check each existing parent before creating the next managed directory."""
    relative = directory.relative_to(root)
    _no_links(root, root)
    current = root
    for part in relative.parts:
        current = current / part
        if not current.exists():
            current.mkdir()
        _no_links(root, current)
        if not current.is_dir():
            raise _error("unsafe_project_path", "Evidence storage must use ordinary managed directories.")


def _fetch_state(url: str) -> dict[str, Any]:
    if url != BOARD_URL + "/api/control/state":
        raise _error("invalid_project_endpoint", "Only the registered loopback observation endpoint is supported.")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args, **_kwargs):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with opener.open(request, timeout=4) as response:
            data = response.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise _error("project_response_too_large", "The research observer response exceeded its limit.")
        return _json(data)
    except (OSError, urllib.error.URLError) as exc:
        raise _error("project_observer_offline", "The existing research controller could not be observed.") from exc


class ProjectAdapterService:
    def __init__(self, store, source_root: str | Path, *, catalog=None, fetch_state=None):
        self.store = store
        self.source_root = Path(source_root).resolve()
        self._catalog = (
            {ADAPTER_ID: DEFAULT_PROJECT, QUANT_ADAPTER_ID: QUANT_DEFAULT_PROJECT}
            if catalog is None
            else dict(catalog)
        )
        self._fetch_state = fetch_state or _fetch_state

    @staticmethod
    def _ensure_schema(connection):
        statement = ""
        for line in _SCHEMA.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                connection.execute(statement)
                statement = ""

    @staticmethod
    def _has_table(connection, name):
        return bool(connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())

    def _source(self, adapter_id):
        if not isinstance(adapter_id, str) or adapter_id not in self._catalog:
            raise _error("unknown_project_adapter", "The server has not registered that research project.", 422)
        source = Path(self._catalog[adapter_id]).absolute()
        if not source.is_dir() or source.resolve() != source:
            raise _error("project_source_unavailable", "The registered research project root is unavailable or linked.")
        return source

    def _fingerprint(self, adapter_id):
        source = self._source(adapter_id)
        if adapter_id == QUANT_ADAPTER_ID:
            files = {name: _read_file(source, relative) for name, relative in _QUANT_REL_FILES.items()}
            hashes = {name: _sha(raw) for name, raw in files.items()}
            return {
                "source_root": str(source),
                "registered_hashes": hashes,
                "cli_entry": _QUANT_REL_FILES["cli"],
                "default_task_db": "maintenance/architecture-v1/state/tasks.sqlite3",
                "adapter_kind": "quant_architecture_tasks_v1",
            }
        files = {name: _read_file(source, relative) for name, relative in _REL_FILES.items()}
        registry = _json(files["registry"])
        if not isinstance(registry.get("jobs"), list):
            raise _error("invalid_project_registry", "The research controller registry does not list jobs.")
        hashes = {name: _sha(raw) for name, raw in files.items()}
        version = registry.get("version")
        return {"source_root": str(source), "registered_hashes": hashes,
                "registry_version": redact(version) if isinstance(version, (str, int)) and not isinstance(version, bool) else None,
                "registry_job_count": len(registry["jobs"])}

    def catalog(self):
        result = []
        for adapter_id in self._catalog:
            if adapter_id == QUANT_ADAPTER_ID:
                item = {
                    "adapter_id": adapter_id,
                    "label": "量化架构任务库 · D:\\quant_stock",
                    "board_url": None,
                    "execution_owner": _QUANT_OWNER,
                    "can_execute": False,
                    "ownership_transfer_available": False,
                    "adapter_kind": "quant_architecture_tasks_v1",
                }
            else:
                item = {
                    "adapter_id": adapter_id,
                    "label": "逆向设计策略研发 · 4173",
                    "board_url": BOARD_URL,
                    "execution_owner": _OWNER,
                    "can_execute": False,
                    "ownership_transfer_available": False,
                }
            try:
                item.update(self._fingerprint(adapter_id), available=True, error=None)
            except CollaborationError as exc:
                item.update(available=False, error=exc.code)
            result.append(item)
        return result

    @staticmethod
    def _connection_record(connection, connection_id):
        if not ProjectAdapterService._has_table(connection, "project_connections"):
            raise _error("project_connection_not_found", "The research project connection was not found.", 404)
        row = connection.execute("SELECT data_json FROM project_connections WHERE connection_id=?", (connection_id,)).fetchone()
        if not row:
            raise _error("project_connection_not_found", "The research project connection was not found.", 404)
        return json.loads(row[0])

    def connections(self, project_id=None):
        with self.store._connection() as connection:
            if not self._has_table(connection, "project_connections"):
                if project_id:
                    self.store._read(connection, "projects", project_id)
                return []
            if project_id:
                self.store._read(connection, "projects", project_id)
                rows = connection.execute("SELECT data_json FROM project_connections WHERE project_id=?", (project_id,))
            else:
                rows = connection.execute("SELECT data_json FROM project_connections ORDER BY rowid")
            return [json.loads(row[0]) for row in rows]

    def connect(self, project_id, adapter_id, *, expected_version, actor, idempotency_key):
        def action(connection, actor, key):
            self._ensure_schema(connection)
            project = self.store._read(connection, "projects", project_id)
            self.store._cas(project, expected_version)
            if connection.execute("SELECT 1 FROM project_connections WHERE project_id=?", (project_id,)).fetchone():
                raise _error("project_already_connected", "This Phoenix project already has a registered research source.")
            source = self._fingerprint(adapter_id)
            owner = _QUANT_OWNER if adapter_id == QUANT_ADAPTER_ID else _OWNER
            board_url = None if adapter_id == QUANT_ADAPTER_ID else BOARD_URL
            record = {"connection_id": _id("prjc"), "project_id": project_id, "adapter_id": adapter_id,
                      "version": 1, "created_at": _now(), "updated_at": _now(), "created_by": actor,
                      "board_url": board_url, "execution_owner": owner, "can_execute": False,
                      "ownership_transfer_available": False, "source": source}
            connection.execute("INSERT INTO project_connections VALUES(?,?,?,?)", (
                record["connection_id"], project_id, 1, canonical_json(record)))
            self.store._bump(project)
            self.store._save(connection, "projects", project)
            self.store._event(connection, "project.external_connected", record, actor, key,
                              project_id=project_id, aggregate_type="project", version=project["version"])
            return {"connection": record, "project": self.store._get_project(connection, project_id)}
        return self.store._write("connect_research_project", {"project_id": project_id, "adapter_id": adapter_id,
                                  "expected_version": expected_version}, actor, idempotency_key, action)

    def observe(self, connection_id):
        with self.store._connection() as connection:
            record = self._connection_record(connection, connection_id)
        result = {"connection": record, "jobs": [], "runs": [], "external_runs": [],
                  "live": {"available": False, "status": "unverified", "active_run_count": None, "error": None}}
        try:
            source = self._fingerprint(record["adapter_id"])
            if source != record["source"]:
                raise _error("project_registration_changed", "Registered project files changed; review the connection before using new observations.")
            if record["adapter_id"] == QUANT_ADAPTER_ID:
                result["live"] = {
                    "available": True,
                    "status": "observed",
                    "active_run_count": 0,
                    "observed_at": _now(),
                    "error": None,
                }
                return result
            state = self._fetch_state(BOARD_URL + "/api/control/state")
            if not isinstance(state, dict) or state.get("kind") != "research-board-control-v1":
                raise _error("project_controller_mismatch", "The observation endpoint is not the registered research controller.")
            if state.get("serviceSha256") != source["registered_hashes"]["controller"] or state.get("recorderSha256") != source["registered_hashes"]["recorder"]:
                raise _error("project_controller_changed", "The live controller and registered source fingerprints differ.")
            if not all(isinstance(state.get(name), list) for name in ("jobs", "runs", "externalRuns")):
                raise _error("invalid_project_response", "The research observation lists are missing.")
            result["jobs"] = [{**_projection(row, _JOB_FIELDS), "legacy_can_run": row.get("canRun") is True,
                               "can_execute": False, "execution_owner": _OWNER}
                              for row in state["jobs"] if isinstance(row, dict)]
            result["runs"] = [_projection(row, _RUN_FIELDS) for row in state["runs"] if isinstance(row, dict)]
            result["external_runs"] = [_projection(row, _RUN_FIELDS) for row in state["externalRuns"] if isinstance(row, dict)]
            result["live"] = {"available": state.get("closed") is False and not state.get("error"),
                              "status": "observed" if state.get("closed") is False and not state.get("error") else "unverified",
                              "active_run_count": state.get("activeRunCount") if type(state.get("activeRunCount")) is int else None,
                              "observed_at": redact(state["servedAt"]) if isinstance(state.get("servedAt"), str) else None,
                              "error": "legacy_controller_unavailable" if state.get("error") or state.get("closed") is not False else None}
        except CollaborationError as exc:
            result["live"]["error"] = exc.code
        except (OSError, ValueError, TypeError):
            result["live"]["error"] = "project_observation_failed"
        return result

    def refresh_connection(self, connection_id, *, expected_version, actor, idempotency_key):
        """Manually accept a new source registration; existing captures stay frozen."""
        def action(connection, actor, key):
            record = self._connection_record(connection, connection_id)
            self.store._cas(record, expected_version)
            refreshed = self._fingerprint(record["adapter_id"])
            history = list(record.get("registration_history", []))
            history.append({"version": record["version"], "source": record["source"],
                            "replaced_at": _now(), "replaced_by": actor})
            owner = _QUANT_OWNER if record["adapter_id"] == QUANT_ADAPTER_ID else _OWNER
            record.update(source=refreshed, registration_history=history, version=record["version"] + 1,
                          updated_at=_now(), execution_owner=owner, can_execute=False,
                          ownership_transfer_available=False)
            connection.execute("UPDATE project_connections SET version=?,data_json=? WHERE connection_id=?",
                               (record["version"], canonical_json(record), connection_id))
            self.store._event(connection, "project.external_registration_refreshed", record, actor, key,
                              project_id=record["project_id"], aggregate_type="project_connection",
                              aggregate_id=connection_id, version=record["version"])
            return {"connection": record}
        return self.store._write("refresh_research_connection", {"connection_id": connection_id,
                                  "expected_version": expected_version}, actor, idempotency_key, action)

    def assert_can_execute(self, connection_id):
        with self.store._connection() as connection:
            self._connection_record(connection, connection_id)
        raise _error("external_execution_owner", "The existing 4173 controller owns execution. Phoenix only observes; no second start or takeover is supported.")

    def links(self, task_id):
        with self.store._connection() as connection:
            self.store._read(connection, "tasks", task_id)
            if not self._has_table(connection, "project_run_links"):
                return []
            return [json.loads(row[0]) for row in connection.execute(
                "SELECT data_json FROM project_run_links WHERE task_id=? ORDER BY rowid", (task_id,))]

    def attach_existing_run(self, connection_id, task_id, external_run_id, *, delivery_id=None,
                            expected_version, actor, idempotency_key):
        if not isinstance(external_run_id, str) or not _RUN.fullmatch(external_run_id):
            raise _error("invalid_external_run_id", "Select an existing registered research run ID.", 422)

        def action(connection, actor, key):
            record = self._connection_record(connection, connection_id)
            task = self.store._read(connection, "tasks", task_id)
            self.store._cas(task, expected_version)
            self.store._ensure_open(task)
            if task["project_id"] != record["project_id"]:
                raise _error("cross_project_attachment", "The task does not belong to the connected Phoenix project.")
            if connection.execute("SELECT 1 FROM project_run_links WHERE connection_id=? AND task_id=? AND external_run_id=?",
                                  (connection_id, task_id, external_run_id)).fetchone():
                raise _error("external_run_already_attached", "This run already has an immutable attachment for this task.")
            delivery = self.store._record(connection, "deliveries", delivery_id, task_id) if delivery_id else None
            fingerprint = self._fingerprint(record["adapter_id"])
            if fingerprint != record["source"]:
                raise _error("project_registration_changed", "Review changed project registration before attaching evidence.")
            source = self._source(record["adapter_id"])
            event_relative = f"osc_optimizer/research_board_events/run_{external_run_id}.json"
            event_bytes = _read_file(source, event_relative)
            event = _json(event_bytes)
            registry = _json(_read_file(source, _REL_FILES["registry"]))
            job = next((row for row in registry["jobs"] if isinstance(row, dict) and row.get("id") == event.get("controlJobId")), None)
            if event.get("kind") != "run" or event.get("id") != external_run_id or not job or event.get("taskId") != job.get("taskId"):
                raise _error("unregistered_external_run", "The run identity is not supported by the saved controller registration.")
            if (not event.get("finishedAt") or type(event.get("exitCode")) is not int or
                    event.get("status") in {"运行中", "正在停止", "中断／状态未确认", "running", "state_unknown"}):
                raise _error("external_run_not_terminal", "Only a finished run with an explicit exit code can be attached.")
            output_relative = f"osc_optimizer/outputs/research_board_runs/{external_run_id}"
            expected_output = source / output_relative
            if not isinstance(event.get("outputPath"), str) or Path(event["outputPath"]).absolute() != expected_output:
                raise _error("external_output_mismatch", "The registered run output directory does not match its run ID.")
            if Path(str(event.get("scriptPath", ""))).absolute() != source / _relative(job.get("script")):
                raise _error("external_script_mismatch", "The historical run does not match its registered script.")
            completion_bytes = _read_file(source, output_relative + "/completion.json")
            completion = _json(completion_bytes)
            declared = completion.get("artifacts")
            if not isinstance(declared, dict) or not declared or len(declared) > 100:
                raise _error("missing_external_manifest", "A bounded, nonempty artifact-hash manifest is required.")
            seen = set()
            raw_files = [("source-event.json", event_bytes, event_relative), ("completion.json", completion_bytes, output_relative + "/completion.json")]
            for name, expected in declared.items():
                normalized = _relative(name)
                if normalized.casefold() in seen or normalized == "completion.json" or not isinstance(expected, str) or not _HASH.fullmatch(expected):
                    raise _error("invalid_external_manifest", "Research artifact identities or hashes are invalid.")
                seen.add(normalized.casefold())
                body = _read_file(source, output_relative + "/" + normalized)
                if _sha(body) != expected:
                    raise _error("external_evidence_hash_mismatch", "A declared research artifact hash does not match its saved bytes.")
                raw_files.append((normalized, body, output_relative + "/" + normalized))
            if sum(len(body) for _, body, _ in raw_files) > _MAX_TOTAL:
                raise _error("external_evidence_too_large", "The bounded evidence capture budget was exceeded.")
            link_id = _id("prjl")
            directory = self.store.root / "project_connections" / connection_id / link_id
            _mkdir(self.store.root, directory.parent)
            directory.mkdir(exist_ok=False)
            artifacts = []
            for name, body, relative in raw_files:
                try:
                    decoded = body.decode("utf-8-sig")
                except UnicodeError as exc:
                    raise _error("unsupported_external_evidence", "Only bounded UTF-8 evidence can be attached.") from exc
                clean = canonical_json(_projection(event, _RUN_FIELDS)).encode("utf-8") if name == "source-event.json" else redact(decoded).encode("utf-8")
                destination = directory / name
                _mkdir(self.store.root, destination.parent)
                with destination.open("xb") as output:
                    output.write(clean)
                    output.flush()
                    os.fsync(output.fileno())
                artifacts.append({"path": destination.relative_to(self.store.project_root).as_posix(), "sha256": _sha(clean),
                                  "size_bytes": len(clean), "source_path": relative, "source_sha256": _sha(body),
                                  "redacted_or_projected": clean != body})
            # Detect a changing live artifact before committing its authority link.
            for _, body, relative in raw_files:
                if _sha(_read_file(source, relative)) != _sha(body):
                    raise _error("project_file_changed", "Research evidence changed during capture; preserved partial files are not accepted.")
            link = {"link_id": link_id, "connection_id": connection_id, "project_id": record["project_id"],
                    "task_id": task_id, "external_run_id": external_run_id, "execution_owner": _OWNER,
                    "created_at": _now(), "created_by": actor, "source": fingerprint,
                    "source_event_sha256": _sha(event_bytes), "source_completion_sha256": _sha(completion_bytes),
                    "binding": {"goal_revision_id": task.get("goal_revision_id"), "plan_revision_id": task.get("plan_revision_id"),
                                "goal_hash": self.store._revision(connection, "goal", task["goal_revision_id"])["approved_content_hash"],
                                "plan_hash": self.store._revision(connection, "plan", task["plan_revision_id"])["approved_content_hash"] if task.get("plan_revision_id") else None,
                                "delivery_id": delivery_id, "delivery_bundle_hash": delivery.get("delivery_bundle_hash") if delivery else None},
                    "external_run": _projection(event, _RUN_FIELDS),
                    "external_declaration": _projection(completion, {
                        "status", "profile", "newReturnsGenerated", "newParametersSelected", "holdoutConsumed",
                        "externalCalls", "productionApproved", "financialBenefitStatus", "inputsUnchanged"}),
                    "artifacts": artifacts, "evidence_hashes_verified": True,
                    "input_references_verified": False, "engineering_result": "unverified", "research_result": "external_record",
                    "release_authorized": False, "can_execute": False}
            link["capture_hash"] = content_hash(link)
            with (directory / "capture.json").open("x", encoding="utf-8") as capture:
                capture.write(canonical_json(link) + "\n")
                capture.flush()
                os.fsync(capture.fileno())
            connection.execute("INSERT INTO project_run_links VALUES(?,?,?,?,?)", (
                link_id, connection_id, task_id, external_run_id, canonical_json(link)))
            self.store._bump(task)
            self.store._save(connection, "tasks", task)
            self.store._event(connection, "task.external_run_attached", link, actor, key,
                              project_id=task["project_id"], task_id=task_id, version=task["version"])
            return {"link": link, "task": self.store._get_task(connection, task_id)}
        return self.store._write("attach_existing_research_run", {"connection_id": connection_id, "task_id": task_id,
                                  "external_run_id": external_run_id, "delivery_id": delivery_id,
                                  "expected_version": expected_version}, actor, idempotency_key, action)

    def verify_link(self, link_id):
        with self.store._connection() as connection:
            if not self._has_table(connection, "project_run_links"):
                raise _error("project_link_not_found", "The research attachment was not found.", 404)
            row = connection.execute("SELECT data_json FROM project_run_links WHERE link_id=?", (link_id,)).fetchone()
            if not row:
                raise _error("project_link_not_found", "The research attachment was not found.", 404)
            link = json.loads(row[0])
            task = self.store._read(connection, "tasks", link["task_id"])
            project = self.store._read(connection, "projects", task["project_id"])
            goal = self.store._revision(connection, "goal", link["binding"]["goal_revision_id"])
            plan = self.store._revision(connection, "plan", link["binding"]["plan_revision_id"]) if link["binding"]["plan_revision_id"] else None
        errors = []
        for artifact in link["artifacts"]:
            try:
                raw = _read_file(self.store.project_root, artifact["path"])
                if _sha(raw) != artifact["sha256"] or len(raw) != artifact["size_bytes"]:
                    errors.append("artifact_hash_mismatch")
            except CollaborationError:
                errors.append("artifact_unavailable")
        binding = link["binding"]
        current = (project.get("current_goal_revision_id") == binding["goal_revision_id"] and
                   task.get("goal_revision_id") == binding["goal_revision_id"] and
                   task.get("plan_revision_id") == binding["plan_revision_id"])
        current = (current and goal["decision"] == "approved" and
                   goal["approved_content_hash"] == content_hash(goal["content"]) and
                   goal["approved_content_hash"] == binding.get("goal_hash", goal["approved_content_hash"]) and
                   (plan is None or (plan["decision"] == "approved" and
                    plan["approved_content_hash"] == content_hash(plan["content"]) and
                    plan["approved_content_hash"] == binding.get("plan_hash", plan["approved_content_hash"]))))
        if binding.get("delivery_id"):
            state = self.store.get_engineering(link["task_id"])
            current = current and state.get("current_delivery_id") == binding["delivery_id"]
        return {"link_id": link_id, "artifact_integrity": "verified" if not errors else "failed", "errors": sorted(set(errors)),
                "binding_current": current, "source_rechecked": False, "engineering_result": "unverified",
                "release_authorized": False}
