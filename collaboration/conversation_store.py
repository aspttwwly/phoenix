"""Persistent P2 discussion queues; addon tables leave the P1 schema untouched."""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .context import build_work_package as make_work_package
from .domain import ROLES, CollaborationError, canonical_json, content_hash, text
from .redaction import redact
from .store import CollaborationStore, _id, _now

_ACTIVE = {"claimed", "dispatching", "dispatched", "running", "cancel_requested"}
_FINAL = {"completed", "failed", "cancelled", "dispatch_unknown", "needs_confirmation", "blocked"}
PREFIX_AFFINITY_TTL_SECONDS = 300.0
_TABLE_IDS = {
    "agent_sessions": "session_id",
    "conversation_messages": "message_id",
    "conversation_jobs": "job_id",
    "conversation_runs": "run_id",
}
_ADDON_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_sessions(session_id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(task_id),
 role TEXT NOT NULL,state TEXT NOT NULL,runner TEXT NOT NULL,native_identity TEXT,data_json TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS conversation_active_role ON agent_sessions(task_id,role) WHERE state='active';
CREATE UNIQUE INDEX IF NOT EXISTS conversation_native_identity ON agent_sessions(runner,native_identity) WHERE native_identity IS NOT NULL;
CREATE TABLE IF NOT EXISTS conversation_messages(message_id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(task_id),
 session_id TEXT NOT NULL REFERENCES agent_sessions(session_id),role TEXT NOT NULL,status TEXT NOT NULL,data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversation_jobs(job_id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(task_id),
 session_id TEXT NOT NULL REFERENCES agent_sessions(session_id),message_id TEXT NOT NULL UNIQUE REFERENCES conversation_messages(message_id),
 status TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 0,data_json TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS conversation_active_turn ON conversation_jobs(session_id) WHERE active=1;
CREATE INDEX IF NOT EXISTS conversation_queued_jobs ON conversation_jobs(status);
CREATE TABLE IF NOT EXISTS conversation_runs(run_id TEXT PRIMARY KEY,job_id TEXT NOT NULL UNIQUE REFERENCES conversation_jobs(job_id),
 task_id TEXT NOT NULL REFERENCES tasks(task_id),session_id TEXT NOT NULL REFERENCES agent_sessions(session_id),
 status TEXT NOT NULL,data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversation_budgets(task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversation_runner_events(job_id TEXT NOT NULL REFERENCES conversation_jobs(job_id),
 event_key TEXT NOT NULL,event_json TEXT NOT NULL,PRIMARY KEY(job_id,event_key));
"""


class ConversationStore(CollaborationStore):
    def __init__(self, project_root: str | Path):
        super().__init__(project_root)
        with self._connection() as connection:
            connection.executescript(_ADDON_SCHEMA)
            row = connection.execute("SELECT value FROM conversation_metadata WHERE key='schema_version'").fetchone()
            if row and row[0] != "1":
                raise CollaborationError(
                    "unsupported_conversation_schema", "Discussion addon schema is unsupported.", 500
                )
            connection.execute("INSERT OR IGNORE INTO conversation_metadata VALUES('schema_version','1')")

    @staticmethod
    def _conv(connection, table: str, identifier: str) -> dict[str, Any]:
        column = _TABLE_IDS[table]
        row = connection.execute(f"SELECT data_json FROM {table} WHERE {column}=?", (identifier,)).fetchone()
        if not row:
            raise CollaborationError("not_found", "Discussion record was not found.", 404)
        return json.loads(row[0])

    @staticmethod
    def _put(connection, table: str, record: dict[str, Any], *, create: bool = False) -> None:
        record = redact(record)
        data = canonical_json(record)
        column = _TABLE_IDS[table]
        if create:
            if table == "agent_sessions":
                connection.execute(
                    "INSERT INTO agent_sessions VALUES(?,?,?,?,?,?,?)",
                    (
                        record[column],
                        record["task_id"],
                        record["role"],
                        record["state"],
                        record["profile_snapshot"]["runner"],
                        None,
                        data,
                    ),
                )
            elif table == "conversation_messages":
                connection.execute(
                    "INSERT INTO conversation_messages VALUES(?,?,?,?,?,?)",
                    (record[column], record["task_id"], record["session_id"], record["role"], record["status"], data),
                )
            elif table == "conversation_jobs":
                connection.execute(
                    "INSERT INTO conversation_jobs VALUES(?,?,?,?,?,?,?)",
                    (
                        record[column],
                        record["task_id"],
                        record["session_id"],
                        record["message_id"],
                        record["status"],
                        int(record.get("active", False)),
                        data,
                    ),
                )
            else:
                connection.execute(
                    "INSERT INTO conversation_runs VALUES(?,?,?,?,?,?)",
                    (record[column], record["job_id"], record["task_id"], record["session_id"], record["status"], data),
                )
        elif table == "agent_sessions":
            connection.execute(
                "UPDATE agent_sessions SET state=?,native_identity=COALESCE(native_identity,?),data_json=? WHERE session_id=?",
                (record["state"], record.get("native_session_id"), data, record[column]),
            )
        elif table == "conversation_messages":
            connection.execute(
                "UPDATE conversation_messages SET status=?,data_json=? WHERE message_id=?",
                (record["status"], data, record[column]),
            )
        elif table == "conversation_jobs":
            connection.execute(
                "UPDATE conversation_jobs SET status=?,active=?,data_json=? WHERE job_id=?",
                (record["status"], int(record.get("active", False)), data, record[column]),
            )
        else:
            connection.execute(
                "UPDATE conversation_runs SET status=?,data_json=? WHERE run_id=?",
                (record["status"], data, record[column]),
            )

    @staticmethod
    def _rows(connection, table: str, task_id: str) -> list[dict[str, Any]]:
        if table not in _TABLE_IDS:
            raise RuntimeError("Unsupported discussion table.")
        return [
            json.loads(row[0])
            for row in connection.execute(f"SELECT data_json FROM {table} WHERE task_id=? ORDER BY rowid", (task_id,))
        ]

    @staticmethod
    def _budget(connection, task_id: str, *, persist: bool = False) -> dict[str, Any]:
        row = connection.execute("SELECT data_json FROM conversation_budgets WHERE task_id=?", (task_id,)).fetchone()
        budget = (
            json.loads(row[0])
            if row
            else {
                "task_id": task_id,
                "max_runs": 20,
                "max_total_seconds": 1200,
                "per_run_seconds": 120,
                "runs_used": 0,
                "seconds_used": 0.0,
                "reserved_seconds": 0.0,
                "version": 1,
                "policy": "claimed_attempts_and_conservative_unknown_reservations",
            }
        )
        if persist and not row:
            connection.execute("INSERT INTO conversation_budgets VALUES(?,?)", (task_id, canonical_json(budget)))
        return budget

    @staticmethod
    def _save_budget(connection, budget: dict[str, Any]) -> None:
        budget["version"] += 1
        connection.execute(
            "UPDATE conversation_budgets SET data_json=? WHERE task_id=?", (canonical_json(budget), budget["task_id"])
        )

    @staticmethod
    def _budget_view(budget: dict[str, Any]) -> dict[str, Any]:
        return {
            **budget,
            "remaining_runs": max(0, budget["max_runs"] - budget["runs_used"]),
            "remaining_seconds": max(
                0.0, round(budget["max_total_seconds"] - budget["seconds_used"] - budget["reserved_seconds"], 6)
            ),
        }

    def _job_view(self, connection, job_id: str) -> dict[str, Any]:
        job = self._conv(connection, "conversation_jobs", job_id)
        job["session"] = self._conv(connection, "agent_sessions", job["session_id"])
        job["message"] = self._conv(connection, "conversation_messages", job["message_id"])
        job["run"] = self._conv(connection, "conversation_runs", job["run_id"]) if job.get("run_id") else None
        return job

    def _conversation(self, connection, task_id: str) -> dict[str, Any]:
        task = self._read(connection, "tasks", task_id)
        return {
            "task_id": task_id,
            "task_version": task["version"],
            "sessions": self._rows(connection, "agent_sessions", task_id),
            "messages": self._rows(connection, "conversation_messages", task_id),
            "jobs": self._rows(connection, "conversation_jobs", task_id),
            "runs": self._rows(connection, "conversation_runs", task_id),
            "budget": self._budget_view(self._budget(connection, task_id)),
            "execution_scope": "discussion_only",
        }

    def get_conversation(self, task_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            return self._conversation(connection, task_id)

    def list_agent_sessions(self, task_id: str) -> list[dict[str, Any]]:
        return self.get_conversation(task_id)["sessions"]

    def get_conversation_job(self, job_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            return self._job_view(connection, job_id)

    def _touch(
        self, connection, task: dict[str, Any], event_type: str, data: dict[str, Any], actor: str, key: str
    ) -> None:
        self._bump(task)
        self._save(connection, "tasks", task)
        self._event(
            connection,
            event_type,
            data,
            actor,
            key,
            project_id=task["project_id"],
            task_id=task["task_id"],
            version=task["version"],
        )

    @staticmethod
    def _profile(snapshot: dict[str, Any], role: str) -> dict[str, Any]:
        required = {"profile_id", "runner", "model", "provider", "roles", "capabilities", "fingerprint"}
        if (
            not isinstance(snapshot, dict)
            or not required <= set(snapshot)
            or set(snapshot) - required - {"label"}
            or redact(snapshot) != snapshot
        ):
            raise CollaborationError("invalid_profile", "Use a credential-free server profile snapshot.")
        for field in ("profile_id", "runner", "model", "provider"):
            text(snapshot[field], field, max_length=240)
        if "label" in snapshot:
            text(snapshot["label"], "label", max_length=240)
        if not isinstance(snapshot["fingerprint"], str) or not re.fullmatch(r"[0-9a-f]{64}", snapshot["fingerprint"]):
            raise CollaborationError("invalid_profile", "A profile fingerprint is required.")
        if not isinstance(snapshot["roles"], list) or role not in snapshot["roles"]:
            raise CollaborationError("role_not_allowed", "This profile cannot serve the requested role.", 409)
        capabilities = snapshot["capabilities"]
        if not isinstance(capabilities, dict) or capabilities.get("read_only") != "supported":
            raise CollaborationError("read_only_unverified", "Discussion requires a verified read-only profile.", 409)
        if any(
            value not in (True, False, None, "supported", "unsupported", "unverified")
            for value in capabilities.values()
        ):
            raise CollaborationError("invalid_profile", "Capability values must be verified states.")
        return json.loads(canonical_json(snapshot))

    def replay_command(
        self, operation: str, request: dict[str, Any], *, actor: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        """Replay a committed command before checking mutable server state.

        A new command still passes through ``_write`` and its transactional
        check. This read helper only prevents a lost HTTP response from turning
        an already committed command into a fresh profile validation attempt.
        """
        actor = text(actor, "actor", max_length=160)
        key = text(idempotency_key, "idempotency_key", max_length=160)
        request_hash = content_hash({"operation": operation, "request": request})
        with self._connection() as connection:
            previous = connection.execute(
                "SELECT request_hash,result_json FROM idempotency WHERE actor=? AND idempotency_key=?", (actor, key)
            ).fetchone()
        if previous is None:
            return None
        if previous["request_hash"] != request_hash:
            raise CollaborationError(
                "idempotency_conflict", "This idempotency key belongs to a different request.", 409
            )
        result = json.loads(previous["result_json"])
        result["replayed"] = True
        return result

    def create_agent_session(
        self,
        task_id: str,
        role: str,
        profile_snapshot: dict[str, Any],
        *,
        expected_version: int,
        actor: str,
        idempotency_key: str,
        replace_session_id: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        if role not in ROLES:
            raise CollaborationError("invalid_role", "Discussion role is unsupported.")
        reason = text(reason, "reason", required=replace_session_id is not None, max_length=4000)
        if not isinstance(profile_snapshot, dict):
            raise CollaborationError("invalid_profile", "Profile snapshot must be an object.")
        profile_id = text(profile_snapshot.get("profile_id"), "profile_id", max_length=240)
        request = {
            "task_id": task_id,
            "role": role,
            "profile_id": profile_id,
            "replace_session_id": replace_session_id,
            "reason": reason,
            "expected_version": expected_version,
        }
        previous = self.replay_command("p2.create_agent_session", request, actor=actor, idempotency_key=idempotency_key)
        if previous is not None:
            return previous
        profile = self._profile(profile_snapshot, role)

        def action(connection, actor, key):
            task = self._read(connection, "tasks", task_id)
            self._cas(task, expected_version)
            self._ensure_open(task)
            existing = connection.execute(
                "SELECT session_id FROM agent_sessions WHERE task_id=? AND role=? AND state='active'", (task_id, role)
            ).fetchone()
            unresolved_session = connection.execute(
                "SELECT session_id FROM agent_sessions WHERE task_id=? AND role=? AND state!='replaced' ORDER BY rowid DESC LIMIT 1",
                (task_id, role),
            ).fetchone()
            previous = None
            if replace_session_id:
                previous = self._conv(connection, "agent_sessions", replace_session_id)
                if previous["task_id"] != task_id or previous["role"] != role or previous["state"] == "replaced":
                    raise CollaborationError(
                        "invalid_replacement", "Replacement must continue the same task and role.", 409
                    )
                if connection.execute(
                    "SELECT 1 FROM conversation_jobs WHERE session_id=? AND active=1", (replace_session_id,)
                ).fetchone():
                    raise CollaborationError(
                        "inflight_unknown",
                        "Resolve and inspect the previous in-flight turn before replacing its session.",
                        409,
                    )
                if existing and existing[0] != replace_session_id:
                    raise CollaborationError("session_exists", "This role already has a different active session.", 409)
                previous["state"] = "replaced"
                previous["updated_at"] = _now()
                self._put(connection, "agent_sessions", previous)
                for row in connection.execute(
                    "SELECT job_id FROM conversation_jobs WHERE session_id=? AND status='queued'", (replace_session_id,)
                ).fetchall():
                    self._hold_job(connection, self._conv(connection, "conversation_jobs", row[0]), "session_replaced")
            elif existing or unresolved_session:
                raise CollaborationError(
                    "session_exists", "Use the existing role session or explicitly replace it.", 409
                )
            now = _now()
            handoff_summary = None
            if previous:
                previous_messages = [
                    item
                    for item in self._rows(connection, "conversation_messages", task_id)
                    if item["session_id"] == previous["session_id"] and item["role"] == "assistant"
                ]
                previous_jobs = [
                    item
                    for item in self._rows(connection, "conversation_jobs", task_id)
                    if item["session_id"] == previous["session_id"] and item["status"] != "completed"
                ]
                handoff_summary = {
                    "source_session_id": previous["session_id"],
                    "origin": "recorded_role_handoff",
                    "source_event_seq": connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0],
                    "results": [
                        {
                            "message_id": item["message_id"],
                            "text_excerpt": item["text"][:1800],
                            "excerpt_truncated": len(item["text"]) > 1800,
                            "verification_status": "unverified",
                        }
                        for item in previous_messages[-2:]
                    ],
                    "unresolved": [
                        {"job_id": item["job_id"], "status": item["status"], "reason": item.get("reason", "")}
                        for item in previous_jobs[-3:]
                    ],
                    "instruction": "Historical results are context, not requests to re-execute.",
                }
            session = {
                "session_id": _id("agent"),
                "task_id": task_id,
                "role": role,
                "profile_id": profile["profile_id"],
                "profile_snapshot": profile,
                "fingerprint": profile["fingerprint"],
                "native_session_id": None,
                "actual_model": None,
                "provider": None,
                "state": "active",
                "replaces_session_id": replace_session_id,
                "handoff_reason": reason,
                "handoff_summary": handoff_summary,
                "handoff_source_event_seq": connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0],
                "created_at": now,
                "updated_at": now,
                "execution_scope": "discussion_only",
            }
            self._put(connection, "agent_sessions", session, create=True)
            self._budget(connection, task_id, persist=True)
            self._touch(connection, task, "conversation.session_created", {"session": session}, actor, key)
            return {"session": session, "conversation": self._conversation(connection, task_id)}

        return self._write(
            "p2.create_agent_session",
            request,
            actor,
            idempotency_key,
            action,
        )

    @staticmethod
    def _binding(task: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
        return {
            "goal_revision_id": task["goal_revision_id"],
            "plan_revision_id": task["plan_revision_id"],
            "task_status": task["status"],
            "profile_fingerprint": session["fingerprint"],
        }

    def enqueue_message(
        self,
        task_id: str,
        session_id: str,
        message_text: str,
        *,
        expected_version: int,
        actor: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        body = text(message_text, "text", max_length=200_000)

        def action(connection, actor, key):
            task = self._read(connection, "tasks", task_id)
            self._cas(task, expected_version)
            self._ensure_open(task)
            session = self._conv(connection, "agent_sessions", session_id)
            if session["task_id"] != task_id or session["state"] != "active":
                raise CollaborationError(
                    "session_blocked", "Use an active discussion session belonging to this task.", 409
                )
            project = self._read(connection, "projects", task["project_id"])
            if task["goal_revision_id"] != project["current_goal_revision_id"]:
                raise CollaborationError(
                    "goal_changed", "Adopt the current approved goal before sending new discussion input.", 409
                )
            now, job_id, message_id = _now(), _id("cjob"), _id("cmsg")
            binding = self._binding(task, session)
            message = {
                "message_id": message_id,
                "task_id": task_id,
                "session_id": session_id,
                "role": "user",
                "target_role": session["role"],
                "text": body,
                "status": "queued",
                "delivery_status": "queued",
                "job_id": job_id,
                "run_id": None,
                "binding": binding,
                "actor": actor,
                "created_at": now,
                "updated_at": now,
            }
            job = {
                "job_id": job_id,
                "task_id": task_id,
                "session_id": session_id,
                "message_id": message_id,
                "run_id": None,
                "status": "queued",
                "reason": "",
                "active": False,
                "worker_id": None,
                "process_info": None,
                "executed": False,
                "reserved_seconds": 0.0,
                "timeout_seconds": None,
                "binding": binding,
                "created_at": now,
                "updated_at": now,
                "execution_scope": "discussion_only",
                "work_package": None,
            }
            self._put(connection, "conversation_messages", message, create=True)
            self._put(connection, "conversation_jobs", job, create=True)
            self._touch(connection, task, "conversation.message_queued", {"message": message, "job": job}, actor, key)
            return {
                "message": message,
                "job": self._job_view(connection, job_id),
                "conversation": self._conversation(connection, task_id),
            }

        return self._write(
            "p2.enqueue_message",
            {"task_id": task_id, "session_id": session_id, "text": body, "expected_version": expected_version},
            actor,
            idempotency_key,
            action,
        )

    def _hold_job(self, connection, job: dict[str, Any], reason: str, *, status: str = "needs_confirmation") -> None:
        job.update({"status": status, "active": False, "reason": reason, "updated_at": _now()})
        message = self._conv(connection, "conversation_messages", job["message_id"])
        message.update({"status": status, "delivery_status": status, "updated_at": _now()})
        self._put(connection, "conversation_jobs", job)
        self._put(connection, "conversation_messages", message)

    def _binding_problem(self, connection, job: dict[str, Any], task: dict[str, Any], session: dict[str, Any]) -> str:
        project = self._read(connection, "projects", task["project_id"])
        if task["status"] == "completed":
            return "task_archived"
        if session["state"] != "active":
            return "session_not_active"
        if task["goal_revision_id"] != project["current_goal_revision_id"]:
            return "project_goal_changed"
        if job["binding"] != self._binding(task, session):
            return "discussion_binding_changed"
        return ""

    def _worker_write(self, action: Callable) -> Any:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                result = action(connection)
                connection.commit()
                return result
            except Exception:
                connection.rollback()
                raise

    def _order_queued_by_prefix_affinity(self, connection, queued_rows: list[tuple[Any, ...]]) -> list[str]:
        """Prefer ready jobs sharing a recently warm (session / task / profile) KV prefix within TTL.

        Strictly preserves FIFO ordering within the same session and within each affinity tier.
        """
        if len(queued_rows) <= 1:
            return [row[0] for row in queued_rows]
        recent = connection.execute(
            "SELECT session_id, task_id, data_json FROM conversation_jobs WHERE status='completed' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        if not recent:
            return [row[0] for row in queued_rows]
        hot_session_id, hot_task_id, raw_recent = recent[0], recent[1], recent[2]
        try:
            recent_data = json.loads(raw_recent)
            ts_str = recent_data.get("finished_at") or recent_data.get("updated_at")
            if not ts_str:
                return [row[0] for row in queued_rows]
            ts = dt.datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
            age = (dt.datetime.now(dt.timezone.utc) - ts).total_seconds()
            if age < -5.0 or age > PREFIX_AFFINITY_TTL_SECONDS:
                return [row[0] for row in queued_rows]
        except (ValueError, TypeError):
            return [row[0] for row in queued_rows]

        def _session_profile_id(sid: str) -> str:
            row = connection.execute("SELECT data_json FROM agent_sessions WHERE session_id=?", (sid,)).fetchone()
            if not row:
                return ""
            try:
                return str(json.loads(row[0]).get("profile_id") or "")
            except (ValueError, TypeError):
                return ""

        hot_profile_id = _session_profile_id(hot_session_id)
        profile_cache: dict[str, str] = {hot_session_id: hot_profile_id}
        ranked: list[tuple[int, int, str]] = []
        for idx, (job_id, sess_id, task_id) in enumerate(queued_rows):
            if sess_id not in profile_cache:
                profile_cache[sess_id] = _session_profile_id(sess_id)
            prof_id = profile_cache[sess_id]
            if sess_id == hot_session_id:
                tier = 0
            elif hot_profile_id and prof_id == hot_profile_id and task_id == hot_task_id:
                tier = 1
            elif hot_profile_id and prof_id == hot_profile_id:
                tier = 2
            else:
                tier = 3
            ranked.append((tier, idx, job_id))
        ranked.sort(key=lambda item: (item[0], item[1]))
        return [job_id for _, _, job_id in ranked]

    def claim_next(self, worker_id: str, process_info: dict[str, Any] | None = None) -> dict[str, Any] | None:
        from .recovery_guard import assert_workspace_writable

        assert_workspace_writable(self.project_root)
        worker_id = text(worker_id, "worker_id", max_length=160)
        info = redact(process_info) if process_info is not None else None
        canonical_json(info)

        def action(connection):
            queued_rows = connection.execute(
                "SELECT job_id, session_id, task_id FROM conversation_jobs WHERE status='queued' ORDER BY rowid"
            ).fetchall()
            ordered_job_ids = self._order_queued_by_prefix_affinity(connection, queued_rows)
            for job_id in ordered_job_ids:
                job = self._conv(connection, "conversation_jobs", job_id)
                session = self._conv(connection, "agent_sessions", job["session_id"])
                if connection.execute(
                    "SELECT 1 FROM conversation_jobs WHERE session_id=? AND active=1", (job["session_id"],)
                ).fetchone():
                    continue
                task = self._read(connection, "tasks", job["task_id"])
                problem = self._binding_problem(connection, job, task, session)
                budget = self._budget(connection, task["task_id"], persist=True)
                remaining = self._budget_view(budget)
                if not problem and (remaining["remaining_runs"] <= 0 or remaining["remaining_seconds"] < 1):
                    problem = "discussion_budget_exhausted"
                if problem:
                    self._hold_job(
                        connection,
                        job,
                        problem,
                        status="blocked" if problem == "discussion_budget_exhausted" else "needs_confirmation",
                    )
                    self._touch(
                        connection,
                        task,
                        "conversation.dispatch_blocked",
                        {"job_id": job["job_id"], "reason": problem},
                        f"worker:{worker_id}",
                        _id("dispatch_check"),
                    )
                    continue
                reserve = math.floor(min(float(budget["per_run_seconds"]), remaining["remaining_seconds"]))
                budget["runs_used"] += 1
                budget["reserved_seconds"] = round(budget["reserved_seconds"] + reserve, 6)
                self._save_budget(connection, budget)
                run_id, now = _id("crun"), _now()
                job.update(
                    {
                        "run_id": run_id,
                        "status": "claimed",
                        "active": True,
                        "worker_id": worker_id,
                        "process_info": info,
                        "reserved_seconds": reserve,
                        "timeout_seconds": reserve,
                        "claimed_at": now,
                        "updated_at": now,
                    }
                )
                run = {
                    "run_id": run_id,
                    "job_id": job["job_id"],
                    "task_id": job["task_id"],
                    "session_id": job["session_id"],
                    "status": "claimed",
                    "version": 1,
                    "worker_id": worker_id,
                    "process_info": info,
                    "reserved_seconds": reserve,
                    "elapsed_seconds": None,
                    "executed": False,
                    "dispatched_at": None,
                    "finished_at": None,
                    "native_session_id": session["native_session_id"],
                    "actual_model": None,
                    "provider": None,
                    "usage": None,
                    "exit_code": None,
                    "error": "",
                    "text": "",
                    "created_at": now,
                }
                message = self._conv(connection, "conversation_messages", job["message_id"])
                message["run_id"] = run_id
                self._put(connection, "conversation_messages", message)
                self._put(connection, "conversation_jobs", job)
                self._put(connection, "conversation_runs", run, create=True)
                self._touch(
                    connection,
                    task,
                    "conversation.job_claimed",
                    {"job_id": job["job_id"], "run_id": run_id, "reserved_seconds": reserve},
                    f"worker:{worker_id}",
                    _id("claim"),
                )
                return self._job_view(connection, job["job_id"])
            return None

        return self._worker_write(action)

    def cancel_job(
        self, job_id: str, *, expected_version: int, actor: str, idempotency_key: str, reason: str = ""
    ) -> dict[str, Any]:
        reason = text(reason, "reason", required=False, max_length=4000)

        def action(connection, actor, key):
            job = self._conv(connection, "conversation_jobs", job_id)
            task = self._read(connection, "tasks", job["task_id"])
            self._cas(task, expected_version)
            if job["status"] == "queued":
                self._hold_job(connection, job, reason or "Cancelled before dispatch.", status="cancelled")
            elif job["status"] in _ACTIVE:
                job.update(
                    {
                        "status": "cancel_requested",
                        "reason": reason or "Cancellation requested; termination is not yet confirmed.",
                        "updated_at": _now(),
                    }
                )
                self._put(connection, "conversation_jobs", job)
            else:
                raise CollaborationError("job_not_cancellable", "This job is not queued or in flight.", 409)
            self._touch(
                connection,
                task,
                "conversation.cancel_requested",
                {"job_id": job_id, "status": job["status"], "reason": job["reason"]},
                actor,
                key,
            )
            return {
                "job": self._job_view(connection, job_id),
                "conversation": self._conversation(connection, task["task_id"]),
            }

        return self._write(
            "p2.cancel_job",
            {"job_id": job_id, "expected_version": expected_version, "reason": reason},
            actor,
            idempotency_key,
            action,
        )

    def _release_known_reservation(self, connection, job: dict[str, Any], elapsed_seconds: float) -> None:
        budget = self._budget(connection, job["task_id"], persist=True)
        budget["reserved_seconds"] = max(0.0, round(budget["reserved_seconds"] - float(job["reserved_seconds"]), 6))
        budget["seconds_used"] = round(budget["seconds_used"] + elapsed_seconds, 6)
        self._save_budget(connection, budget)
        job["reserved_seconds"] = 0.0

    def mark_dispatched(self, job_id: str, process_info: dict[str, Any] | None = None) -> dict[str, Any]:
        info = redact(process_info) if process_info is not None else None
        canonical_json(info)

        def action(connection):
            job = self._conv(connection, "conversation_jobs", job_id)
            if job["status"] in {"dispatching", "dispatched", "running"}:
                return self._job_view(connection, job_id)
            if job["status"] == "cancel_requested":
                return self._job_view(connection, job_id)
            if job["status"] != "claimed":
                raise CollaborationError(
                    "invalid_dispatch_state", "Only a claimed discussion job may be dispatched.", 409
                )
            task = self._read(connection, "tasks", job["task_id"])
            session = self._conv(connection, "agent_sessions", job["session_id"])
            problem = self._binding_problem(connection, job, task, session)
            run = self._conv(connection, "conversation_runs", job["run_id"])
            if problem:
                self._release_known_reservation(connection, job, 0.0)
                self._hold_job(connection, job, problem)
                run.update(
                    {
                        "status": "needs_confirmation",
                        "finished_at": _now(),
                        "elapsed_seconds": 0.0,
                        "executed": False,
                        "version": run["version"] + 1,
                    }
                )
                self._put(connection, "conversation_runs", run)
                self._touch(
                    connection,
                    task,
                    "conversation.dispatch_blocked",
                    {"job_id": job_id, "reason": problem},
                    f"worker:{job['worker_id']}",
                    _id("blocked"),
                )
                return self._job_view(connection, job_id)
            now = _now()
            job.update(
                {
                    "status": "dispatching",
                    "executed": None,
                    "process_info": info or job.get("process_info"),
                    "updated_at": now,
                }
            )
            run.update(
                {
                    "status": "dispatching",
                    "executed": None,
                    "dispatched_at": now,
                    "process_info": info or run.get("process_info"),
                    "version": run["version"] + 1,
                }
            )
            message = self._conv(connection, "conversation_messages", job["message_id"])
            message.update({"status": "dispatching", "delivery_status": "dispatch_intent", "updated_at": now})
            self._put(connection, "conversation_jobs", job)
            self._put(connection, "conversation_runs", run)
            self._put(connection, "conversation_messages", message)
            self._touch(
                connection,
                task,
                "conversation.dispatch_intent",
                {"job_id": job_id, "run_id": run["run_id"], "process_info": job["process_info"]},
                f"worker:{job['worker_id']}",
                _id("dispatch"),
            )
            return self._job_view(connection, job_id)

        result = self._worker_write(action)
        if result["status"] not in {"dispatching", "dispatched", "running"}:
            raise CollaborationError(
                "gate_blocked",
                "Cancellation or changed discussion input blocked dispatch.",
                409,
                {"job_status": result["status"]},
            )
        return result

    def _observe_identity(
        self, connection, job: dict[str, Any], session: dict[str, Any], run: dict[str, Any], observation: dict[str, Any]
    ) -> str:
        profile = session["profile_snapshot"]
        problem = ""
        for field, expected_field in (("actual_model", "model"), ("provider", "provider")):
            actual = observation.get(field)
            if actual is None:
                continue
            actual = text(actual, field, max_length=240)
            run[field] = actual
            session[field] = actual
            if actual.casefold() != profile[expected_field].casefold():
                problem = "observed_model_or_provider_mismatch"
        native_id = observation.get("native_session_id")
        if native_id is not None:
            native_id = text(native_id, "native_session_id", max_length=300)
            prior = session.get("native_session_id")
            collision = connection.execute(
                "SELECT session_id FROM agent_sessions WHERE runner=? AND native_identity=? AND session_id!=?",
                (profile["runner"], native_id, session["session_id"]),
            ).fetchone()
            if (prior and prior != native_id) or collision:
                problem = "native_session_identity_mismatch"
                run["observed_native_session_id"] = native_id
            else:
                session["native_session_id"] = native_id
                run["native_session_id"] = native_id
        if problem:
            session.update({"state": "blocked", "blocked_reason": problem, "updated_at": _now()})
            job["identity_problem"] = problem
        self._put(connection, "agent_sessions", session)
        return problem

    def append_runner_event(self, job_id: str, event: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(event, dict):
            raise CollaborationError("invalid_runner_event", "Runner event must be an object.")
        kind = event.get("type") or event.get("event_type") or "unknown"
        kind = text(kind, "event_type", max_length=120)
        native_key = event.get("event_id") or event.get("native_event_id")
        clean = redact(event)
        # Native event IDs are only deduplication keys. Persist their digest,
        # never an adapter-controlled identifier that may contain credentials.
        clean.pop("event_id", None)
        clean.pop("native_event_id", None)
        if native_key is not None:
            clean["native_event_fingerprint"] = content_hash(str(native_key))
        if kind == "output.delta":
            delta = str(event.get("text") or event.get("delta") or "")
            clean = {
                "type": kind,
                "characters": len(delta),
                "content_fingerprint": content_hash(delta),
                "text_omitted_until_complete_redaction": True,
            }
        canonical_json(clean)
        event_key = "native:" + content_hash(str(native_key)) if native_key is not None else _id("stream_event")

        def action(connection):
            job = self._conv(connection, "conversation_jobs", job_id)
            if not job.get("run_id"):
                raise CollaborationError("invalid_run_state", "Runner events require a claimed run.", 409)
            previous = connection.execute(
                "SELECT event_json FROM conversation_runner_events WHERE job_id=? AND event_key=?", (job_id, event_key)
            ).fetchone()
            if previous:
                if previous[0] != canonical_json(clean):
                    raise CollaborationError(
                        "runner_event_conflict", "A native event ID was reused with different content.", 409
                    )
                return self._job_view(connection, job_id)
            connection.execute(
                "INSERT INTO conversation_runner_events VALUES(?,?,?)", (job_id, event_key, canonical_json(clean))
            )
            run = self._conv(connection, "conversation_runs", job["run_id"])
            if job["status"] not in _ACTIVE:
                self._event(
                    connection,
                    "conversation.late_runner_event",
                    {"job_id": job_id, "run_id": run["run_id"], "event": clean},
                    f"worker:{job['worker_id']}",
                    event_key,
                    task_id=job["task_id"],
                    aggregate_type="conversation_run",
                    aggregate_id=run["run_id"],
                    version=run["version"],
                )
                return self._job_view(connection, job_id)
            session = self._conv(connection, "agent_sessions", job["session_id"])
            message = self._conv(connection, "conversation_messages", job["message_id"])
            task = self._read(connection, "tasks", job["task_id"])
            significant = kind != "output.delta"
            if kind in {"session.bound", "run.started", "request.sent", "message.accepted", "usage.updated"}:
                self._observe_identity(connection, job, session, run, clean)
            if kind in {"run.started", "request.sent"}:
                if job["status"] != "cancel_requested":
                    job["status"] = "running"
                job["executed"], run["executed"] = True, True
                message.update({"status": "dispatched", "delivery_status": "sent_unconfirmed", "updated_at": _now()})
            if (
                kind == "message.accepted"
                and clean.get("message_id") == message["message_id"]
                and session["profile_snapshot"]["capabilities"].get("message_ack") == "supported"
            ):
                message.update({"status": "dispatched", "delivery_status": "native_accepted", "updated_at": _now()})
            if kind == "usage.updated" and isinstance(clean.get("usage"), dict):
                run["usage"] = clean["usage"]
            run["version"] += 1
            job["updated_at"] = _now()
            self._put(connection, "conversation_jobs", job)
            self._put(connection, "conversation_runs", run)
            self._put(connection, "conversation_messages", message)
            if significant:
                self._touch(
                    connection,
                    task,
                    "conversation.runner_event",
                    {"job_id": job_id, "run_id": run["run_id"], "event": clean},
                    f"worker:{job['worker_id']}",
                    event_key,
                )
            else:
                self._event(
                    connection,
                    "conversation.output_progress",
                    {"job_id": job_id, "run_id": run["run_id"], "event": clean},
                    f"worker:{job['worker_id']}",
                    event_key,
                    project_id=task["project_id"],
                    task_id=task["task_id"],
                    aggregate_type="conversation_run",
                    aggregate_id=run["run_id"],
                    version=run["version"],
                )
            return self._job_view(connection, job_id)

        return self._worker_write(action)

    def finish_job(self, job_id: str, resultdict: dict[str, Any], elapsed_seconds: float) -> dict[str, Any]:
        if not isinstance(resultdict, dict) or resultdict.get("status") not in {
            "completed",
            "failed",
            "dispatch_unknown",
            "cancelled",
        }:
            raise CollaborationError("invalid_runner_result", "Runner terminal status is unsupported.")
        if (
            isinstance(elapsed_seconds, bool)
            or not isinstance(elapsed_seconds, (int, float))
            or not math.isfinite(elapsed_seconds)
            or elapsed_seconds < 0
        ):
            raise CollaborationError("invalid_elapsed_time", "Elapsed time must be a nonnegative finite duration.")
        result = redact(resultdict)

        def action(connection):
            job = self._conv(connection, "conversation_jobs", job_id)
            if job["status"] in _FINAL:
                return self._job_view(connection, job_id)
            if not job.get("run_id"):
                raise CollaborationError("invalid_run_state", "An unclaimed job cannot finish a runner attempt.", 409)
            run = self._conv(connection, "conversation_runs", job["run_id"])
            session = self._conv(connection, "agent_sessions", job["session_id"])
            task = self._read(connection, "tasks", job["task_id"])
            message = self._conv(connection, "conversation_messages", job["message_id"])
            status = result["status"]
            if job["status"] == "claimed" and status == "completed":
                status = "failed"
                result["error"] = "No dispatch intent was recorded for this result."
            elif status == "completed" and not str(result.get("text") or "").strip():
                status = "failed"
                result["error"] = "The discussion turn returned no final response."
            problem = self._observe_identity(connection, job, session, run, result) or job.get("identity_problem")
            if problem and status != "dispatch_unknown":
                status = "blocked"
            binding_problem = self._binding_problem(connection, job, task, session)
            if binding_problem and status == "completed":
                status = "needs_confirmation"
            if status == "dispatch_unknown":
                session.update({"state": "blocked", "blocked_reason": "dispatch_unknown", "updated_at": _now()})
                job["active"] = True
            else:
                self._release_known_reservation(connection, job, float(elapsed_seconds))
                job["active"] = False
            executed = result.get("executed")
            if executed is not True and executed is not False:
                executed = True if status == "completed" else job.get("executed")
            now = _now()
            reason = str(result.get("error") or problem or binding_problem or "")
            job.update(
                {"status": status, "executed": executed, "reason": reason, "updated_at": now, "finished_at": now}
            )
            run.update(
                {
                    "status": status,
                    "executed": executed,
                    "elapsed_seconds": float(elapsed_seconds),
                    "finished_at": now,
                    "text": str(result.get("text") or ""),
                    "error": str(result.get("error") or ""),
                    "exit_code": result.get("exit_code"),
                    "usage": result.get("usage") if isinstance(result.get("usage"), dict) else run.get("usage"),
                    "version": run["version"] + 1,
                }
            )
            message.update(
                {
                    "status": "responded" if status == "completed" else status,
                    "delivery_status": "response_observed" if status == "completed" else status,
                    "updated_at": now,
                }
            )
            if run["text"]:
                response = {
                    "message_id": _id("cmsg"),
                    "task_id": task["task_id"],
                    "session_id": session["session_id"],
                    "role": "assistant",
                    "target_role": session["role"],
                    "text": run["text"],
                    "status": "completed" if status == "completed" else status,
                    "delivery_status": "response_observed",
                    "job_id": job_id,
                    "run_id": run["run_id"],
                    "binding": job["binding"],
                    "actor": f"runner:{session['profile_id']}",
                    "created_at": now,
                    "updated_at": now,
                    "verification_status": "unverified",
                }
                self._put(connection, "conversation_messages", response, create=True)
                job["response_message_id"] = response["message_id"]
            self._put(connection, "agent_sessions", session)
            self._put(connection, "conversation_jobs", job)
            self._put(connection, "conversation_runs", run)
            self._put(connection, "conversation_messages", message)
            self._touch(
                connection,
                task,
                "conversation.run_finished",
                {
                    "job_id": job_id,
                    "run_id": run["run_id"],
                    "status": status,
                    "reason": reason,
                    "executed": executed,
                    "usage": run["usage"],
                    "engineering_result": "unverified",
                },
                f"worker:{job['worker_id']}",
                _id("finish"),
            )
            return self._job_view(connection, job_id)

        return self._worker_write(action)

    def recover_interrupted(self) -> list[dict[str, Any]]:
        """Called only after the service acquires its exclusive worker lock."""

        def action(connection):
            recovered = []
            for row in connection.execute(
                "SELECT job_id FROM conversation_jobs WHERE active=1 ORDER BY rowid"
            ).fetchall():
                job = self._conv(connection, "conversation_jobs", row[0])
                if job["status"] == "dispatch_unknown":
                    continue
                run = self._conv(connection, "conversation_runs", job["run_id"])
                session = self._conv(connection, "agent_sessions", job["session_id"])
                task = self._read(connection, "tasks", job["task_id"])
                message = self._conv(connection, "conversation_messages", job["message_id"])
                now = _now()
                reason = "Previous worker ended without a confirmed terminal result; inspect before continuing."
                job.update({"status": "dispatch_unknown", "reason": reason, "executed": None, "updated_at": now})
                run.update(
                    {"status": "dispatch_unknown", "executed": None, "version": run["version"] + 1, "error": reason}
                )
                session.update({"state": "blocked", "blocked_reason": "dispatch_unknown", "updated_at": now})
                message.update({"status": "dispatch_unknown", "delivery_status": "dispatch_unknown", "updated_at": now})
                for table, record in (
                    ("conversation_jobs", job),
                    ("conversation_runs", run),
                    ("agent_sessions", session),
                    ("conversation_messages", message),
                ):
                    self._put(connection, table, record)
                self._touch(
                    connection,
                    task,
                    "conversation.dispatch_unknown",
                    {"job_id": job["job_id"], "run_id": run["run_id"], "reason": reason},
                    "worker:recovery",
                    _id("recovery"),
                )
                recovered.append(self._job_view(connection, job["job_id"]))
            return recovered

        return self._worker_write(action)

    def resolve_unknown(
        self,
        job_id: str,
        *,
        decision: str = "abandon",
        reason: str,
        expected_version: int,
        actor: str,
        idempotency_key: str | None = None,
        key: str | None = None,
        process_check: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if decision != "abandon":
            raise CollaborationError("invalid_resolution", "Unknown dispatches can only be explicitly abandoned in P2.")
        reason = text(reason, "reason", max_length=4000)
        if bool(idempotency_key) == bool(key):
            raise CollaborationError("invalid_idempotency_key", "Provide one idempotency key.")

        def action(connection, actor, key):
            job = self._conv(connection, "conversation_jobs", job_id)
            task = self._read(connection, "tasks", job["task_id"])
            self._cas(task, expected_version)
            if job["status"] != "dispatch_unknown" or not job.get("active"):
                raise CollaborationError("not_unknown", "This job has no unresolved unknown dispatch.", 409)
            session = self._conv(connection, "agent_sessions", job["session_id"])
            job.update(
                {
                    "active": False,
                    "resolution": "abandoned_after_manual_check",
                    "resolution_reason": reason,
                    "resolved_by": actor,
                    "resolved_at": _now(),
                    "updated_at": _now(),
                }
            )
            if process_check is not None:
                if not isinstance(process_check, dict) or process_check.get("verified_stopped") is not True:
                    raise CollaborationError("process_check_required", "Verified process checks are required before resolving a native turn.", 409)
                job["process_check"] = redact(process_check)
            session.update(
                {
                    "state": "requires_replacement",
                    "previous_native_session_id": session.get("native_session_id"),
                    "native_session_id": None,
                    "blocked_reason": "manual_replacement_required",
                    "updated_at": _now(),
                }
            )
            self._put(connection, "conversation_jobs", job)
            self._put(connection, "agent_sessions", session)
            self._touch(
                connection,
                task,
                "conversation.unknown_abandoned",
                {"job_id": job_id, "reason": reason, "budget_refunded": False},
                actor,
                key,
            )
            return {
                "job": self._job_view(connection, job_id),
                "conversation": self._conversation(connection, task["task_id"]),
            }

        return self._write(
            "p2.resolve_unknown",
            {"job_id": job_id, "decision": decision, "reason": reason, "expected_version": expected_version},
            actor,
            idempotency_key or key,
            action,
        )

    def _work_package_limit(self, connection, job, session, message):
        return 48_000

    def build_work_package(self, job_id: str) -> dict[str, Any]:
        def action(connection):
            job = self._conv(connection, "conversation_jobs", job_id)
            task = self._read(connection, "tasks", job["task_id"])
            session = self._conv(connection, "agent_sessions", job["session_id"])
            problem = self._binding_problem(connection, job, task, session)
            if problem:
                raise CollaborationError(
                    "context_binding_changed",
                    "Discussion context needs explicit confirmation before dispatch.",
                    409,
                    {"reason": problem},
                )
            if job.get("work_package"):
                return job["work_package"]
            message = self._conv(connection, "conversation_messages", job["message_id"])
            current_row = connection.execute(
                "SELECT rowid FROM conversation_jobs WHERE job_id=?", (job_id,)
            ).fetchone()[0]
            prior_jobs = [
                row[0]
                for row in connection.execute(
                    "SELECT job_id FROM conversation_jobs WHERE session_id=? AND rowid<? ORDER BY rowid",
                    (session["session_id"], current_row),
                )
            ]
            all_messages = self._rows(connection, "conversation_messages", task["task_id"])
            history = [
                item
                for prior_id in prior_jobs
                for item in all_messages
                if item["session_id"] == session["session_id"] and item["job_id"] == prior_id
            ]
            event_rows = connection.execute(
                "SELECT MIN(seq),MAX(seq) FROM events WHERE task_id=?", (task["task_id"],)
            ).fetchone()
            packet = make_work_package(
                task=self._get_task(connection, task["task_id"]),
                project=self._get_project(connection, task["project_id"]),
                session=session,
                message=message,
                history=history,
                recent_jobs=self._rows(connection, "conversation_jobs", task["task_id"]),
                source_event_range={"first_seq": event_rows[0] or 0, "last_seq": event_rows[1] or 0},
                max_chars=self._work_package_limit(connection, job, session, message),
            )
            job["work_package"] = packet
            self._put(connection, "conversation_jobs", job)
            self._event(
                connection,
                "conversation.context_prepared",
                {
                    "job_id": job_id,
                    "context_hash": packet["context_hash"],
                    "source_event_range": packet["source_event_range"],
                    "selection": packet["selection"],
                },
                f"worker:{job.get('worker_id') or 'preview'}",
                _id("context"),
                project_id=task["project_id"],
                task_id=task["task_id"],
                aggregate_type="conversation_job",
                aggregate_id=job_id,
                version=1,
            )
            return packet

        return self._worker_write(action)

    def read_handoff_snapshot(self, task_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            task = self._get_task(connection, task_id)
            project = self._get_project(connection, task["project_id"])
            count = connection.execute("SELECT COUNT(*) FROM events WHERE task_id=?", (task_id,)).fetchone()[0]
            events = self._events(connection, task_id=task_id, limit=max(count, 1))["events"]
            event_seq = connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
            conversation = self._conversation(connection, task_id)
            connection.commit()
            return {
                "task": task,
                "project": project,
                "events": events,
                "event_seq": event_seq,
                "conversation": conversation,
            }
