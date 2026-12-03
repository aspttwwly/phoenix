"""SQLite authority for P1 manual records. No method starts agents or commands."""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .domain import (
    COMPLETION_KINDS,
    REPORT_KINDS,
    ROLES,
    VERDICTS,
    CollaborationError,
    canonical_json,
    content_hash,
    goal_content,
    payload,
    plan_content,
    redact,
    text,
)

SCHEMA_VERSION = 1
_TABLES = {"projects": "project_id", "tasks": "task_id", "inbox_items": "inbox_id"}
_CHILDREN = {"role_sessions": "session_id", "messages": "message_id", "jobs": "job_id", "runs": "run_id"}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(project_id TEXT PRIMARY KEY, version INTEGER NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(task_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(project_id),
 version INTEGER NOT NULL, data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS tasks_project ON tasks(project_id);
CREATE TABLE IF NOT EXISTS goal_revisions(goal_revision_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL REFERENCES projects(project_id), revision INTEGER NOT NULL,
 content_json TEXT NOT NULL, approved_content_hash TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
 UNIQUE(project_id, revision));
CREATE TABLE IF NOT EXISTS plan_revisions(plan_revision_id TEXT PRIMARY KEY,
 task_id TEXT NOT NULL REFERENCES tasks(task_id), goal_revision_id TEXT NOT NULL REFERENCES goal_revisions(goal_revision_id),
 revision INTEGER NOT NULL, content_json TEXT NOT NULL, approved_content_hash TEXT NOT NULL,
 created_at TEXT NOT NULL, created_by TEXT NOT NULL, UNIQUE(task_id,revision));
CREATE TABLE IF NOT EXISTS approvals(approval_id TEXT PRIMARY KEY, subject_type TEXT NOT NULL,
 revision_id TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
 approved_content_hash TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(subject_type,revision_id));
CREATE TABLE IF NOT EXISTS role_sessions(session_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
 role TEXT NOT NULL, data_json TEXT NOT NULL, UNIQUE(task_id,role));
CREATE TABLE IF NOT EXISTS messages(message_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
 session_id TEXT NOT NULL REFERENCES role_sessions(session_id), data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS manual_reports(report_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
 kind TEXT NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS artifacts(artifact_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
 report_id TEXT NOT NULL REFERENCES manual_reports(report_id), data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(job_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id), data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
 job_id TEXT NOT NULL REFERENCES jobs(job_id), data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbox_items(inbox_id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(project_id),
 version INTEGER NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
 event_type TEXT NOT NULL, created_at TEXT NOT NULL, actor TEXT NOT NULL, project_id TEXT, task_id TEXT,
 aggregate_type TEXT NOT NULL, aggregate_id TEXT NOT NULL, aggregate_version INTEGER NOT NULL,
 idempotency_key TEXT NOT NULL, causation_id TEXT NOT NULL, correlation_id TEXT NOT NULL, payload_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_task ON events(task_id,seq);
CREATE INDEX IF NOT EXISTS events_project ON events(project_id,seq);
CREATE TABLE IF NOT EXISTS idempotency(actor TEXT NOT NULL, idempotency_key TEXT NOT NULL,
 request_hash TEXT NOT NULL, result_json TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(actor,idempotency_key));
CREATE TABLE IF NOT EXISTS legacy_imports(source_path TEXT NOT NULL UNIQUE COLLATE NOCASE,
 task_id TEXT NOT NULL REFERENCES tasks(task_id), source_sha256 TEXT NOT NULL, status TEXT NOT NULL,
 import_id TEXT NOT NULL UNIQUE, imported_at TEXT NOT NULL);
"""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class CollaborationStore:
    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root).resolve()
        self.root = self.project_root / "collaboration_data"
        self.db_path = self.root / "phoenix.sqlite3"
        self.root.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise CollaborationError("unsupported_schema", "Collaboration database schema is not supported.", 500)
            connection.executescript(_SCHEMA)
            for table in ("goal_revisions", "plan_revisions", "approvals", "events", "manual_reports", "artifacts"):
                for operation in ("UPDATE", "DELETE"):
                    connection.execute(
                        f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation.lower()} "
                        f"BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'immutable record'); END"
                    )
            connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA journal_mode=WAL")
        try:
            yield connection
        finally:
            connection.close()

    def _write(self, operation: str, request: dict[str, Any], actor: str, key: str, action: Callable) -> dict[str, Any]:
        from .recovery_guard import assert_workspace_writable

        if operation != "p4.activate_recovery":
            assert_workspace_writable(self.project_root)
        actor = text(actor, "actor", max_length=160)
        key = text(key, "idempotency_key", max_length=160)
        request_hash = content_hash({"operation": operation, "request": request})
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                from .recovery_guard import assert_history_writable

                assert_history_writable(self.project_root, request, connection)
                previous = connection.execute(
                    "SELECT request_hash,result_json FROM idempotency WHERE actor=? AND idempotency_key=?", (actor, key)
                ).fetchone()
                if previous:
                    if previous["request_hash"] != request_hash:
                        raise CollaborationError(
                            "idempotency_conflict", "This idempotency key belongs to a different request.", 409
                        )
                    result = json.loads(previous["result_json"])
                    result["replayed"] = True
                    connection.commit()
                    return result
                data = action(connection, actor, key)
                event_seq = connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
                result = {"data": data, "event_seq": event_seq, "replayed": False}
                connection.execute(
                    "INSERT INTO idempotency VALUES(?,?,?,?,?)",
                    (actor, key, request_hash, canonical_json(result), _now()),
                )
                connection.commit()
                return result
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _read(connection, table: str, identifier: str) -> dict[str, Any]:
        column = _TABLES.get(table) or _CHILDREN.get(table)
        if not column:
            raise RuntimeError("Unsupported record table.")
        row = connection.execute(f"SELECT data_json FROM {table} WHERE {column}=?", (identifier,)).fetchone()
        if not row:
            raise CollaborationError("not_found", "The requested record was not found.", 404)
        return json.loads(row["data_json"])

    @staticmethod
    def _save(connection, table: str, data: dict[str, Any], *, create: bool = False) -> None:
        column = _TABLES[table]
        if create:
            if table == "projects":
                connection.execute(
                    "INSERT INTO projects VALUES(?,?,?)", (data[column], data["version"], canonical_json(data))
                )
            else:
                connection.execute(
                    f"INSERT INTO {table} VALUES(?,?,?,?)",
                    (data[column], data.get("project_id"), data["version"], canonical_json(data)),
                )
        else:
            if table == "inbox_items":
                connection.execute(
                    "UPDATE inbox_items SET project_id=?,version=?,data_json=? WHERE inbox_id=?",
                    (data.get("project_id"), data["version"], canonical_json(data), data[column]),
                )
            else:
                connection.execute(
                    f"UPDATE {table} SET version=?,data_json=? WHERE {column}=?",
                    (data["version"], canonical_json(data), data[column]),
                )

    @staticmethod
    def _cas(data: dict[str, Any], expected_version: Any) -> None:
        if type(expected_version) is not int or expected_version < 1:
            raise CollaborationError("invalid_version", "expected_version must be a positive integer.")
        if data["version"] != expected_version:
            raise CollaborationError(
                "version_conflict",
                "The record changed; refresh it before continuing.",
                409,
                {
                    "expected_version": expected_version,
                    "actual_version": data["version"],
                    "current_version": data["version"],
                },
            )

    @staticmethod
    def _bump(data: dict[str, Any]) -> None:
        data["version"] += 1
        data["updated_at"] = _now()

    @staticmethod
    def _event(
        connection,
        event_type: str,
        data: dict[str, Any],
        actor: str,
        key: str,
        *,
        project_id=None,
        task_id=None,
        aggregate_type="task",
        aggregate_id=None,
        version=1,
    ) -> int:
        cursor = connection.execute(
            "INSERT INTO events(event_id,event_type,created_at,actor,project_id,task_id,aggregate_type,aggregate_id,"
            "aggregate_version,idempotency_key,causation_id,correlation_id,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _id("evt"),
                event_type,
                _now(),
                actor,
                project_id,
                task_id,
                aggregate_type,
                aggregate_id or task_id or project_id,
                version,
                key,
                key,
                task_id or project_id or key,
                canonical_json(redact(data)),
            ),
        )
        return cursor.lastrowid

    @staticmethod
    def _ensure_open(task: dict[str, Any]) -> None:
        if task["status"] == "completed":
            raise CollaborationError("gate_blocked", "This task is archived; create a new task to continue work.", 409)

    @staticmethod
    def _revision(connection, subject_type: str, revision_id: str) -> dict[str, Any]:
        if subject_type not in {"goal", "plan"}:
            raise CollaborationError("invalid_subject", "Revision subject_type must be goal or plan.")
        table, column = (
            ("goal_revisions", "goal_revision_id") if subject_type == "goal" else ("plan_revisions", "plan_revision_id")
        )
        row = connection.execute(f"SELECT * FROM {table} WHERE {column}=?", (revision_id,)).fetchone()
        if not row:
            raise CollaborationError("not_found", "The requested revision was not found.", 404)
        result = dict(row)
        result["content"] = json.loads(result.pop("content_json"))
        approval = connection.execute(
            "SELECT * FROM approvals WHERE subject_type=? AND revision_id=?", (subject_type, revision_id)
        ).fetchone()
        result["decision"] = (
            "pending" if not approval else {"approve": "approved", "reject": "rejected"}[approval["decision"]]
        )
        result["approval"] = dict(approval) if approval else None
        return result

    def _get_project(self, connection, project_id: str) -> dict[str, Any]:
        project = self._read(connection, "projects", project_id)
        rows = connection.execute(
            "SELECT goal_revision_id FROM goal_revisions WHERE project_id=? ORDER BY revision", (project_id,)
        )
        project["goal_revisions"] = [self._revision(connection, "goal", row[0]) for row in rows]
        project["approved_goal"] = next(
            (
                revision
                for revision in project["goal_revisions"]
                if revision["goal_revision_id"] == project["current_goal_revision_id"]
            ),
            None,
        )
        project["execution_available"] = False
        return project

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            return self._get_project(connection, project_id)

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            return [
                self._get_project(connection, row[0])
                for row in connection.execute("SELECT project_id FROM projects ORDER BY rowid")
            ]

    def create_project(self, value: dict[str, Any], *, actor: str, idempotency_key: str) -> dict[str, Any]:
        data = payload(value, {"name", "description"})
        name = text(data.get("name"), "name", max_length=200)
        description = text(data.get("description"), "description", required=False)

        def action(connection, actor, key):
            now = _now()
            project = {
                "project_id": _id("prj"),
                "name": name,
                "description": description,
                "version": 1,
                "current_goal_revision_id": None,
                "created_at": now,
                "updated_at": now,
            }
            self._save(connection, "projects", project, create=True)
            self._event(
                connection,
                "project.created",
                project,
                actor,
                key,
                project_id=project["project_id"],
                aggregate_type="project",
                version=1,
            )
            return {"project": self._get_project(connection, project["project_id"])}

        return self._write("create_project", data, actor, idempotency_key, action)

    def create_goal_revision(
        self, project_id: str, value: dict[str, Any], *, expected_version: int, actor: str, idempotency_key: str
    ) -> dict[str, Any]:
        data = payload(value, {"content"})
        content = goal_content(data.get("content"))

        def action(connection, actor, key):
            project = self._read(connection, "projects", project_id)
            self._cas(project, expected_version)
            revision = connection.execute(
                "SELECT COALESCE(MAX(revision),0)+1 FROM goal_revisions WHERE project_id=?", (project_id,)
            ).fetchone()[0]
            revision_id = _id("goal")
            connection.execute(
                "INSERT INTO goal_revisions VALUES(?,?,?,?,?,?,?)",
                (revision_id, project_id, revision, canonical_json(content), content_hash(content), _now(), actor),
            )
            self._bump(project)
            self._save(connection, "projects", project)
            created = self._revision(connection, "goal", revision_id)
            self._event(
                connection,
                "goal.proposed",
                created,
                actor,
                key,
                project_id=project_id,
                aggregate_type="project",
                version=project["version"],
            )
            return {"project": self._get_project(connection, project_id), "goal_revision": created}

        return self._write(
            "create_goal_revision",
            {"project_id": project_id, "payload": data, "expected_version": expected_version},
            actor,
            idempotency_key,
            action,
        )

    def decide_revision(
        self,
        subject_type: str,
        revision_id: str,
        decision: str,
        *,
        expected_version: int,
        actor: str,
        idempotency_key: str,
        reason: str = "",
    ) -> dict[str, Any]:
        if decision not in {"approve", "reject"}:
            raise CollaborationError("invalid_decision", "Decision must be approve or reject.")
        reason = text(reason, "reason", required=decision == "reject")

        def action(connection, actor, key):
            revision = self._revision(connection, subject_type, revision_id)
            if revision["decision"] != "pending":
                raise CollaborationError("gate_blocked", "This revision already has an immutable decision.", 409)
            if subject_type == "goal":
                owner = self._read(connection, "projects", revision["project_id"])
                project_id, task_id, table = owner["project_id"], None, "projects"
            else:
                owner = self._read(connection, "tasks", revision["task_id"])
                self._ensure_open(owner)
                project_id, task_id, table = owner["project_id"], owner["task_id"], "tasks"
                project = self._read(connection, "projects", project_id)
                if decision == "approve" and (
                    revision["goal_revision_id"] != owner["goal_revision_id"]
                    or project["current_goal_revision_id"] != owner["goal_revision_id"]
                ):
                    raise CollaborationError("gate_blocked", "This plan depends on a superseded goal.", 409)
            self._cas(owner, expected_version)
            approval = {
                "approval_id": _id("approval"),
                "subject_type": subject_type,
                "revision_id": revision_id,
                "decision": decision,
                "approved_content_hash": revision["approved_content_hash"],
                "actor": actor,
                "reason": reason,
                "created_at": _now(),
            }
            connection.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?)", tuple(approval.values()))
            if decision == "approve":
                if subject_type == "goal":
                    owner["current_goal_revision_id"] = revision_id
                    affected = connection.execute(
                        "SELECT task_id FROM tasks WHERE project_id=?", (project_id,)
                    ).fetchall()
                    for row in affected:
                        task = self._read(connection, "tasks", row[0])
                        if task["status"] != "completed" and task["goal_revision_id"] != revision_id:
                            task["blocked_reasons"] = list(dict.fromkeys(task["blocked_reasons"] + ["goal_changed"]))
                            self._bump(task)
                            self._save(connection, "tasks", task)
                            self._event(
                                connection,
                                "task.goal_changed",
                                {"new_goal_revision_id": revision_id},
                                actor,
                                key,
                                project_id=project_id,
                                task_id=task["task_id"],
                                version=task["version"],
                            )
                else:
                    if owner["status"] in {"implementing", "review_pending", "acceptance_pending"}:
                        owner["rework_count"] += 1
                    owner["plan_revision_id"] = revision_id
                    owner["status"] = "ready"
                    owner["blocked_reasons"] = []
            self._bump(owner)
            self._save(connection, table, owner)
            self._event(
                connection,
                f"{subject_type}.{decision}d" if decision == "approve" else f"{subject_type}.rejected",
                approval,
                actor,
                key,
                project_id=project_id,
                task_id=task_id,
                aggregate_type="project" if subject_type == "goal" else "task",
                version=owner["version"],
            )
            result = {
                "approval": approval,
                f"{subject_type}_revision": self._revision(connection, subject_type, revision_id),
            }
            result["project" if subject_type == "goal" else "task"] = (
                self._get_project(connection, project_id)
                if subject_type == "goal"
                else self._get_task(connection, task_id)
            )
            return result

        return self._write(
            "decide_revision",
            {
                "subject_type": subject_type,
                "revision_id": revision_id,
                "decision": decision,
                "reason": reason,
                "expected_version": expected_version,
            },
            actor,
            idempotency_key,
            action,
        )

    def _insert_task(
        self,
        connection,
        project: dict[str, Any],
        title: str,
        description: str,
        *,
        legacy_source: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _now()
        task = {
            "task_id": _id("task"),
            "project_id": project["project_id"],
            "title": title,
            "description": description,
            "version": 1,
            "status": "planning",
            "goal_revision_id": None if legacy_source else project["current_goal_revision_id"],
            "plan_revision_id": None,
            "proposed_plan_revision_id": None,
            "blocked_reasons": ["legacy_unverified"] if legacy_source else [],
            "rework_count": 0,
            "completion_kind": None,
            "engineering_result": "unverified",
            "research_result": "unknown",
            "release_authorized": False,
            "execution_available": False,
            "created_at": now,
            "updated_at": now,
        }
        if legacy_source:
            task["legacy_source"] = legacy_source
        self._save(connection, "tasks", task, create=True)
        return task

    def create_task(
        self, project_id: str, value: dict[str, Any], *, actor: str, idempotency_key: str
    ) -> dict[str, Any]:
        data = payload(value, {"title", "description"})
        title = text(data.get("title"), "title", max_length=240)
        description = text(data.get("description"), "description", required=False)

        def action(connection, actor, key):
            project = self._read(connection, "projects", project_id)
            if not project["current_goal_revision_id"]:
                raise CollaborationError("gate_blocked", "Approve a project goal before creating a task.", 409)
            task = self._insert_task(connection, project, title, description)
            self._event(connection, "task.created", task, actor, key, project_id=project_id, task_id=task["task_id"])
            return {"task": self._get_task(connection, task["task_id"])}

        return self._write("create_task", {"project_id": project_id, "payload": data}, actor, idempotency_key, action)

    def create_plan_revision(
        self, task_id: str, value: dict[str, Any], *, expected_version: int, actor: str, idempotency_key: str
    ) -> dict[str, Any]:
        data = payload(value, {"content"})
        content = plan_content(data.get("content"))

        def action(connection, actor, key):
            task = self._read(connection, "tasks", task_id)
            self._cas(task, expected_version)
            self._ensure_open(task)
            project = self._read(connection, "projects", task["project_id"])
            if not task["goal_revision_id"] or project["current_goal_revision_id"] != task["goal_revision_id"]:
                raise CollaborationError(
                    "gate_blocked", "Adopt the current approved project goal before planning.", 409
                )
            revision = connection.execute(
                "SELECT COALESCE(MAX(revision),0)+1 FROM plan_revisions WHERE task_id=?", (task_id,)
            ).fetchone()[0]
            revision_id = _id("plan")
            approved_hash = content_hash({"goal_revision_id": task["goal_revision_id"], "content": content})
            connection.execute(
                "INSERT INTO plan_revisions VALUES(?,?,?,?,?,?,?,?)",
                (
                    revision_id,
                    task_id,
                    task["goal_revision_id"],
                    revision,
                    canonical_json(content),
                    approved_hash,
                    _now(),
                    actor,
                ),
            )
            task["proposed_plan_revision_id"] = revision_id
            self._bump(task)
            self._save(connection, "tasks", task)
            created = self._revision(connection, "plan", revision_id)
            self._event(
                connection,
                "plan.proposed",
                created,
                actor,
                key,
                project_id=task["project_id"],
                task_id=task_id,
                version=task["version"],
            )
            return {"task": self._get_task(connection, task_id), "plan_revision": created}

        return self._write(
            "create_plan_revision",
            {"task_id": task_id, "payload": data, "expected_version": expected_version},
            actor,
            idempotency_key,
            action,
        )

    @staticmethod
    def _children(connection, table: str, task_id: str) -> list[dict[str, Any]]:
        if table not in _CHILDREN and table not in {"manual_reports", "artifacts"}:
            raise RuntimeError("Unsupported child table.")
        return [
            json.loads(row[0])
            for row in connection.execute(f"SELECT data_json FROM {table} WHERE task_id=? ORDER BY rowid", (task_id,))
        ]

    def _report_views(self, connection, task: dict[str, Any]) -> list[dict[str, Any]]:
        reports = self._children(connection, "manual_reports", task["task_id"])
        project = self._read(connection, "projects", task["project_id"])
        latest: dict[str, str] = {}
        for report in reports:
            if (
                report.get("goal_revision_id") == task["goal_revision_id"]
                and report.get("plan_revision_id") == task["plan_revision_id"]
                and report.get("rework_count") == task["rework_count"]
            ):
                latest[report["kind"]] = report["report_id"]
        for report in reports:
            reasons = []
            if project["current_goal_revision_id"] != task["goal_revision_id"]:
                reasons.append("project_goal_changed")
            if not report.get("goal_revision_id") or not report.get("plan_revision_id"):
                reasons.append("unbound_revision")
            if (
                report.get("goal_revision_id") != task["goal_revision_id"]
                or report.get("plan_revision_id") != task["plan_revision_id"]
            ):
                reasons.append("revision_changed")
            if report.get("rework_count") != task["rework_count"]:
                reasons.append("rework_round_changed")
            expected_kind = {"review": "implementation", "acceptance": "review"}.get(report["kind"])
            if expected_kind and report.get("subject_report_id") != latest.get(expected_kind):
                reasons.append("subject_report_changed")
            if expected_kind and not report.get("subject_report_id"):
                reasons.append("missing_subject_report")
            report["stale"] = bool(reasons)
            report["stale_reasons"] = reasons
            report["artifacts"] = [
                json.loads(row[0])
                for row in connection.execute(
                    "SELECT data_json FROM artifacts WHERE report_id=? ORDER BY rowid", (report["report_id"],)
                )
            ]
        by_id = {report["report_id"]: report for report in reports}
        # Subjects can only reference already recorded reports, so insertion
        # order is a topological order of this immutable dependency graph.
        for report in reports:
            subject = by_id.get(report.get("subject_report_id"))
            if subject and subject["stale"]:
                report["stale"] = True
                if "subject_report_stale" not in report["stale_reasons"]:
                    report["stale_reasons"].append("subject_report_stale")
        return reports

    def _get_task(self, connection, task_id: str) -> dict[str, Any]:
        task = self._read(connection, "tasks", task_id)
        task["goal_revision"] = (
            self._revision(connection, "goal", task["goal_revision_id"]) if task["goal_revision_id"] else None
        )
        task["plan_revision"] = (
            self._revision(connection, "plan", task["plan_revision_id"]) if task["plan_revision_id"] else None
        )
        task["approved_content_hash"] = (
            task["plan_revision"]["approved_content_hash"] if task["plan_revision"] else None
        )
        rows = connection.execute(
            "SELECT plan_revision_id FROM plan_revisions WHERE task_id=? ORDER BY revision", (task_id,)
        )
        task["plan_revisions"] = [self._revision(connection, "plan", row[0]) for row in rows]
        for table, field in (
            ("role_sessions", "sessions"),
            ("messages", "messages"),
            ("jobs", "jobs"),
            ("runs", "runs"),
        ):
            task[field] = self._children(connection, table, task_id)
        task["reports"] = self._report_views(connection, task)
        revision_ids = [revision["plan_revision_id"] for revision in task["plan_revisions"]]
        task["approvals"] = [
            dict(row)
            for row in connection.execute("SELECT * FROM approvals ORDER BY rowid")
            if (row["subject_type"] == "goal" and row["revision_id"] == task["goal_revision_id"])
            or (row["subject_type"] == "plan" and row["revision_id"] in revision_ids)
        ]
        project = self._read(connection, "projects", task["project_id"])
        task["allowed_actions"] = []
        if task["status"] != "completed":
            task["allowed_actions"] = ["archive"]
            if task["goal_revision_id"] != project["current_goal_revision_id"] and project["current_goal_revision_id"]:
                task["allowed_actions"].append("adopt_current_goal")
            elif task["plan_revision_id"]:
                valid_reports = [report for report in task["reports"] if not report["stale"]]
                if task["status"] == "ready":
                    task["allowed_actions"].append("begin_manual_work")
                if task["status"] in {"ready", "implementing"} and any(
                    report["kind"] == "implementation" for report in valid_reports
                ):
                    task["allowed_actions"].append("submit_for_review")
                if task["status"] in {"review_pending", "acceptance_pending"}:
                    task["allowed_actions"].append("request_rework")
                reviews = [report for report in valid_reports if report["kind"] == "review"]
                if (
                    task["status"] == "review_pending"
                    and reviews
                    and reviews[-1]["declared_verdict"] in {"pass", "unverified"}
                ):
                    task["allowed_actions"].append("submit_for_acceptance")
        return task

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            return self._get_task(connection, task_id)

    def list_tasks(self, project_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        from .domain import TASK_STATUSES

        if status is not None and status not in TASK_STATUSES:
            raise CollaborationError("invalid_status", "Task status is not supported.")
        with self._connection() as connection:
            connection.execute("BEGIN")
            if project_id:
                self._read(connection, "projects", project_id)
            query, args = "SELECT task_id FROM tasks", []
            if project_id:
                query += " WHERE project_id=?"
                args.append(project_id)
            summaries = []
            for row in connection.execute(query + " ORDER BY rowid DESC", args).fetchall():
                task = self._get_task(connection, row[0])
                if status and task["status"] != status:
                    continue
                summaries.append(
                    {
                        key: value
                        for key, value in task.items()
                        if key
                        not in {
                            "sessions",
                            "messages",
                            "reports",
                            "jobs",
                            "runs",
                            "approvals",
                            "plan_revisions",
                            "legacy_source",
                        }
                    }
                )
            return summaries

    def _manual_record(
        self, connection, task: dict[str, Any], kind: str, record_id: str, actor: str
    ) -> tuple[dict, dict]:
        now = _now()
        job = {
            "job_id": _id("job"),
            "task_id": task["task_id"],
            "kind": kind,
            "status": "recorded",
            "source_record_id": record_id,
            "origin": "manual_record",
            "executed": False,
            "execution_available": False,
            "created_at": now,
            "created_by": actor,
        }
        run = {
            "run_id": _id("run"),
            "job_id": job["job_id"],
            "task_id": task["task_id"],
            "status": "not_executed",
            "origin": "manual_record",
            "executed": False,
            "goal_revision_id": task["goal_revision_id"],
            "plan_revision_id": task["plan_revision_id"],
            "native_session_id": None,
            "actual_model": None,
            "exit_code": None,
            "usage": None,
            "cost": None,
            "started_at": None,
            "finished_at": None,
            "created_at": now,
        }
        connection.execute("INSERT INTO jobs VALUES(?,?,?)", (job["job_id"], task["task_id"], canonical_json(job)))
        connection.execute(
            "INSERT INTO runs VALUES(?,?,?,?)", (run["run_id"], task["task_id"], job["job_id"], canonical_json(run))
        )
        return job, run

    def add_message(
        self, task_id: str, value: dict[str, Any], *, expected_version: int, actor: str, idempotency_key: str
    ) -> dict[str, Any]:
        data = payload(value, {"role", "text"})
        role = data.get("role")
        if not isinstance(role, str) or role not in ROLES:
            raise CollaborationError("invalid_role", "Message role is not supported.")
        message_text = text(data.get("text"), "text")

        def action(connection, actor, key):
            task = self._read(connection, "tasks", task_id)
            self._cas(task, expected_version)
            self._ensure_open(task)
            row = connection.execute(
                "SELECT data_json FROM role_sessions WHERE task_id=? AND role=?", (task_id, role)
            ).fetchone()
            if row:
                session = json.loads(row[0])
            else:
                session = {
                    "session_id": _id("session"),
                    "task_id": task_id,
                    "role": role,
                    "profile": "manual",
                    "native_session_id": None,
                    "actual_model": None,
                    "machine": None,
                    "working_directory": None,
                    "origin": "manual_record",
                    "executed": False,
                    "created_at": _now(),
                }
                connection.execute(
                    "INSERT INTO role_sessions VALUES(?,?,?,?)",
                    (session["session_id"], task_id, role, canonical_json(session)),
                )
            message = {
                "message_id": _id("message"),
                "task_id": task_id,
                "session_id": session["session_id"],
                "role": role,
                "text": message_text,
                "status": "recorded",
                "delivery_status": "not_dispatched",
                "executed": False,
                "actor": actor,
                "created_at": _now(),
                "goal_revision_id": task["goal_revision_id"],
                "plan_revision_id": task["plan_revision_id"],
            }
            job, run = self._manual_record(connection, task, "message_record", message["message_id"], actor)
            message.update({"job_id": job["job_id"], "run_id": run["run_id"]})
            connection.execute(
                "INSERT INTO messages VALUES(?,?,?,?)",
                (message["message_id"], task_id, session["session_id"], canonical_json(message)),
            )
            self._bump(task)
            self._save(connection, "tasks", task)
            self._event(
                connection,
                "message.recorded",
                {"message": message, "job": job, "run": run},
                actor,
                key,
                project_id=task["project_id"],
                task_id=task_id,
                version=task["version"],
            )
            return {
                "task": self._get_task(connection, task_id),
                "message": message,
                "session": session,
                "job": job,
                "run": run,
            }

        return self._write(
            "add_message",
            {"task_id": task_id, "payload": data, "expected_version": expected_version},
            actor,
            idempotency_key,
            action,
        )

    def import_report(
        self, task_id: str, value: dict[str, Any], *, expected_version: int, actor: str, idempotency_key: str
    ) -> dict[str, Any]:
        data = payload(value, {"kind", "text", "source", "declared_verdict", "subject_report_id", "artifacts"})
        if not isinstance(data.get("kind"), str) or data["kind"] not in REPORT_KINDS:
            raise CollaborationError("invalid_report_kind", "Report kind is not supported.")
        report_text = text(data.get("text"), "text")
        source = text(data.get("source"), "source", required=False, max_length=2048)
        verdict = data.get("declared_verdict", "unverified")
        if not isinstance(verdict, str) or verdict not in VERDICTS:
            raise CollaborationError("invalid_verdict", "Declared report verdict is not supported.")
        artifacts = data.get("artifacts", [])
        if not isinstance(artifacts, list) or len(artifacts) > 100:
            raise CollaborationError("invalid_artifacts", "artifacts must be an array of at most 100 references.")
        clean_artifacts = []
        for item in artifacts:
            item = payload(item, {"label", "reference", "sha256"})
            digest = item.get("sha256")
            if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r"[0-9A-Fa-f]{64}", digest)):
                raise CollaborationError(
                    "invalid_artifact_hash", "Artifact SHA-256 must contain 64 hexadecimal characters."
                )
            clean_artifacts.append(
                {
                    "label": text(item.get("label"), "label", max_length=240),
                    "reference": text(item.get("reference"), "reference", max_length=4096),
                    "sha256": digest.lower() if digest else None,
                }
            )

        def action(connection, actor, key):
            task = self._read(connection, "tasks", task_id)
            self._cas(task, expected_version)
            self._ensure_open(task)
            expected_kind = {"review": "implementation", "acceptance": "review"}.get(data["kind"])
            subject_id = data.get("subject_report_id")
            if subject_id is not None:
                subject_id = text(subject_id, "subject_report_id", max_length=100)
                subject = connection.execute(
                    "SELECT task_id,kind FROM manual_reports WHERE report_id=?", (subject_id,)
                ).fetchone()
                if not subject or subject["task_id"] != task_id or (expected_kind and subject["kind"] != expected_kind):
                    raise CollaborationError(
                        "invalid_report_binding", "Report subject must belong to this task and the appropriate phase."
                    )
            elif expected_kind:
                candidates = [
                    report
                    for report in self._report_views(connection, task)
                    if report["kind"] == expected_kind and not report["stale"]
                ]
                subject_id = candidates[-1]["report_id"] if candidates else None
            report = {
                "report_id": _id("report"),
                "task_id": task_id,
                "kind": data["kind"],
                "text": report_text,
                "source": source,
                "origin": "manual_import",
                "imported_by": actor,
                "created_at": _now(),
                "verification_status": "unverified",
                "executed": False,
                "declared_verdict": verdict,
                "goal_revision_id": task["goal_revision_id"],
                "plan_revision_id": task["plan_revision_id"],
                "rework_count": task["rework_count"],
                "subject_report_id": subject_id,
                "content_hash": content_hash(
                    {"kind": data["kind"], "text": report_text, "source": source, "artifacts": clean_artifacts}
                ),
            }
            job, run = self._manual_record(connection, task, "report_import", report["report_id"], actor)
            report.update({"job_id": job["job_id"], "run_id": run["run_id"]})
            connection.execute(
                "INSERT INTO manual_reports VALUES(?,?,?,?)",
                (report["report_id"], task_id, report["kind"], canonical_json(report)),
            )
            for item in clean_artifacts:
                artifact = {
                    **item,
                    "artifact_id": _id("artifact"),
                    "report_id": report["report_id"],
                    "task_id": task_id,
                    "verification_status": "unverified",
                    "hash_source": "user_claim" if item["sha256"] else "unknown",
                }
                connection.execute(
                    "INSERT INTO artifacts VALUES(?,?,?,?)",
                    (artifact["artifact_id"], task_id, report["report_id"], canonical_json(artifact)),
                )
            self._bump(task)
            self._save(connection, "tasks", task)
            self._event(
                connection,
                "report.imported",
                {"report": report, "artifact_count": len(clean_artifacts), "job": job, "run": run},
                actor,
                key,
                project_id=task["project_id"],
                task_id=task_id,
                version=task["version"],
            )
            view = self._get_task(connection, task_id)
            imported = next(item for item in view["reports"] if item["report_id"] == report["report_id"])
            return {"task": view, "report": imported, "job": job, "run": run}

        return self._write(
            "import_report",
            {"task_id": task_id, "payload": data, "expected_version": expected_version},
            actor,
            idempotency_key,
            action,
        )

    def _active_plan(self, connection, task: dict[str, Any]) -> dict[str, Any]:
        project = self._read(connection, "projects", task["project_id"])
        if not task["goal_revision_id"] or task["goal_revision_id"] != project["current_goal_revision_id"]:
            raise CollaborationError("gate_blocked", "The task must adopt the current approved project goal.", 409)
        goal = self._revision(connection, "goal", task["goal_revision_id"])
        if not task["plan_revision_id"]:
            raise CollaborationError(
                "gate_blocked", "Approve an explicit task plan before recording work transitions.", 409
            )
        plan = self._revision(connection, "plan", task["plan_revision_id"])
        if (
            goal["decision"] != "approved"
            or plan["decision"] != "approved"
            or plan["goal_revision_id"] != goal["goal_revision_id"]
            or goal["approved_content_hash"] != content_hash(goal["content"])
            or plan["approved_content_hash"]
            != content_hash({"goal_revision_id": goal["goal_revision_id"], "content": plan["content"]})
        ):
            raise CollaborationError(
                "gate_blocked", "The current goal or plan approval does not match its immutable content.", 409
            )
        return plan

    def apply_task_action(
        self,
        task_id: str,
        action: str,
        value: dict[str, Any] | None = None,
        *,
        expected_version: int,
        actor: str,
        idempotency_key: str,
        **kwargs,
    ) -> dict[str, Any]:
        # The payload alias supports callers using the documented keyword.
        if "payload" in kwargs:
            if value is not None or len(kwargs) != 1:
                raise CollaborationError("invalid_payload", "Provide one action payload.")
            value = kwargs["payload"]
        elif kwargs:
            raise CollaborationError("unknown_field", "Unsupported action arguments.")
        data = payload({} if value is None else value, {"reason", "completion_kind"})
        reason = text(data.get("reason"), "reason", required=False)
        allowed = {
            "begin_manual_work",
            "submit_for_review",
            "request_rework",
            "submit_for_acceptance",
            "archive",
            "adopt_current_goal",
            "engineering_accept",
        }
        if action not in allowed:
            raise CollaborationError("invalid_action", "This action is not available in the P1 manual workflow.")

        def mutate(connection, actor, key):
            task = self._read(connection, "tasks", task_id)
            self._cas(task, expected_version)
            self._ensure_open(task)
            if action == "engineering_accept":
                raise CollaborationError(
                    "gate_blocked",
                    "P1 manual reports are unverified; engineering acceptance requires trusted execution evidence.",
                    409,
                    {"engineering_result": "unverified", "execution_available": False},
                )
            if action == "adopt_current_goal":
                project = self._read(connection, "projects", task["project_id"])
                if (
                    not project["current_goal_revision_id"]
                    or project["current_goal_revision_id"] == task["goal_revision_id"]
                ):
                    raise CollaborationError("gate_blocked", "There is no newer approved goal to adopt.", 409)
                task["goal_revision_id"] = project["current_goal_revision_id"]
                task["plan_revision_id"] = None
                task["proposed_plan_revision_id"] = None
                task["status"] = "planning"
                task["blocked_reasons"] = []
                task["rework_count"] += 1
            elif action == "archive":
                completion = data.get("completion_kind")
                if completion not in COMPLETION_KINDS:
                    raise CollaborationError(
                        "invalid_completion_kind",
                        "Administrative archive kind must be manual_record, negative_research, or stopped.",
                    )
                reports = self._children(connection, "manual_reports", task_id)
                if completion != "stopped" and not reports:
                    raise CollaborationError(
                        "gate_blocked", "Record the manual result before archiving this task.", 409
                    )
                if completion == "negative_research" and not reason:
                    raise CollaborationError("invalid_field", "Explain the recorded negative research conclusion.")
                task["status"] = "completed"
                task["completion_kind"] = completion
                task["completion_reason"] = reason
                task["completed_at"] = _now()
                task["engineering_result"] = "unverified"
                task["research_result"] = "negative_reported" if completion == "negative_research" else "unknown"
                task["blocked_reasons"] = ["administrative_archive_not_engineering_acceptance"]
            else:
                self._active_plan(connection, task)
                reports = [report for report in self._report_views(connection, task) if not report["stale"]]
                if action == "begin_manual_work":
                    if task["status"] != "ready":
                        raise CollaborationError("gate_blocked", "Manual work can only be recorded from ready.", 409)
                    task["status"] = "implementing"
                    task["blocked_reasons"] = ["manual_work_not_executed_by_phoenix"]
                elif action == "submit_for_review":
                    if task["status"] not in {"ready", "implementing"} or not any(
                        report["kind"] == "implementation" for report in reports
                    ):
                        raise CollaborationError(
                            "gate_blocked", "A current implementation report is required before review.", 409
                        )
                    task["status"] = "review_pending"
                    task["blocked_reasons"] = ["evidence_unverified"]
                elif action == "request_rework":
                    if task["status"] not in {"review_pending", "acceptance_pending"}:
                        raise CollaborationError(
                            "gate_blocked", "Rework must follow review or pending acceptance.", 409
                        )
                    if not reason:
                        raise CollaborationError("invalid_field", "A rework reason is required.")
                    task["status"] = "ready"
                    task["rework_count"] += 1
                    task["blocked_reasons"] = []
                elif action == "submit_for_acceptance":
                    reviews = [report for report in reports if report["kind"] == "review"]
                    if (
                        task["status"] != "review_pending"
                        or not reviews
                        or reviews[-1]["declared_verdict"] not in {"pass", "unverified"}
                    ):
                        raise CollaborationError(
                            "gate_blocked", "Record the current review and resolve rework or decisions first.", 409
                        )
                    task["status"] = "acceptance_pending"
                    task["blocked_reasons"] = ["evidence_unverified"]
            self._bump(task)
            self._save(connection, "tasks", task)
            self._event(
                connection,
                f"task.{action}",
                {
                    "action": action,
                    "reason": reason,
                    "status": task["status"],
                    "completion_kind": task["completion_kind"],
                    "engineering_result": "unverified",
                    "executed": False,
                },
                actor,
                key,
                project_id=task["project_id"],
                task_id=task_id,
                version=task["version"],
            )
            return {"task": self._get_task(connection, task_id)}

        return self._write(
            "apply_task_action",
            {"task_id": task_id, "action": action, "payload": data, "expected_version": expected_version},
            actor,
            idempotency_key,
            mutate,
        )

    def create_inbox_item(self, value: dict[str, Any], *, actor: str, idempotency_key: str) -> dict[str, Any]:
        data = payload(value, {"text", "project_id"})
        idea = text(data.get("text"), "text")
        project_id = data.get("project_id")
        if project_id is not None:
            project_id = text(project_id, "project_id", max_length=100)

        def action(connection, actor, key):
            if project_id:
                self._read(connection, "projects", project_id)
            now = _now()
            item = {
                "inbox_id": _id("idea"),
                "project_id": project_id,
                "text": idea,
                "status": "open",
                "version": 1,
                "promoted_task_id": None,
                "created_at": now,
                "updated_at": now,
                "created_by": actor,
            }
            self._save(connection, "inbox_items", item, create=True)
            self._event(
                connection,
                "inbox.created",
                item,
                actor,
                key,
                project_id=project_id,
                aggregate_type="inbox",
                aggregate_id=item["inbox_id"],
            )
            return {"inbox_item": item}

        return self._write("create_inbox_item", data, actor, idempotency_key, action)

    def list_inbox(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._connection() as connection:
            if project_id:
                self._read(connection, "projects", project_id)
                rows = connection.execute(
                    "SELECT data_json FROM inbox_items WHERE project_id=? ORDER BY rowid DESC", (project_id,)
                )
            else:
                rows = connection.execute("SELECT data_json FROM inbox_items ORDER BY rowid DESC")
            return [json.loads(row[0]) for row in rows]

    def promote_inbox_item(
        self, inbox_id: str, project_id: str, *, expected_version: int, actor: str, idempotency_key: str
    ) -> dict[str, Any]:
        def action(connection, actor, key):
            item = self._read(connection, "inbox_items", inbox_id)
            self._cas(item, expected_version)
            if item["status"] != "open":
                raise CollaborationError("gate_blocked", "This idea has already been promoted.", 409)
            project = self._read(connection, "projects", project_id)
            if not project["current_goal_revision_id"]:
                raise CollaborationError("gate_blocked", "Approve a project goal before promoting an idea.", 409)
            task = self._insert_task(connection, project, item["text"].splitlines()[0][:240], item["text"])
            item["status"], item["project_id"], item["promoted_task_id"] = "promoted", project_id, task["task_id"]
            self._bump(item)
            self._save(connection, "inbox_items", item)
            self._event(
                connection, "task.created_from_inbox", task, actor, key, project_id=project_id, task_id=task["task_id"]
            )
            self._event(
                connection,
                "inbox.promoted",
                item,
                actor,
                key,
                project_id=project_id,
                task_id=task["task_id"],
                aggregate_type="inbox",
                aggregate_id=inbox_id,
                version=item["version"],
            )
            return {"inbox_item": item, "task": self._get_task(connection, task["task_id"])}

        return self._write(
            "promote_inbox_item",
            {"inbox_id": inbox_id, "project_id": project_id, "expected_version": expected_version},
            actor,
            idempotency_key,
            action,
        )

    @staticmethod
    def _events(connection, task_id=None, project_id=None, after_seq=0, limit=100) -> dict[str, Any]:
        conditions, values = ["seq>?"], [after_seq]
        for field, value in (("task_id", task_id), ("project_id", project_id)):
            if value is not None:
                conditions.append(f"{field}=?")
                values.append(value)
        rows = connection.execute(
            "SELECT * FROM events WHERE " + " AND ".join(conditions) + " ORDER BY seq LIMIT ?", [*values, limit]
        )
        events = []
        for row in rows:
            event = dict(row)
            event["payload"] = json.loads(event.pop("payload_json"))
            events.append(event)
        return {"events": events, "next_seq": events[-1]["seq"] if events else after_seq}

    def list_events(
        self, task_id: str | None = None, project_id: str | None = None, after_seq: int = 0, limit: int = 100
    ) -> dict[str, Any]:
        if type(after_seq) is not int or after_seq < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise CollaborationError("invalid_cursor", "Event cursor and limit are invalid.")
        with self._connection() as connection:
            if task_id:
                self._read(connection, "tasks", task_id)
            if project_id:
                self._read(connection, "projects", project_id)
            return self._events(connection, task_id, project_id, after_seq, limit)

    def read_handoff_snapshot(self, task_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            task = self._get_task(connection, task_id)
            project = self._get_project(connection, task["project_id"])
            count = connection.execute("SELECT COUNT(*) FROM events WHERE task_id=?", (task_id,)).fetchone()[0]
            events = self._events(connection, task_id=task_id, limit=max(count, 1))["events"]
            event_seq = connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
            connection.commit()
            return {"task": task, "project": project, "events": events, "event_seq": event_seq}

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            job = self._read(connection, "jobs", job_id)
            job["runs"] = [
                json.loads(row[0])
                for row in connection.execute("SELECT data_json FROM runs WHERE job_id=? ORDER BY rowid", (job_id,))
            ]
            return job

    def import_legacy_task(
        self,
        project_id: str,
        source_path: str,
        source_sha256: str,
        value: dict[str, Any] | None = None,
        *,
        actor: str,
        idempotency_key: str,
        import_id: str | None = None,
        **kwargs,
    ) -> dict[str, Any]:
        if "payload" in kwargs:
            if value is not None or len(kwargs) != 1:
                raise CollaborationError("invalid_payload", "Provide one legacy payload.")
            value = kwargs["payload"]
        elif kwargs:
            raise CollaborationError("unknown_field", "Unsupported legacy arguments.")
        if not isinstance(value, dict):
            raise CollaborationError("invalid_payload", "Legacy payload must be an object.")
        canonical_json(value)
        if not isinstance(source_sha256, str) or not re.fullmatch(r"[0-9A-Fa-f]{64}", source_sha256):
            raise CollaborationError("invalid_source_hash", "A source SHA-256 is required.")
        if not Path(source_path).is_absolute():
            raise CollaborationError("invalid_source_path", "Legacy source path must be absolute.")
        source_path = str(Path(source_path).resolve())
        source_sha256 = source_sha256.lower()
        source_data = redact(value)

        def action(connection, actor, key):
            project = self._read(connection, "projects", project_id)
            previous = connection.execute("SELECT * FROM legacy_imports WHERE source_path=?", (source_path,)).fetchone()
            if previous:
                if (
                    previous["source_sha256"] != source_sha256
                    or self._read(connection, "tasks", previous["task_id"])["project_id"] != project_id
                ):
                    raise CollaborationError(
                        "legacy_source_changed",
                        "This source path was already migrated with different content or ownership.",
                        409,
                    )
                return {
                    "task": self._get_task(connection, previous["task_id"]),
                    "legacy_import": dict(previous),
                    "deduplicated": True,
                }
            identifier = import_id or _id("import")
            identifier = text(identifier, "import_id", max_length=160)
            if connection.execute("SELECT 1 FROM legacy_imports WHERE import_id=?", (identifier,)).fetchone():
                raise CollaborationError("legacy_import_conflict", "This import ID belongs to another source.", 409)
            title = text(
                str(source_data.get("title") or source_data.get("task_id") or "Imported historical task"),
                "title",
                max_length=240,
            )
            provenance = {
                "source_path": source_path,
                "source_sha256": source_sha256,
                "import_id": identifier,
                "verification_status": "unverified",
                "payload": source_data,
            }
            task = self._insert_task(
                connection,
                project,
                title,
                "Imported historical record; approvals and execution are not verified.",
                legacy_source=provenance,
            )
            record = {
                "source_path": source_path,
                "task_id": task["task_id"],
                "source_sha256": source_sha256,
                "status": "authoritative",
                "import_id": identifier,
                "imported_at": _now(),
            }
            connection.execute("INSERT INTO legacy_imports VALUES(?,?,?,?,?,?)", tuple(record.values()))
            self._event(
                connection,
                "legacy.imported",
                {
                    "legacy_import": record,
                    "source_schema": source_data.get("schema_version") or source_data.get("schema"),
                    "verification_status": "unverified",
                    "executed": False,
                },
                actor,
                key,
                project_id=project_id,
                task_id=task["task_id"],
            )
            return {"task": self._get_task(connection, task["task_id"]), "legacy_import": record, "deduplicated": False}

        return self._write(
            "import_legacy_task",
            {
                "project_id": project_id,
                "source_path": source_path,
                "source_sha256": source_sha256,
                "payload": source_data,
                "import_id": import_id,
            },
            actor,
            idempotency_key,
            action,
        )
