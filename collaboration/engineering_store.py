"""P3 persistent engineering domain; public commands never execute side effects."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from .conversation_store import ConversationStore
from .domain import CollaborationError, canonical_json, content_hash, text
from .domain import payload as checked_payload
from .engineering_budget import budget_view, can_start, read_budget, reserve_stage, settle_stage
from .redaction import redact
from .store import _id, _now

_TABLES = {
    "proposals": "proposal_id",
    "deliveries": "delivery_id",
    "experiments": "experiment_id",
    "validations": "validation_id",
    "reviews": "review_id",
    "findings": "finding_id",
    "acceptances": "acceptance_id",
    "runs": "run_id",
}
_QUEUED_ACTIONS = {
    "prepare_workspace",
    "request_model_proposal",
    "apply_proposal",
    "run_tests",
    "run_backtest",
    "request_review",
    "request_acceptance",
    "rollback",
}
_ACTIONS = _QUEUED_ACTIONS | {
    "create_proposal",
    "approve_proposal",
    "reject_proposal",
    "register_experiment",
    "request_rework",
}
_FINAL_JOBS = {"succeeded", "failed", "blocked", "state_unknown"}
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = {
    "prepare_workspace": {"adapter_id"},
    "request_model_proposal": {"profile_id", "instruction"},
    "create_proposal": {"patch_text", "base_delivery_id", "source", "linked_finding_ids"},
    "approve_proposal": {"proposal_id", "reason"},
    "reject_proposal": {"proposal_id", "reason"},
    "apply_proposal": {"proposal_id"},
    "register_experiment": {"method_id", "reason"},
    "run_tests": {"delivery_id"},
    "run_backtest": {"delivery_id", "experiment_id"},
    "request_review": {"delivery_id", "profile_id"},
    "request_acceptance": {"delivery_id", "profile_id"},
    "request_rework": {"review_id", "reason", "finding_responses"},
    "rollback": {"delivery_id", "reason"},
}


def _clean(value):
    """Keep only known non-credential process/fence tokens usable after storage."""
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, dict):
        result = {
            key: ("[REDACTED]" if redact({key: None})[key] == "[REDACTED]" else _clean(item))
            for key, item in value.items()
        }
        if type(value.get("fencing_token")) is int:
            result["fencing_token"] = value["fencing_token"]
        if value.get("start_token") is None or (
            isinstance(value.get("start_token"), str) and value["start_token"].isdigit()
        ):
            if "start_token" in value:
                result["start_token"] = value["start_token"]
        return result
    return redact(value)


class EngineeringStore(ConversationStore):
    def __init__(self, project_root: str | Path):
        super().__init__(project_root)
        with self._connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS engineering_metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS engineering_tasks(task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),version INTEGER NOT NULL,data_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS engineering_jobs(job_id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(task_id),status TEXT NOT NULL,data_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS engineering_budgets(task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),data_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS engineering_leases(workspace_id TEXT PRIMARY KEY,task_id TEXT NOT NULL,job_id TEXT NOT NULL,fencing_token INTEGER NOT NULL,state TEXT NOT NULL,data_json TEXT NOT NULL);
            """)
            version = connection.execute("SELECT value FROM engineering_metadata WHERE key='schema_version'").fetchone()
            if version and version[0] != "1":
                raise CollaborationError(
                    "unsupported_engineering_schema", "Engineering addon schema is unsupported.", 500
                )
            connection.execute("INSERT OR IGNORE INTO engineering_metadata VALUES('schema_version','1')")
            budget_version = connection.execute("SELECT value FROM engineering_metadata WHERE key='budget_schema_version'").fetchone()
            if budget_version and budget_version[0] != "1":
                raise CollaborationError("unsupported_engineering_budget_schema", "Stage budget schema is unsupported.", 500)
            connection.execute("INSERT OR IGNORE INTO engineering_metadata VALUES('budget_schema_version','1')")
            for name, identifier in _TABLES.items():
                connection.execute(
                    f"CREATE TABLE IF NOT EXISTS engineering_{name}({identifier} TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(task_id),data_json TEXT NOT NULL)"
                )
                if name not in {"findings", "runs"}:
                    for operation in ("UPDATE", "DELETE"):
                        connection.execute(
                            f"CREATE TRIGGER IF NOT EXISTS immutable_engineering_{name}_{operation.lower()} BEFORE {operation} ON engineering_{name} BEGIN SELECT RAISE(ABORT,'immutable engineering record'); END"
                        )

    @staticmethod
    def _engineering_default(task_id):
        return {
            "task_id": task_id,
            "version": 0,
            "state": "uninitialized",
            "approval_binding": None,
            "workspace": None,
            "current_delivery_id": None,
            "rework_count": 0,
            "engineering_result": "unverified",
            "research_result": "unknown",
            "release_authorized": False,
            "created_at": None,
            "updated_at": None,
        }

    def _aggregate(self, connection, task_id):
        self._read(connection, "tasks", task_id)
        row = connection.execute("SELECT data_json FROM engineering_tasks WHERE task_id=?", (task_id,)).fetchone()
        return json.loads(row[0]) if row else self._engineering_default(task_id)

    @staticmethod
    def _save_aggregate(connection, aggregate):
        aggregate["release_authorized"] = False
        connection.execute(
            "INSERT INTO engineering_tasks VALUES(?,?,?) ON CONFLICT(task_id) DO UPDATE SET version=excluded.version,data_json=excluded.data_json",
            (aggregate["task_id"], aggregate["version"], canonical_json(_clean(aggregate))),
        )

    @staticmethod
    def _records(connection, name, task_id):
        if name not in _TABLES:
            raise RuntimeError("Unsupported engineering table.")
        return [
            json.loads(row[0])
            for row in connection.execute(
                f"SELECT data_json FROM engineering_{name} WHERE task_id=? ORDER BY rowid", (task_id,)
            )
        ]

    @staticmethod
    def _record(connection, name, identifier, task_id=None):
        if name not in _TABLES:
            raise RuntimeError("Unsupported engineering table.")
        row = connection.execute(
            f"SELECT data_json FROM engineering_{name} WHERE {_TABLES[name]}=?", (identifier,)
        ).fetchone()
        if not row:
            raise CollaborationError("not_found", "Engineering record was not found.", 404)
        value = json.loads(row[0])
        if task_id is not None and value["task_id"] != task_id:
            raise CollaborationError("cross_task_record", "Engineering material belongs to another task.", 409)
        return value

    @staticmethod
    def _insert(connection, name, record):
        connection.execute(
            f"INSERT INTO engineering_{name} VALUES(?,?,?)",
            (record[_TABLES[name]], record["task_id"], canonical_json(_clean(record))),
        )

    @staticmethod
    def _update_mutable(connection, name, record):
        if name not in {"findings", "runs"}:
            raise RuntimeError("Engineering material is immutable.")
        connection.execute(
            f"UPDATE engineering_{name} SET data_json=? WHERE {_TABLES[name]}=?",
            (canonical_json(_clean(record)), record[_TABLES[name]]),
        )

    def _approval_binding(self, connection, task_id):
        task = self._read(connection, "tasks", task_id)
        plan = self._active_plan(connection, task)
        self._adapter_for_plan(plan["content"])
        goal = self._revision(connection, "goal", task["goal_revision_id"])
        return {
            "goal_revision_id": goal["goal_revision_id"],
            "goal_hash": goal["approved_content_hash"],
            "plan_revision_id": plan["plan_revision_id"],
            "plan_hash": plan["approved_content_hash"],
        }

    @staticmethod
    def _adapter_for_plan(content):
        from .pilot_registry import adapter_for_plan

        return adapter_for_plan(content)

    @staticmethod
    def _pilot(workspace):
        from .pilot_registry import is_engineering_pilot

        return is_engineering_pilot(workspace)

    @staticmethod
    def _required_kinds(workspace):
        from .pilot_registry import required_validation_kinds

        return required_validation_kinds(workspace)

    @staticmethod
    def _policy_hashes(workspace):
        if EngineeringStore._pilot(workspace):
            from .pilot_registry import engineering_pilot_policy

            policy = engineering_pilot_policy(workspace["adapter_id"])
            return policy["environment_hash"](), policy["command_registry_hash"]()
        from .engineering_workspace import command_registry_hash, environment_hash

        return environment_hash(), command_registry_hash()

    def _work_package_limit(self, connection, job, session, message):
        ordinary = super()._work_package_limit(connection, job, session, message)
        actor = message.get("actor")
        if not isinstance(actor, str) or not actor.startswith("engineering-worker:"):
            return ordinary
        try:
            parent = self._job(connection, actor[len("engineering-worker:"):])
            roles = {"request_model_proposal": "implementer", "request_review": "reviewer", "request_acceptance": "acceptor"}
            profile = parent.get("profile_snapshot") or {}
            if (
                parent.get("status") != "running"
                or parent.get("task_id") != job.get("task_id")
                or parent.get("task_id") != session.get("task_id")
                or parent.get("task_id") != message.get("task_id")
                or roles.get(parent.get("action")) != session.get("role")
                or parent.get("approval_binding") != self._approval_binding(connection, parent["task_id"])
                or not profile.get("fingerprint")
                or profile["fingerprint"] != session.get("fingerprint")
                or profile.get("profile_id") != session.get("profile_id")
                or message.get("session_id") != session.get("session_id")
                or job.get("session_id") != session.get("session_id")
                or job.get("message_id") != message.get("message_id")
            ):
                return ordinary
            workspace_id = "ews_" + hashlib.sha256(parent["task_id"].encode()).hexdigest()[:24]
            lease = self._lease(connection, workspace_id)
            if not lease or lease.get("state") != "active" or lease.get("job_id") != parent["job_id"] or lease.get("task_id") != parent["task_id"]:
                return ordinary
            return 160_000
        except (CollaborationError, KeyError, TypeError, ValueError):
            return ordinary

    def _engineering_event(self, connection, aggregate, kind, value, actor, key):
        aggregate["version"] += 1
        aggregate["updated_at"] = _now()
        aggregate["created_at"] = aggregate["created_at"] or aggregate["updated_at"]
        self._save_aggregate(connection, aggregate)
        task = self._read(connection, "tasks", aggregate["task_id"])
        return self._event(
            connection,
            "engineering." + kind,
            value,
            actor,
            key,
            task_id=task["task_id"],
            project_id=task["project_id"],
            aggregate_type="engineering",
            aggregate_id=task["task_id"],
            version=aggregate["version"],
        )

    @staticmethod
    def _engineering_cas(aggregate, expected_version):
        if type(expected_version) is not int or expected_version < 0:
            raise CollaborationError("invalid_version", "Engineering expected_version must be a nonnegative integer.")
        if aggregate["version"] != expected_version:
            raise CollaborationError(
                "version_conflict",
                "Engineering state changed; refresh before continuing.",
                409,
                {
                    "expected_version": expected_version,
                    "current_version": aggregate["version"],
                    "actual_version": aggregate["version"],
                },
            )

    def _job(self, connection, job_id):
        row = connection.execute("SELECT data_json FROM engineering_jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise CollaborationError("not_found", "Engineering job was not found.", 404)
        return json.loads(row[0])

    @staticmethod
    def _save_job(connection, job, create=False):
        if create:
            connection.execute(
                "INSERT INTO engineering_jobs VALUES(?,?,?,?)",
                (job["job_id"], job["task_id"], job["status"], canonical_json(_clean(job))),
            )
        else:
            connection.execute(
                "UPDATE engineering_jobs SET status=?,data_json=? WHERE job_id=?",
                (job["status"], canonical_json(_clean(job)), job["job_id"]),
            )

    def _jobs(self, connection, task_id):
        return [
            json.loads(row[0])
            for row in connection.execute(
                "SELECT data_json FROM engineering_jobs WHERE task_id=? ORDER BY rowid", (task_id,)
            )
        ]

    def _view(self, connection, task_id):
        aggregate = self._aggregate(connection, task_id)
        try:
            current_binding = self._approval_binding(connection, task_id)
            binding_valid = aggregate["approval_binding"] in (None, current_binding)
            blocked = [] if binding_valid else ["approval_binding_changed"]
        except CollaborationError as error:
            current_binding, binding_valid, blocked = None, False, [error.code]
        result = {**aggregate, "current_approval_binding": current_binding}
        result["budget"] = budget_view(read_budget(connection, task_id))
        result["task_version"] = self._read(connection, "tasks", task_id)["version"]
        records = {name: self._records(connection, name, task_id) for name in _TABLES}
        current_delivery = next(
            (item for item in records["deliveries"] if item["delivery_id"] == aggregate["current_delivery_id"]), None
        )
        material_current = current_delivery is None or self._live_delivery(aggregate, current_delivery)
        material_reason = "workspace_changed"
        if current_delivery:
            try:
                current_environment, current_command = self._policy_hashes(aggregate["workspace"])
                if current_delivery["environment_hash"] != current_environment:
                    material_current, material_reason = False, "environment_changed"
                elif current_delivery["command_registry_hash"] != current_command:
                    material_current, material_reason = False, "command_registry_changed"
            except OSError:
                material_current, material_reason = False, "environment_unavailable"
        if not material_current:
            blocked.append(material_reason)
        for name, values in records.items():
            for item in values:
                reasons = []
                if item.get("approval_binding") and item["approval_binding"] != current_binding:
                    reasons.append("approval_binding_changed")
                if (
                    name in {"validations", "reviews", "acceptances"}
                    and item.get("delivery_id") != aggregate["current_delivery_id"]
                ):
                    reasons.append("delivery_changed")
                if name in {"validations", "reviews", "acceptances"} and not material_current:
                    reasons.append(material_reason)
                if name == "proposals" and item.get("base_delivery_id") != aggregate["current_delivery_id"]:
                    reasons.append("base_delivery_changed")
                if (
                    name == "validations"
                    and item.get("kind") == "backtest"
                    and item.get("experiment_id") != aggregate.get("current_experiment_id")
                ):
                    reasons.append("experiment_changed")
                if name == "deliveries" and item["delivery_id"] != aggregate["current_delivery_id"]:
                    reasons.append("superseded_delivery")
                if name in {"validations", "reviews", "acceptances"}:
                    try:
                        for artifact in item.get("artifacts", []):
                            self._artifact(artifact)
                    except CollaborationError:
                        reasons.append("evidence_missing_or_changed")
                if (
                    name == "validations"
                    and item.get("kind") == "backtest"
                    and current_delivery
                    and item.get("delivery_id") == current_delivery["delivery_id"]
                    and material_current
                ):
                    try:
                        self._check_oracle(aggregate, current_delivery, item, item.get("artifacts", []))
                    except CollaborationError:
                        reasons.append("oracle_required")
                if name == "validations" and self._pilot(aggregate["workspace"]) and current_delivery and item.get("delivery_id") == current_delivery["delivery_id"]:
                    try:
                        self._check_pilot_validation(connection, aggregate, current_delivery, item, item.get("artifacts", []))
                    except (CollaborationError, KeyError, TypeError, ValueError):
                        reasons.append("pilot_evidence_unverified")
                item["stale"], item["stale_reasons"] = bool(reasons), reasons
                if name == "proposals":
                    item.update(aggregate.get("proposal_decisions", {}).get(item["proposal_id"], {"status": "pending"}))
        # Dependency invalidation propagates from validation to review and acceptance.
        by_id = {item[_TABLES[name]]: item for name, values in records.items() for item in values}
        for name in ("reviews", "acceptances"):
            for item in records[name]:
                dependencies = [
                    *item.get("validation_ids", []),
                    *([item["review_id"]] if name == "acceptances" and item.get("review_id") else []),
                ]
                if any(identifier not in by_id or by_id[identifier].get("stale") for identifier in dependencies):
                    item["stale"] = True
                    item["stale_reasons"].append("upstream_evidence_stale")
        result.update(records)
        result["jobs"] = self._jobs(connection, task_id)
        latest_jobs = {}
        for job in result["jobs"]:
            if job.get("current_delivery_id") == aggregate["current_delivery_id"]:
                latest_jobs[job["action"]] = job
        for name, actions in (
            ("validations", {"run_tests", "run_backtest"}),
            ("reviews", {"request_review"}),
            ("acceptances", {"request_acceptance"}),
        ):
            for item in records[name]:
                action = (
                    ("run_tests" if item.get("kind") == "tests" else "run_backtest")
                    if name == "validations"
                    else ("request_review" if name == "reviews" else "request_acceptance")
                )
                latest = latest_jobs.get(action)
                if action in actions and latest and latest["job_id"] != item.get("job_id"):
                    item["stale"] = True
                    item["stale_reasons"].append("newer_stage_attempt")
        # A newer validation attempt invalidates dependent reports, including a
        # failed attempt that could not register usable artifacts.
        for name in ("reviews", "acceptances"):
            for item in records[name]:
                dependencies = [
                    *item.get("validation_ids", []),
                    *([item["review_id"]] if name == "acceptances" and item.get("review_id") else []),
                ]
                if any(identifier not in by_id or by_id[identifier].get("stale") for identifier in dependencies):
                    item["stale"] = True
                    if "upstream_evidence_stale" not in item["stale_reasons"]:
                        item["stale_reasons"].append("upstream_evidence_stale")
        result["blocked_reasons"] = blocked
        if self._pilot(aggregate["workspace"]):
            result["backtest_applicable"] = False
            result["backtest_not_applicable_reason"] = "Pure engineering evidence-manifest checks; no research experiment or returns are computed."
            result["research_result"] = "not_applicable"
        unknown = any(job["status"] == "state_unknown" and not job.get("resolved_at") for job in result["jobs"])
        busy = any(job["status"] in {"queued", "running"} for job in result["jobs"])
        if unknown:
            result["blocked_reasons"].append("unknown_engineering_job")
        result["allowed_actions"] = []
        if binding_valid and material_current and not unknown and not busy:
            if not aggregate["workspace"]:
                result["allowed_actions"] = ["prepare_workspace"]
            else:
                allowed = {"create_proposal", "request_model_proposal", "run_tests"}
                if not self._pilot(aggregate["workspace"]):
                    allowed.add("register_experiment")
                if aggregate.get("current_experiment_id") and not self._pilot(aggregate["workspace"]):
                    allowed.add("run_backtest")
                if any(not item["stale"] for item in records["validations"]):
                    allowed.add("request_review")
                if any(not item["stale"] for item in records["reviews"]):
                    allowed.add("request_rework")
                passes = [item for item in records["validations"] if not item["stale"] and item["status"] == "passed"]
                if (
                    self._required_kinds(aggregate["workspace"]) <= {item["kind"] for item in passes}
                    and any(not item["stale"] and item["verdict"] == "pass" for item in records["reviews"])
                    and all(item.get("status") == "resolved" for item in records["findings"])
                ):
                    allowed.add("request_acceptance")
                if any(not item["stale"] and item["status"] == "pending" for item in records["proposals"]):
                    allowed.update({"approve_proposal", "reject_proposal"})
                if any(not item["stale"] and item["status"] == "approved" for item in records["proposals"]):
                    allowed.add("apply_proposal")
                if len(records["deliveries"]) > 1:
                    allowed.add("rollback")
                if self._read(connection, "tasks", task_id)["status"] == "completed":
                    allowed &= {"rollback"}
                result["allowed_actions"] = sorted(allowed)
        if (
            not binding_valid
            or unknown
            or (
                aggregate["engineering_result"] == "passed"
                and not any(not item["stale"] and item["verdict"] == "pass" for item in records["acceptances"])
            )
        ):
            result["engineering_result"] = "unverified"
        result["release_authorized"] = False
        if result["budget"]["exhausted"]:
            result["blocked_reasons"].append("engineering_budget_exhausted")
            result["allowed_actions"] = [
                action for action in result["allowed_actions"]
                if action not in _QUEUED_ACTIONS or can_start(result["budget"], action)
            ]
        return result

    def get_engineering(self, task_id):
        with self._connection() as connection:
            connection.execute("BEGIN")
            return self._view(connection, task_id)

    def _get_task(self, connection, task_id):
        task = super()._get_task(connection, task_id)
        if task.get("engineering_result") == "passed":
            view = self._view(connection, task_id)
            if view["engineering_result"] != "passed":
                task["engineering_result"] = "unverified"
                task["blocked_reasons"] = list(dict.fromkeys([*task["blocked_reasons"], "engineering_evidence_stale"]))
        task["release_authorized"] = False
        return task

    def get_engineering_job(self, job_id):
        with self._connection() as connection:
            connection.execute("BEGIN")
            job = self._job(connection, job_id)
            job["run"] = self._record(connection, "runs", job["run_id"]) if job.get("run_id") else None
            return job

    def replay_engineering_command(self, task_id, action, payload, *, expected_version, actor, idempotency_key):
        if action not in _ACTIONS:
            raise CollaborationError("invalid_engineering_action", "Engineering action is unsupported.")
        data = checked_payload(payload, _FIELDS[action])
        return self.replay_command(
            "p3.command",
            {"task_id": task_id, "action": action, "payload": data, "expected_version": expected_version},
            actor=actor,
            idempotency_key=idempotency_key,
        )

    def command(self, task_id, action, payload, *, expected_version, actor, idempotency_key, server_context=None):
        if action not in _ACTIONS:
            raise CollaborationError("invalid_engineering_action", "Engineering action is unsupported.")
        data = checked_payload(payload, _FIELDS[action])
        client_data = json.loads(canonical_json(data))
        context = server_context or {}

        def mutate(connection, actor, key):
            aggregate = self._aggregate(connection, task_id)
            self._engineering_cas(aggregate, expected_version)
            task = self._read(connection, "tasks", task_id)
            if task["status"] == "completed" and not (
                action == "rollback" and task.get("completion_kind") == "engineering_delivery"
            ):
                raise CollaborationError("task_archived", "Archived tasks cannot start new engineering work.", 409)
            binding = self._approval_binding(connection, task_id)
            if aggregate["approval_binding"] and aggregate["approval_binding"] != binding:
                raise CollaborationError(
                    "approval_binding_changed",
                    "Engineering work must be re-established for the newly approved plan.",
                    409,
                )
            aggregate["approval_binding"] = binding
            active_plan = self._active_plan(connection, task)
            adapter = self._adapter_for_plan(active_plan["content"])
            jobs = self._jobs(connection, task_id)
            if any(
                job["status"] in {"queued", "running"}
                or (job["status"] == "state_unknown" and not job.get("resolved_at"))
                for job in jobs
            ):
                raise CollaborationError(
                    "engineering_busy", "Finish or explicitly resolve the current engineering job first.", 409
                )
            if action == "prepare_workspace":
                if data.get("adapter_id", "recoverable_sample_v1") != adapter or aggregate["workspace"]:
                    raise CollaborationError(
                        "invalid_adapter", "A new registered adapter must exactly match the approved plan scope.", 409
                    )
                data["adapter_id"] = adapter
            elif not aggregate["workspace"]:
                raise CollaborationError("workspace_missing", "Prepare the isolated workspace first.", 409)
            elif aggregate["workspace"].get("adapter_id", "recoverable_sample_v1") != adapter:
                raise CollaborationError("adapter_scope_changed", "The workspace adapter no longer matches the approved plan.", 409)
            if action in {"register_experiment", "run_backtest"} and self._pilot(aggregate["workspace"]):
                raise CollaborationError("backtest_not_applicable", "This registered engineering pilot has no research backtest.", 409)
            if action == "create_proposal":
                patch_text = text(data.get("patch_text"), "patch_text", max_length=500_000)
                base = self._current_delivery(connection, aggregate, data.get("base_delivery_id"))
                linked = data.get("linked_finding_ids") or []
                if not isinstance(linked, list) or any(not isinstance(item, str) for item in linked):
                    raise CollaborationError("invalid_findings", "linked_finding_ids must be an array of IDs.")
                for identifier in linked:
                    self._record(connection, "findings", identifier, task_id)
                proposal = {
                    "proposal_id": _id("proposal"),
                    "task_id": task_id,
                    "patch_text": patch_text,
                    "patch_hash": hashlib.sha256(patch_text.encode()).hexdigest(),
                    "base_delivery_id": base["delivery_id"],
                    "source": text(data.get("source", "manual"), "source", max_length=240),
                    "linked_finding_ids": linked,
                    "approval_binding": binding,
                    "created_at": _now(),
                    "created_by": actor,
                }
                proposal["proposal_hash"] = content_hash(proposal)
                self._insert(connection, "proposals", proposal)
                aggregate.setdefault("proposal_decisions", {})[proposal["proposal_id"]] = {"status": "pending"}
                aggregate["state"] = "proposal_pending"
            elif action in {"approve_proposal", "reject_proposal", "apply_proposal"}:
                proposal = self._record(connection, "proposals", data.get("proposal_id"), task_id)
                self._current_delivery(connection, aggregate, proposal["base_delivery_id"])
                if proposal["approval_binding"] != binding:
                    raise CollaborationError("proposal_stale", "Proposal approval binding is stale.", 409)
                decision = aggregate.setdefault("proposal_decisions", {}).get(
                    proposal["proposal_id"], {"status": "pending"}
                )
                if action == "apply_proposal":
                    if (
                        decision.get("status") != "approved"
                        or decision.get("proposal_hash") != proposal["proposal_hash"]
                    ):
                        raise CollaborationError(
                            "proposal_unapproved", "Approve this exact proposal hash before applying it.", 409
                        )
                    data["proposal"] = proposal
                else:
                    if decision["status"] != "pending":
                        raise CollaborationError("proposal_decided", "Proposal already has a recorded decision.", 409)
                    reason = text(data.get("reason"), "reason", required=action == "reject_proposal")
                    aggregate["proposal_decisions"][proposal["proposal_id"]] = {
                        "status": "approved" if action == "approve_proposal" else "rejected",
                        "proposal_hash": proposal["proposal_hash"],
                        "approval_binding": binding,
                        "reason": reason,
                        "actor": actor,
                        "created_at": _now(),
                    }
            elif action == "register_experiment":
                method_id = data.get("method_id", "fixed_prices_costs_v1")
                if method_id != "fixed_prices_costs_v1":
                    raise CollaborationError(
                        "method_unavailable", "Only the pre-registered fixed sample method is available."
                    )
                experiment = {
                    "experiment_id": _id("experiment"),
                    "task_id": task_id,
                    "method_id": method_id,
                    "reason": text(data.get("reason"), "reason"),
                    "approval_binding": binding,
                    "created_by": actor,
                    "created_at": _now(),
                }
                spec = context.get("method_spec")
                current = self._current_delivery(connection, aggregate, aggregate["current_delivery_id"])
                if (
                    not isinstance(spec, dict)
                    or spec.get("parameters_locked") is not True
                    or spec.get("random_seed") != 0
                    or spec.get("data_hash") != current["data_hash"]
                    or spec.get("config_hash") != current["config_hash"]
                    or not isinstance(spec.get("hypothesis"), str)
                    or not isinstance(spec.get("train_validation_split"), (str, dict))
                    or type(spec.get("fee_rate")) not in (int, float)
                    or not 0 <= spec["fee_rate"] < 1
                ):
                    raise CollaborationError(
                        "invalid_method_spec",
                        "A fixed adapter method matching current data and configuration is required.",
                    )
                from .engineering_workspace import EngineeringWorkspace

                expected_spec = EngineeringWorkspace(
                    self.project_root, Path(__file__).resolve().parents[1]
                ).method_spec(aggregate["workspace"], current)
                if spec != expected_spec:
                    raise CollaborationError(
                        "method_changed", "Method must exactly match the fixed adapter registration.", 409
                    )
                experiment["method_spec"] = spec
                experiment["method_hash"] = content_hash(
                    {"method_id": method_id, "method_spec": spec, "approval_binding": binding}
                )
                self._insert(connection, "experiments", experiment)
                aggregate["current_experiment_id"] = experiment["experiment_id"]
                aggregate["engineering_result"] = "unverified"
            elif action == "request_model_proposal":
                text(data.get("profile_id"), "profile_id", max_length=240)
                text(data.get("instruction"), "instruction")
            elif action in {"run_tests", "run_backtest", "request_review", "request_acceptance", "rollback"}:
                if action == "rollback":
                    self._record(connection, "deliveries", data.get("delivery_id"), task_id)
                    text(data.get("reason"), "reason")
                else:
                    self._current_delivery(connection, aggregate, data.get("delivery_id"))
                if action == "run_backtest":
                    experiment = self._record(connection, "experiments", data.get("experiment_id"), task_id)
                    if experiment["approval_binding"] != binding:
                        raise CollaborationError("experiment_stale", "Experiment approval binding changed.", 409)
                if action in {"request_review", "request_acceptance"}:
                    text(data.get("profile_id"), "profile_id", max_length=240)
                    if not any(not item["stale"] for item in self._view(connection, task_id)["validations"]):
                        raise CollaborationError(
                            "verification_missing", "Run and retain actual validation before requesting a review.", 409
                        )
                    if action == "request_acceptance":
                        self._require_validation(connection, aggregate)
                        self._require_review(connection, aggregate)
            elif action == "request_rework":
                review = self._record(connection, "reviews", data.get("review_id"), task_id)
                if review["delivery_id"] != aggregate["current_delivery_id"]:
                    raise CollaborationError("review_stale", "Rework must address the current delivery review.", 409)
                text(data.get("reason"), "reason")
                responses = data.get("finding_responses")
                if not isinstance(responses, list):
                    raise CollaborationError("invalid_findings", "Provide explicit finding responses.")
                known = {
                    finding["finding_id"]
                    for finding in self._records(connection, "findings", task_id)
                    if finding.get("review_id") == review["review_id"]
                }
                seen = set()
                for response in responses:
                    response = checked_payload(response, {"finding_id", "status", "explanation", "resolution_kind"})
                    resolution_kind = response.get("resolution_kind", "code_change")
                    if (
                        response.get("finding_id") not in known
                        or response["finding_id"] in seen
                        or response.get("status") not in {"fixed", "disputed", "needs_decision"}
                        or not isinstance(resolution_kind, str)
                        or resolution_kind not in {"code_change", "additional_evidence"}
                    ):
                        raise CollaborationError(
                            "invalid_findings", "Finding responses must reference this review once each."
                        )
                    seen.add(response["finding_id"])
                    finding = self._record(connection, "findings", response["finding_id"], task_id)
                    finding.update(
                        {
                            "status": "fixed_reported" if response["status"] == "fixed" else response["status"],
                            "explanation": text(response.get("explanation"), "explanation"),
                            "response_actor": actor,
                            "response_at": _now(),
                            "resolution_kind": resolution_kind,
                        }
                    )
                    self._update_mutable(connection, "findings", finding)
                if seen != known:
                    raise CollaborationError(
                        "findings_incomplete", "Respond to every finding without silently dropping any.", 409
                    )
                aggregate["state"], aggregate["engineering_result"] = "rework", "unverified"
                aggregate["rework_count"] += 1
            output = {}
            if action in _QUEUED_ACTIONS:
                job = {
                    "job_id": _id("ejob"),
                    "task_id": task_id,
                    "run_id": None,
                    "action": action,
                    "payload": data,
                    "approval_binding": binding,
                    "workspace": aggregate["workspace"],
                    "current_delivery_id": aggregate["current_delivery_id"],
                    "status": "queued",
                    "executed": False,
                    "worker_id": None,
                    "process_info": None,
                    "reason": "",
                    "result": None,
                    "created_at": _now(),
                    "created_by": actor,
                }
                if action in {"request_model_proposal", "request_review", "request_acceptance"}:
                    profile = context.get("profile_snapshot")
                    required_role = {
                        "request_model_proposal": "implementer",
                        "request_review": "reviewer",
                        "request_acceptance": "acceptor",
                    }[action]
                    profile = self._profile(profile, required_role)
                    if profile["profile_id"] != data["profile_id"]:
                        raise CollaborationError(
                            "profile_changed", "Model job must use the exact selected profile.", 409
                        )
                    job["profile_snapshot"] = profile
                self._save_job(connection, job, create=True)
                aggregate["state"] = "queued"
                output["job"] = job
            self._engineering_event(
                connection, aggregate, action, {"action": action, "payload": data, **output}, actor, key
            )
            output["engineering"] = self._view(connection, task_id)
            for name in ("proposal", "experiment"):
                if name in locals():
                    output[name] = locals()[name]
            return output

        return self._write(
            "p3.command",
            {"task_id": task_id, "action": action, "payload": client_data, "expected_version": expected_version},
            actor,
            idempotency_key,
            mutate,
        )

    def _current_delivery(self, connection, aggregate, delivery_id):
        if not delivery_id or delivery_id != aggregate["current_delivery_id"]:
            raise CollaborationError("delivery_stale", "The command must use the current fixed delivery.", 409)
        return self._record(connection, "deliveries", delivery_id, aggregate["task_id"])

    def _require_validation(self, connection, aggregate):
        valid = [
            item
            for item in self._view(connection, aggregate["task_id"])["validations"]
            if not item["stale"] and item["status"] == "passed"
        ]
        if not self._required_kinds(aggregate["workspace"]) <= {item["kind"] for item in valid}:
            raise CollaborationError(
                "verification_missing", "Matching actual evidence for every applicable registered check is required.", 409
            )
        return valid

    def _require_additional_evidence(self, connection, aggregate, finding, delivery, evidence):
        """An owner claim permits a fresh independent check, never direct closure."""
        original = self._record(connection, "reviews", finding.get("review_id"), aggregate["task_id"])
        if (finding.get("resolution_kind") != "additional_evidence" or finding.get("status") != "fixed_reported"
                or finding.get("response_actor") != "local_owner"
                or original.get("verdict") not in {"unverified", "needs_decision"}
                or original.get("delivery_id") != delivery["delivery_id"]
                or original.get("delivery_bundle_hash") != delivery["delivery_bundle_hash"]
                or original.get("approval_binding") != delivery.get("approval_binding")):
            raise CollaborationError("finding_retest_missing", "Same-delivery closure requires an explicit owner response to an evidence-only review.", 409)

        def timestamp(value):
            try:
                parsed = dt.datetime.fromisoformat(value) if isinstance(value, str) else None
                if parsed is None or parsed.tzinfo is None or parsed.utcoffset() is None:
                    raise ValueError("timezone required")
                return parsed
            except (ValueError, TypeError, OverflowError) as error:
                raise CollaborationError("finding_retest_missing", "Evidence resolution requires valid server-recorded timestamps.", 409) from error

        created = timestamp(finding.get("created_at"))
        responded = timestamp(finding.get("response_at"))
        observed = timestamp(_now())
        if not created <= responded <= observed:
            raise CollaborationError("finding_retest_missing", "The owner response must follow the original finding.", 409)
        required_kinds = self._required_kinds(aggregate["workspace"])
        validations = [item for item in self._require_validation(connection, aggregate) if item.get("kind") in required_kinds]
        for item in validations:
            checked = timestamp(item.get("created_at"))
            if (item.get("delivery_id") != delivery["delivery_id"]
                    or item.get("delivery_bundle_hash") != delivery["delivery_bundle_hash"]
                    or item.get("verification_status") != "verified" or item.get("status") != "passed"
                    or item.get("stale") is not False or not max(created, responded) < checked <= observed
                    or item.get("validation_id") not in evidence):
                raise CollaborationError("finding_retest_missing", "Every applicable current verified passing retest must follow the finding and owner response and be cited by the independent review.", 409)
        return validations

    def _require_review(self, connection, aggregate):
        valid = [
            item
            for item in self._view(connection, aggregate["task_id"])["reviews"]
            if not item["stale"] and item["verdict"] == "pass"
        ]
        unresolved = [
            item
            for item in self._records(connection, "findings", aggregate["task_id"])
            if item.get("status") != "resolved"
        ]
        if not valid or unresolved:
            raise CollaborationError(
                "review_missing", "A current independent pass and resolved findings are required.", 409
            )
        return valid[-1]

    def claim_engineering_job(self, worker_id, process_info=None):
        from .recovery_guard import assert_workspace_writable

        assert_workspace_writable(self.project_root)
        worker_id = text(worker_id, "worker_id", max_length=160)

        def action(connection):
            for row in connection.execute(
                "SELECT job_id FROM engineering_jobs WHERE status='queued' ORDER BY rowid"
            ).fetchall():
                job = self._job(connection, row[0])
                aggregate = self._aggregate(connection, job["task_id"])
                try:
                    binding = self._approval_binding(connection, job["task_id"])
                    if (
                        binding != job["approval_binding"]
                        or job["current_delivery_id"] != aggregate["current_delivery_id"]
                    ):
                        raise CollaborationError(
                            "engineering_binding_changed", "Queued engineering input changed.", 409
                        )
                    task = self._read(connection, "tasks", job["task_id"])
                    if not (job["action"] == "rollback" and task.get("completion_kind") == "engineering_delivery"):
                        self._ensure_open(task)
                    reservation = reserve_stage(connection, job["task_id"], job["action"])
                except CollaborationError as error:
                    job.update({"status": "blocked", "reason": error.code})
                    if error.code == "engineering_budget_exhausted":
                        aggregate["state"] = "needs_decision"
                    self._save_job(connection, job)
                    self._engineering_event(
                        connection,
                        aggregate,
                        "job_blocked",
                        {"job_id": job["job_id"], "reason": error.code},
                        f"worker:{worker_id}",
                        _id("check"),
                    )
                    continue
                now = _now()
                job.update(
                    {
                        "status": "running",
                        "run_id": _id("erun"),
                        "worker_id": worker_id,
                        "process_info": _clean(process_info),
                        "started_at": now,
                        "executed": None,
                        **reservation,
                    }
                )
                run = {
                    "run_id": job["run_id"],
                    "task_id": job["task_id"],
                    "job_id": job["job_id"],
                    "action": job["action"],
                    "status": "running",
                    "approval_binding": job["approval_binding"],
                    "started_at": now,
                    "process_info": job["process_info"],
                    "executed": None,
                    "version": 1,
                    "budget_reservation_seconds": reservation["budget_reservation_seconds"],
                    "timeout_seconds": reservation["timeout_seconds"],
                    "recovery_exempt": reservation["recovery_exempt"],
                }
                self._insert(connection, "runs", run)
                self._save_job(connection, job)
                aggregate["state"] = "running"
                self._engineering_event(
                    connection,
                    aggregate,
                    "job_claimed",
                    {"job_id": job["job_id"], "run_id": job["run_id"]},
                    f"worker:{worker_id}",
                    _id("claim"),
                )
                job["current_delivery"] = (
                    self._record(connection, "deliveries", job["current_delivery_id"])
                    if job["current_delivery_id"]
                    else None
                )
                job["workspace"] = aggregate["workspace"]
                if job["payload"].get("experiment_id"):
                    job["experiment"] = self._record(connection, "experiments", job["payload"]["experiment_id"])
                    job["payload"]["experiment"] = job["experiment"]
                if job["action"] == "rollback":
                    job["payload"]["delivery"] = self._record(
                        connection, "deliveries", job["payload"]["delivery_id"], job["task_id"]
                    )
                return job
            return None

        return self._worker_write(action)

    def append_engineering_event(self, job_id, event):
        if not isinstance(event, dict):
            raise CollaborationError("invalid_event", "Engineering event must be an object.")
        clean = _clean(event)

        def action(connection):
            job = self._job(connection, job_id)
            if clean.get("type") == "conversation.child_queued":
                for field in ("conversation_job_id", "conversation_session_id"):
                    if field in clean:
                        job[field] = text(clean[field], field, max_length=160)
                self._save_job(connection, job)
            aggregate = self._aggregate(connection, job["task_id"])
            self._engineering_event(
                connection,
                aggregate,
                "runner_event",
                {"job_id": job_id, "event": clean},
                f"worker:{job.get('worker_id')}",
                _id("event"),
            )
            return job

        return self._worker_write(action)

    def _lease(self, connection, workspace_id):
        row = connection.execute(
            "SELECT data_json FROM engineering_leases WHERE workspace_id=?", (workspace_id,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _save_lease(connection, lease):
        connection.execute(
            "INSERT INTO engineering_leases VALUES(?,?,?,?,?,?) ON CONFLICT(workspace_id) DO UPDATE SET job_id=excluded.job_id,fencing_token=excluded.fencing_token,state=excluded.state,data_json=excluded.data_json",
            (
                lease["workspace_id"],
                lease["task_id"],
                lease["job_id"],
                lease["fencing_token"],
                lease["state"],
                canonical_json(_clean(lease)),
            ),
        )

    def acquire_lease(self, task_id, job_id, holder, process_info=None):
        def action(connection):
            job = self._job(connection, job_id)
            if job["task_id"] != task_id or job["status"] != "running":
                raise CollaborationError("invalid_lease_job", "A running job of this task must own the workspace.", 409)
            if self._approval_binding(connection, task_id) != job["approval_binding"]:
                raise CollaborationError("approval_binding_changed", "The running approval binding changed.", 409)
            workspace_id = "ews_" + hashlib.sha256(task_id.encode()).hexdigest()[:24]
            previous = self._lease(connection, workspace_id)
            if previous and previous["state"] != "released":
                if previous["job_id"] == job_id and previous["holder"] == holder and previous["state"] == "active":
                    return previous
                raise CollaborationError(
                    "workspace_leased", "Existing workspace ownership must be confirmed stopped before takeover.", 409
                )
            lease = {
                "workspace_id": workspace_id,
                "task_id": task_id,
                "job_id": job_id,
                "holder": text(holder, "holder", max_length=160),
                "fencing_token": (previous["fencing_token"] if previous else 0) + 1,
                "state": "active",
                "process_info": _clean(process_info),
                "heartbeat_at": _now(),
                "created_at": _now(),
            }
            self._save_lease(connection, lease)
            aggregate = self._aggregate(connection, task_id)
            self._engineering_event(
                connection,
                aggregate,
                "lease_acquired",
                {"workspace_id": workspace_id, "job_id": job_id, "fence": lease["fencing_token"]},
                f"worker:{holder}",
                _id("lease"),
            )
            return lease

        return self._worker_write(action)

    def _assert_lease(self, connection, lease):
        if not isinstance(lease, dict):
            raise CollaborationError("invalid_lease", "A persisted lease is required.", 409)
        current = self._lease(connection, lease.get("workspace_id"))
        if (
            not current
            or current["state"] != "active"
            or any(current.get(field) != lease.get(field) for field in ("task_id", "job_id", "holder", "fencing_token"))
        ):
            raise CollaborationError("lease_fenced", "The workspace lease is not the current active fence.", 409)
        job = self._job(connection, current["job_id"])
        if job["status"] != "running" or self._approval_binding(connection, job["task_id"]) != job["approval_binding"]:
            raise CollaborationError("lease_fenced", "Job state or approved content changed; stop before writing.", 409)
        return current

    def assert_lease(self, lease):
        with self._connection() as connection:
            connection.execute("BEGIN")
            return self._assert_lease(connection, lease)

    def bind_lease_process(self, lease, process_info):
        if not isinstance(process_info, dict) or type(process_info.get("pid")) is not int:
            raise CollaborationError("invalid_process", "Bind an actual process identity to the lease.")

        def action(connection):
            current = self._assert_lease(connection, lease)
            current.update({"process_info": _clean(process_info), "heartbeat_at": _now()})
            processes = current.setdefault("processes", [])
            identity = _clean(process_info)
            if identity not in processes:
                processes.append(identity)
            self._save_lease(connection, current)
            job = self._job(connection, current["job_id"])
            job["execution_process_info"] = current["process_info"]
            job["execution_processes"] = processes
            self._save_job(connection, job)
            return current

        return self._worker_write(action)

    def release_lease(self, lease, confirmed_stopped=True):
        def action(connection):
            current = self._lease(connection, lease.get("workspace_id"))
            if not current or any(
                current.get(field) != lease.get(field) for field in ("job_id", "holder", "fencing_token")
            ):
                raise CollaborationError("lease_fenced", "Cannot release another workspace owner.", 409)
            if current["state"] == "released":
                return current
            stopped = confirmed_stopped is True and not self._live_processes(current.get("processes", []))
            current["state"] = "released" if stopped else "unknown"
            current["heartbeat_at"] = _now()
            self._save_lease(connection, current)
            return current

        return self._worker_write(action)

    @staticmethod
    def _live_processes(processes):
        from .worker_runtime import recorded_process_check

        # The historical method name also covers identities that cannot be
        # checked: uncertainty must retain the fence, never free the workspace.
        if not isinstance(processes, list):
            return [{"identity_unverified": True}]
        return [recorded for recorded in processes if not recorded_process_check(recorded)["stopped"]]

    def _artifact(self, artifact):
        if not isinstance(artifact, dict) or not {"artifact_id", "kind", "path", "sha256", "size_bytes"} <= set(
            artifact
        ):
            raise CollaborationError("evidence_missing", "A complete finalized artifact descriptor is required.", 409)
        relative = text(artifact["path"], "artifact.path", max_length=2048).replace("\\", "/")
        if Path(relative).is_absolute() or re.match(r"^[A-Za-z]:", relative) or ".." in relative.split("/"):
            raise CollaborationError("evidence_unsafe", "Evidence must use confined project-relative paths.", 409)
        path = self.project_root / relative
        evidence_root = self.root / "engineering_evidence"
        try:
            path.resolve().relative_to(evidence_root.resolve())
            current = path
            while current != self.project_root:
                info = current.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise ValueError("linked evidence")
                current = current.parent
            if (
                not path.is_file()
                or type(artifact["size_bytes"]) is not int
                or not 0 <= artifact["size_bytes"] <= 16_777_216
            ):
                raise ValueError("invalid file")
            if (
                path.stat().st_size != artifact["size_bytes"]
                or not _HASH.fullmatch(str(artifact["sha256"]))
                or hashlib.sha256(path.read_bytes()).hexdigest() != artifact["sha256"]
            ):
                raise ValueError("changed evidence")
        except (OSError, ValueError) as error:
            raise CollaborationError(
                "evidence_changed", "Required finalized evidence is missing, unsafe or changed.", 409
            ) from error
        return artifact

    def _verify_delivery(self, connection, aggregate, delivery, binding):
        from .engineering_workspace import delivery_bundle_hash, digest

        required = {
            "delivery_id",
            "task_id",
            "baseline_commit",
            "tree_hash",
            "manifest_hash",
            "code_hash",
            "data_hash",
            "config_hash",
            "environment_hash",
            "command_registry_hash",
            "delivery_bundle_hash",
            "approval_binding",
            "manifest",
        }
        if (
            not isinstance(delivery, dict)
            or not required <= set(delivery)
            or delivery["task_id"] != aggregate["task_id"]
            or delivery["approval_binding"] != binding
        ):
            raise CollaborationError(
                "delivery_invalid", "Delivery must bind the actual task and approved content.", 409
            )
        for field in (
            "tree_hash",
            "manifest_hash",
            "code_hash",
            "data_hash",
            "config_hash",
            "environment_hash",
            "command_registry_hash",
            "delivery_bundle_hash",
        ):
            if not _HASH.fullmatch(str(delivery[field])):
                raise CollaborationError(
                    "delivery_invalid", "All delivery fingerprints must be actual SHA-256 values.", 409
                )
        if (
            delivery["delivery_bundle_hash"] != delivery_bundle_hash(delivery)
            or delivery["manifest_hash"] != digest(delivery["manifest"])
            or delivery["tree_hash"] != digest(delivery["manifest"])
        ):
            raise CollaborationError("delivery_invalid", "Delivery fingerprint does not match its material.", 409)
        manifest = delivery["manifest"]
        from .pilot_registry import allowed_paths

        if self._pilot(aggregate.get("workspace")) and delivery.get("adapter_id") != aggregate["workspace"]["adapter_id"]:
            raise CollaborationError("delivery_invalid", "Pilot delivery must retain its registered adapter identity.", 409)
        code_path = allowed_paths((aggregate.get("workspace") or {}).get("adapter_id", "recoverable_sample_v1"))[0]
        if (
            not isinstance(manifest, dict)
            or delivery["code_hash"] != manifest.get(code_path, {}).get("sha256")
            or delivery["data_hash"] != manifest.get("data.json", {}).get("sha256")
            or delivery["config_hash"] != manifest.get("config.json", {}).get("sha256")
        ):
            raise CollaborationError(
                "delivery_invalid", "Code, data and configuration hashes must match actual manifest files.", 409
            )
        if aggregate["current_delivery_id"]:
            previous = self._record(connection, "deliveries", aggregate["current_delivery_id"], aggregate["task_id"])
            changed = {
                path
                for path in set(previous["manifest"]) | set(manifest)
                if previous["manifest"].get(path) != manifest.get(path)
            }
            if changed - {code_path}:
                raise CollaborationError(
                    "scope_violation", "Only the registered approved source file may differ in this workspace.", 409
                )
        return delivery

    def _live_delivery(self, aggregate, delivery):
        """Check all files, including additions, without executing target code."""
        from .engineering_workspace import digest

        workspace = aggregate.get("workspace") or {}
        from .recovery_guard import map_recovery_path

        try:
            root = map_recovery_path(self.project_root, workspace.get("root") or workspace.get("path") or "")
        except CollaborationError:
            return False
        try:
            root.resolve().relative_to((self.root / "engineering_workspaces").resolve())
            manifest = {}
            for directory, dirs, names in os.walk(root, followlinks=False):
                parent = Path(directory)
                dirs[:] = [
                    name for name in dirs if not (parent == root and name in {".git", ".model_committee_backups"})
                ]
                for name in dirs:
                    info = (parent / name).lstat()
                    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                        return False
                for name in names:
                    path = parent / name
                    info = path.lstat()
                    if (
                        not path.is_file()
                        or stat.S_ISLNK(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & 0x400
                        or info.st_size > 16_777_216
                    ):
                        return False
                    raw = path.read_bytes()
                    try:
                        raw.decode("utf-8")
                        binary = b"\0" in raw
                    except UnicodeError:
                        binary = True
                    manifest[path.relative_to(root).as_posix()] = {
                        "kind": "file",
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "size": len(raw),
                        "binary": binary,
                    }
            return bool(manifest) and digest(manifest) == delivery["tree_hash"] and manifest == delivery["manifest"]
        except (OSError, ValueError, KeyError):
            return False

    def _model_source(self, connection, job, report, role):
        child_id = report.get("conversation_job_id") or job.get("conversation_job_id")
        child = self._conv(connection, "conversation_jobs", child_id)
        session = self._conv(connection, "agent_sessions", child["session_id"])
        run = self._conv(connection, "conversation_runs", child["run_id"]) if child.get("run_id") else {}
        if (
            child["task_id"] != job["task_id"]
            or child["status"] != "completed"
            or child.get("executed") is not True
            or session["role"] != role
            or session["profile_id"] != report.get("profile_id")
            or session["fingerprint"] != report.get("profile_fingerprint")
            or report.get("profile_id") != job.get("profile_snapshot", {}).get("profile_id")
            or report.get("profile_fingerprint") != job.get("profile_snapshot", {}).get("fingerprint")
            or (job.get("conversation_job_id") and child_id != job["conversation_job_id"])
            or redact(str(run.get("text") or "")).strip() != str(report.get("raw_report") or "").strip()
        ):
            raise CollaborationError(
                "model_report_unverified", "A matching completed role run and original report are required.", 409
            )
        return child

    @staticmethod
    def _parse_report(raw_report, schema, bundle_hash):
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result

        try:
            report = json.loads(raw_report, object_pairs_hook=unique)
            if (
                not isinstance(report, dict)
                or report.get("schema") != schema
                or report.get("delivery_bundle_hash") != bundle_hash
                or report.get("verdict") not in {"pass", "rework", "needs_decision", "unverified"}
                or not str(report.get("summary") or "").strip()
            ):
                raise ValueError("report contract mismatch")
            return report
        except (ValueError, TypeError) as error:
            raise CollaborationError(
                "report_invalid", "Structured report is invalid or bound to different material.", 409
            ) from error

    def _validation_result(self, connection, aggregate, job, result, artifacts):
        value = result.get("validation")
        if not isinstance(value, dict):
            raise CollaborationError("validation_missing", "A program-produced validation receipt is required.", 409)
        delivery = self._current_delivery(connection, aggregate, value.get("delivery_id"))
        command = {"run_tests": ("tests", "unit_tests_v1"), "run_backtest": ("backtest", "synthetic_backtest_v1")}[
            job["action"]
        ]
        if self._pilot(aggregate["workspace"]):
            from .pilot_registry import engineering_pilot_policy

            if job["action"] != "run_tests":
                raise CollaborationError("backtest_not_applicable", "The engineering pilot cannot register a research backtest.", 409)
            command = ("tests", engineering_pilot_policy(aggregate["workspace"]["adapter_id"])["command_id"])
        if (
            value.get("delivery_bundle_hash") != delivery["delivery_bundle_hash"]
            or (value.get("kind"), value.get("command_id")) != command
        ):
            raise CollaborationError(
                "validation_binding_mismatch", "Validation must match the fixed delivery and registered command.", 409
            )
        if (
            not _HASH.fullmatch(str(value.get("argv_fingerprint")))
            or not value.get("started_at")
            or not value.get("finished_at")
            or type(value.get("exit_code")) is not int
        ):
            raise CollaborationError(
                "validation_incomplete", "Validation must retain command, times and an integer exit status.", 409
            )
        for field in ("stdout", "stderr"):
            descriptor = value.get(field)
            self._artifact(descriptor)
            if descriptor not in artifacts:
                raise CollaborationError(
                    "evidence_missing", "Validation log is not in the finalized artifact manifest.", 409
                )
        if value.get("result_artifact"):
            self._artifact(value["result_artifact"])
            if value["result_artifact"] not in artifacts:
                raise CollaborationError("evidence_missing", "Result artifact is not in the finalized manifest.", 409)
        if not self._live_delivery(aggregate, delivery):
            raise CollaborationError("workspace_changed", "Fixed code or data changed before result registration.", 409)
        verified = (
            value.get("tree_stopped") is True
            and result.get("tree_stopped") is True
            and value.get("output_complete") is True
            and result.get("executed") is True
            and value.get("before_tree_hash") == value.get("after_tree_hash") == delivery["tree_hash"]
        )
        passed = value["exit_code"] == 0 and verified and result["status"] == "succeeded"
        if self._pilot(aggregate["workspace"]):
            passed = self._check_pilot_validation(connection, aggregate, delivery, value, artifacts, job) and passed
        record = {
            **value,
            "validation_id": text(value.get("validation_id"), "validation_id", max_length=160),
            "task_id": job["task_id"],
            "job_id": job["job_id"],
            "run_id": job["run_id"],
            "approval_binding": job["approval_binding"],
            "status": "passed" if passed else "failed",
            "verification_status": "verified" if verified else "unverified",
            "artifacts": artifacts,
            "created_at": _now(),
        }
        if self._pilot(aggregate["workspace"]):
            record["research_result"] = "not_applicable"
            record["backtest_applicable"] = False
            record["backtest_not_applicable_reason"] = "Fixed synthetic engineering checks; no market data, research experiment or returns are computed."
            aggregate["research_result"] = "not_applicable"
        if command[0] == "backtest":
            experiment = self._record(connection, "experiments", value.get("experiment_id"), job["task_id"])
            if experiment["experiment_id"] != job["payload"].get("experiment_id") or experiment[
                "experiment_id"
            ] != aggregate.get("current_experiment_id"):
                raise CollaborationError(
                    "experiment_mismatch", "Backtest must use the explicitly registered current experiment.", 409
                )
            if not value.get("result_artifact"):
                raise CollaborationError(
                    "backtest_result_missing", "Backtest must retain its objective result artifact.", 409
                )
            path = self.project_root / value["result_artifact"]["path"]
            try:
                objective = json.loads(path.read_text(encoding="utf-8"))
                if (
                    objective.get("data_hash") != delivery["data_hash"]
                    or objective.get("config_hash") != delivery["config_hash"]
                    or type(objective.get("hypothesis_supported")) is not bool
                ):
                    raise ValueError("objective data mismatch")
            except (ValueError, OSError, AttributeError) as error:
                raise CollaborationError(
                    "backtest_result_invalid",
                    "Objective backtest result does not match frozen data and configuration.",
                    409,
                ) from error
            oracle = self._check_oracle(aggregate, delivery, value, artifacts)
            record["oracle_status"] = "passed" if oracle["matched"] else "failed"
            record["oracle_receipt"] = oracle
            if not oracle["matched"]:
                passed = False
                record["status"] = "failed"
                record["research_result"] = "invalid_implementation"
                aggregate["research_result"] = "unknown"
            elif passed:
                record["research_result"] = "positive" if oracle["expected"]["hypothesis_supported"] else "negative"
                aggregate["research_result"] = record["research_result"]
            else:
                record["research_result"], aggregate["research_result"] = "unverified", "unknown"
        self._insert(connection, "validations", record)
        aggregate["state"] = "validated" if passed else "validation_failed"
        aggregate["engineering_result"] = "unverified"
        return record

    def _check_pilot_validation(self, connection, aggregate, delivery, validation, artifacts, job=None):
        from .pilot_validation import check_isolation_receipt, check_pilot_result

        objective_artifact = validation.get("result_artifact")
        isolation_artifact = validation.get("isolation_artifact")
        for descriptor in (objective_artifact, isolation_artifact, validation.get("stdout")):
            self._artifact(descriptor)
            if descriptor not in artifacts:
                raise CollaborationError("pilot_evidence_missing", "Pilot objective, isolation and stdout must be finalized artifacts.", 409)
        if isolation_artifact.get("kind") != "execution_isolation":
            raise CollaborationError("pilot_isolation_unverified", "The native isolation observation requires its own parent-written artifact.", 409)
        try:
            objective = json.loads((self.project_root / objective_artifact["path"]).read_text(encoding="utf-8"))
            stdout = json.loads((self.project_root / validation["stdout"]["path"]).read_text(encoding="utf-8"))
            isolation = json.loads((self.project_root / isolation_artifact["path"]).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as error:
            raise CollaborationError("pilot_evidence_invalid", "Pilot evidence must retain unambiguous structured program output.", 409) from error
        if canonical_json(objective) != canonical_json(stdout) or canonical_json(isolation) != canonical_json(validation.get("isolation_receipt")):
            raise CollaborationError("pilot_evidence_invalid", "Pilot result and isolation summaries do not match their actual artifacts.", 409)
        job = job or self._job(connection, validation["job_id"])
        check_isolation_receipt(isolation, process_info=validation.get("process_info"), recorded_processes=job.get("execution_processes"))
        if (
            validation.get("environment_hash") != delivery["environment_hash"]
            or validation.get("command_registry_hash") != delivery["command_registry_hash"]
            or validation.get("data_hash") != delivery["data_hash"]
            or validation.get("config_hash") != delivery["config_hash"]
        ):
            raise CollaborationError("pilot_input_mismatch", "Pilot receipt is bound to different frozen inputs or runtime policy.", 409)
        return check_pilot_result(objective, delivery=delivery, exit_code=validation["exit_code"],
                                  adapter_id=aggregate["workspace"]["adapter_id"])

    def _check_oracle(self, aggregate, delivery, validation, artifacts):
        from .engineering_oracle import verify_backtest_output

        objective_artifact = validation.get("result_artifact")
        oracle_artifact = validation.get("oracle_artifact")
        self._artifact(objective_artifact)
        self._artifact(oracle_artifact)
        if objective_artifact not in artifacts or oracle_artifact not in artifacts:
            raise CollaborationError(
                "oracle_required",
                "Objective and independently recomputed oracle receipts must be finalized artifacts.",
                409,
            )
        from .recovery_guard import map_recovery_path

        root = map_recovery_path(self.project_root, aggregate["workspace"].get("root") or aggregate["workspace"].get("path"))
        try:
            data_raw, config_raw = (root / "data.json").read_bytes(), (root / "config.json").read_bytes()
            if (
                hashlib.sha256(data_raw).hexdigest() != delivery["data_hash"]
                or hashlib.sha256(config_raw).hexdigest() != delivery["config_hash"]
            ):
                raise ValueError("frozen input mismatch")
            actual = json.loads((self.project_root / objective_artifact["path"]).read_text(encoding="utf-8"))
            stored_receipt = json.loads((self.project_root / oracle_artifact["path"]).read_text(encoding="utf-8"))
            receipt = verify_backtest_output(
                actual,
                json.loads(data_raw),
                json.loads(config_raw),
                data_hash=delivery["data_hash"],
                config_hash=delivery["config_hash"],
                objective_sha256=objective_artifact["sha256"],
            )
            if canonical_json(stored_receipt) != canonical_json(receipt):
                raise ValueError("oracle receipt mismatch")
            return receipt
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CollaborationError(
                "oracle_required",
                "Independent backtest oracle is missing, inconsistent or bound to other frozen inputs.",
                409,
            ) from error

    def _review_result(self, connection, aggregate, job, result, artifacts):
        value = result.get("review")
        if not isinstance(value, dict):
            raise CollaborationError("review_missing", "Keep the original independent structured model report.", 409)
        delivery = self._current_delivery(connection, aggregate, value.get("delivery_id"))
        self._model_source(connection, job, value, "reviewer")
        report = self._parse_report(
            value.get("raw_report"), "phoenix_engineering_review_v1", delivery["delivery_bundle_hash"]
        )
        views = self._view(connection, job["task_id"])
        known_validations = {
            item["validation_id"]: item
            for item in views["validations"]
            if not item["stale"]
            or (
                report["verdict"] != "pass"
                and item["stale_reasons"]
                and set(item["stale_reasons"]) <= {"oracle_required"}
            )
        }
        evidence = report.get("evidence_refs")
        findings = report.get("findings")
        resolved = report.get("resolved_finding_ids")
        if (
            not isinstance(evidence, list)
            or not evidence
            or any(not isinstance(item, str) or item not in known_validations for item in evidence)
            or not isinstance(findings, list)
            or not isinstance(resolved, list)
        ):
            raise CollaborationError(
                "review_evidence_invalid",
                "Review must cite current actual validation and enumerate findings/resolutions.",
                409,
            )
        old = {item["finding_id"]: item for item in self._records(connection, "findings", job["task_id"])}
        if len(set(resolved)) != len(resolved) or any(identifier not in old for identifier in resolved):
            raise CollaborationError(
                "finding_resolution_invalid", "Resolved findings must reference stable recorded IDs.", 409
            )
        if report["verdict"] == "pass":
            required = self._require_validation(connection, aggregate)
            if not {item["validation_id"] for item in required} <= set(evidence):
                raise CollaborationError(
                    "review_evidence_incomplete", "A pass must cite matching real tests and backtest.", 409
                )
        seen = set()
        review_id = text(value.get("review_id"), "review_id", max_length=160)
        for raw in findings:
            raw = checked_payload(
                raw, {"finding_id", "severity", "title", "path", "description", "expected_change", "evidence_refs"}
            )
            identifier = text(raw.get("finding_id"), "finding_id", max_length=160)
            if identifier in seen or raw.get("severity") not in {"blocker", "major", "minor"}:
                raise CollaborationError(
                    "finding_invalid", "Finding IDs and severity must be explicit and unique.", 409
                )
            seen.add(identifier)
            refs = raw.get("evidence_refs")
            if not isinstance(refs, list) or not refs or any(ref not in known_validations for ref in refs):
                raise CollaborationError(
                    "finding_evidence_invalid", "Findings must cite matching objective validation.", 409
                )
            finding = {
                **raw,
                "task_id": job["task_id"],
                "review_id": review_id,
                "delivery_id": delivery["delivery_id"],
                "status": "open",
                "created_at": _now(),
            }
            for field in ("title", "path", "description", "expected_change"):
                finding[field] = text(raw.get(field), field)
            if identifier in old:
                if old[identifier]["task_id"] != job["task_id"]:
                    raise CollaborationError("finding_collision", "Finding ID belongs to another task.", 409)
                self._update_mutable(connection, "findings", finding)
            else:
                self._insert(connection, "findings", finding)
        for identifier in resolved:
            finding = old[identifier]
            if identifier in seen or finding.get("status") not in {
                "fixed_reported",
                "disputed",
                "needs_decision",
                "open",
            }:
                raise CollaborationError(
                    "finding_resolution_invalid", "A finding cannot be both open and resolved in this review.", 409
                )
            if finding.get("delivery_id") == delivery["delivery_id"]:
                self._require_additional_evidence(connection, aggregate, finding, delivery, evidence)
            else:
                self._require_validation(connection, aggregate)
            finding.update(
                {
                    "status": "resolved",
                    "resolved_review_id": review_id,
                    "resolved_delivery_id": delivery["delivery_id"],
                    "resolved_at": _now(),
                }
            )
            self._update_mutable(connection, "findings", finding)
        if report["verdict"] == "pass" and (
            findings
            or any(item.get("status") != "resolved" for item in self._records(connection, "findings", job["task_id"]))
        ):
            raise CollaborationError("findings_unresolved", "A pass cannot silently drop unresolved findings.", 409)
        record = {
            **value,
            **report,
            "review_id": review_id,
            "task_id": job["task_id"],
            "job_id": job["job_id"],
            "run_id": job["run_id"],
            "delivery_id": delivery["delivery_id"],
            "approval_binding": job["approval_binding"],
            "validation_ids": evidence,
            "artifacts": artifacts,
            "created_at": _now(),
        }
        self._insert(connection, "reviews", record)
        aggregate["state"] = "reviewed" if report["verdict"] == "pass" else "rework_required"
        aggregate["engineering_result"] = "unverified"
        return record

    def _acceptance_result(self, connection, aggregate, job, result, artifacts):
        value = result.get("acceptance")
        if not isinstance(value, dict):
            raise CollaborationError(
                "acceptance_missing", "Keep the original criterion-by-criterion model report.", 409
            )
        delivery = self._current_delivery(connection, aggregate, value.get("delivery_id"))
        self._model_source(connection, job, value, "acceptor")
        report = self._parse_report(
            value.get("raw_report"), "phoenix_engineering_acceptance_v1", delivery["delivery_bundle_hash"]
        )
        review = self._require_review(connection, aggregate)
        validations = self._require_validation(connection, aggregate)
        if report.get("review_id") != review["review_id"]:
            raise CollaborationError(
                "acceptance_review_stale", "Acceptance must cite the current qualified independent review.", 409
            )
        plan = self._active_plan(connection, self._read(connection, "tasks", job["task_id"]))
        criteria = report.get("criteria")
        if not isinstance(criteria, list) or len(criteria) != len(plan["content"]["acceptance_criteria"]):
            raise CollaborationError(
                "criteria_incomplete", "Cover every approved acceptance criterion exactly once.", 409
            )
        allowed = {review["review_id"], *(item["validation_id"] for item in validations)}
        seen, cited = set(), set()
        for criterion in criteria:
            criterion = checked_payload(criterion, {"criterion_index", "status", "evidence_refs", "reason"})
            index = criterion.get("criterion_index")
            refs = criterion.get("evidence_refs")
            if (
                type(index) is not int
                or index not in range(len(criteria))
                or index in seen
                or criterion.get("status") not in {"met", "not_met", "unverified"}
                or not isinstance(refs, list)
                or not refs
                or any(ref not in allowed for ref in refs)
            ):
                raise CollaborationError(
                    "criterion_invalid",
                    "Criterion indices, evidence and statuses must match current approved material.",
                    409,
                )
            text(criterion.get("reason"), "reason")
            seen.add(index)
            cited.update(refs)
        passed = (
            report["verdict"] == "pass"
            and all(item["status"] == "met" for item in criteria)
            and allowed <= cited
            and self._live_delivery(aggregate, delivery)
        )
        record = {
            **value,
            **report,
            "acceptance_id": text(value.get("acceptance_id"), "acceptance_id", max_length=160),
            "task_id": job["task_id"],
            "job_id": job["job_id"],
            "run_id": job["run_id"],
            "approval_binding": job["approval_binding"],
            "validation_ids": [item["validation_id"] for item in validations],
            "verdict": "pass" if passed else ("unverified" if report["verdict"] == "pass" else report["verdict"]),
            "artifacts": artifacts,
            "created_at": _now(),
        }
        self._insert(connection, "acceptances", record)
        aggregate["state"], aggregate["engineering_result"] = (
            ("completed", "passed") if passed else ("acceptance_pending", "unverified")
        )
        if passed:
            task = self._read(connection, "tasks", job["task_id"])
            task.update(
                {
                    "status": "completed",
                    "completion_kind": "engineering_delivery",
                    "engineering_result": "passed",
                    "research_result": aggregate["research_result"],
                    "release_authorized": False,
                    "completed_at": _now(),
                    "blocked_reasons": [],
                }
            )
            self._bump(task)
            self._save(connection, "tasks", task)
        return record

    def finish_engineering_job(self, job_id, resultdict):
        if not isinstance(resultdict, dict) or resultdict.get("status") not in {
            "succeeded",
            "failed",
            "state_unknown",
            "blocked",
        }:
            raise CollaborationError("invalid_engineering_result", "A structured executor terminal result is required.")
        result = _clean(resultdict)

        def action(connection):
            job = self._job(connection, job_id)
            if job["status"] in _FINAL_JOBS:
                return job
            if job["status"] != "running" or not job.get("run_id"):
                raise CollaborationError("invalid_job_state", "Only a claimed engineering run can finish.", 409)
            aggregate = self._aggregate(connection, job["task_id"])
            status, reason = result["status"], str(result.get("reason") or "")
            artifacts = result.get("artifacts", [])
            promoted = {}
            connection.execute("SAVEPOINT engineering_result")
            try:
                if self._approval_binding(connection, job["task_id"]) != job["approval_binding"]:
                    raise CollaborationError(
                        "approval_binding_changed", "Old run results cannot satisfy newly approved work.", 409
                    )
                if not isinstance(artifacts, list):
                    raise CollaborationError("evidence_invalid", "Finalized artifacts must be an array.", 409)
                for artifact in artifacts:
                    self._artifact(artifact)
                if status == "succeeded" and result.get("tree_stopped") is not True:
                    status, reason = "state_unknown", "Execution or process-tree termination is not confirmed."
                if status in {"succeeded", "failed"} and job["action"] in {
                    "prepare_workspace",
                    "apply_proposal",
                    "rollback",
                    "run_tests",
                    "run_backtest",
                }:
                    workspace_id = "ews_" + hashlib.sha256(job["task_id"].encode()).hexdigest()[:24]
                    ownership = self._lease(connection, workspace_id)
                    if not ownership or ownership["job_id"] != job_id or ownership["state"] != "released":
                        status, reason = "state_unknown", "Execution ownership or confirmed lease release is missing."
                if status in {"succeeded", "failed"}:
                    if job["action"] in {"prepare_workspace", "apply_proposal", "rollback"} and status == "succeeded":
                        workspace = result.get("workspace") or aggregate["workspace"]
                        if (
                            not isinstance(workspace, dict)
                            or workspace.get("task_id") != job["task_id"]
                            or workspace.get("workspace_id")
                            != "ews_" + hashlib.sha256(job["task_id"].encode()).hexdigest()[:24]
                        ):
                            raise CollaborationError(
                                "workspace_invalid", "Result must identify the managed task workspace.", 409
                            )
                        aggregate["workspace"] = workspace
                        plan = self._active_plan(connection, self._read(connection, "tasks", job["task_id"]))
                        adapter = self._adapter_for_plan(plan["content"])
                        from .pilot_registry import allowed_paths

                        if workspace.get("adapter_id", "recoverable_sample_v1") != adapter or workspace.get("allowed_paths") != list(allowed_paths(adapter)):
                            raise CollaborationError("workspace_invalid", "Workspace scope must match the registered adapter and exact approved paths.", 409)
                        if self._pilot(workspace) and (workspace.get("write_mode") != "proposal_apply" or workspace.get("agent_workspace_enabled") is not False):
                            raise CollaborationError("workspace_invalid", "Pilot writing remains service-applied approved patches only.", 409)
                        delivery = self._verify_delivery(
                            connection, aggregate, result.get("delivery"), job["approval_binding"]
                        )
                        if not self._live_delivery(aggregate, delivery):
                            raise CollaborationError(
                                "delivery_changed", "Delivery files do not match their fixed manifest.", 409
                            )
                        self._insert(
                            connection,
                            "deliveries",
                            {**delivery, "created_at": _now(), "job_id": job_id, "run_id": job["run_id"]},
                        )
                        aggregate.update(
                            {
                                "current_delivery_id": delivery["delivery_id"],
                                "state": "ready",
                                "engineering_result": "unverified",
                                "research_result": "not_applicable" if self._pilot(workspace) else "unknown",
                            }
                        )
                        promoted["delivery"] = delivery
                        if job["action"] == "rollback":
                            task = self._read(connection, "tasks", job["task_id"])
                            if task.get("completion_kind") == "engineering_delivery":
                                task.update(
                                    {
                                        "status": "ready",
                                        "completion_kind": None,
                                        "engineering_result": "unverified",
                                        "release_authorized": False,
                                    }
                                )
                                self._bump(task)
                                self._save(connection, "tasks", task)
                    elif job["action"] in {"run_tests", "run_backtest"}:
                        promoted["validation"] = self._validation_result(connection, aggregate, job, result, artifacts)
                    elif job["action"] == "request_review" and status == "succeeded":
                        promoted["review"] = self._review_result(connection, aggregate, job, result, artifacts)
                    elif job["action"] == "request_acceptance" and status == "succeeded":
                        promoted["acceptance"] = self._acceptance_result(connection, aggregate, job, result, artifacts)
                    elif job["action"] == "request_model_proposal" and status == "succeeded":
                        value = result.get("proposal")
                        if (
                            not isinstance(value, dict)
                            or value.get("base_delivery_id") != aggregate["current_delivery_id"]
                        ):
                            raise CollaborationError(
                                "proposal_invalid", "Model proposal must target the current fixed delivery.", 409
                            )
                        child = {
                            **result,
                            **value,
                            "raw_report": value.get("raw_report", result.get("raw_report")),
                            "profile_id": job["profile_snapshot"]["profile_id"],
                            "profile_fingerprint": job["profile_snapshot"]["fingerprint"],
                        }
                        # Keep an actual completed source run; do not treat patch text as execution proof.
                        self._model_source(connection, job, child, "implementer")
                        patch_text = text(value.get("patch_text"), "patch_text", max_length=500_000)
                        proposal = {
                            "proposal_id": _id("proposal"),
                            "task_id": job["task_id"],
                            "patch_text": patch_text,
                            "patch_hash": hashlib.sha256(patch_text.encode()).hexdigest(),
                            "base_delivery_id": aggregate["current_delivery_id"],
                            "source": "model_proposal",
                            "linked_finding_ids": value.get("linked_finding_ids", []),
                            "approval_binding": job["approval_binding"],
                            "conversation_job_id": child.get("conversation_job_id") or job.get("conversation_job_id"),
                            "created_at": _now(),
                            "created_by": "runner:" + child["profile_id"],
                        }
                        proposal["proposal_hash"] = content_hash(proposal)
                        self._insert(connection, "proposals", proposal)
                        aggregate.setdefault("proposal_decisions", {})[proposal["proposal_id"]] = {"status": "pending"}
                        aggregate["state"] = "proposal_pending"
                        promoted["proposal"] = proposal
                connection.execute("RELEASE engineering_result")
            except (CollaborationError, KeyError, TypeError, ValueError) as error:
                connection.execute("ROLLBACK TO engineering_result")
                connection.execute("RELEASE engineering_result")
                aggregate = self._aggregate(connection, job["task_id"])
                promoted = {}
                status, reason = "blocked", getattr(error, "code", "invalid_result_material")
            now = _now()
            settle_stage(
                connection, job, result,
                known_terminal=status != "state_unknown" and result.get("tree_stopped") is True
                and result.get("executed") is not None,
            )
            job.update(
                {
                    "status": status,
                    "reason": reason,
                    "executed": result.get("executed"),
                    "result": result,
                    "finished_at": now,
                    "artifacts": artifacts,
                    **promoted,
                }
            )
            if status in {"state_unknown", "blocked", "failed"}:
                aggregate["state"] = status
                aggregate["engineering_result"] = "unverified"
            if status == "state_unknown":
                workspace_id = "ews_" + hashlib.sha256(job["task_id"].encode()).hexdigest()[:24]
                lease = self._lease(connection, workspace_id)
                if lease and lease["job_id"] == job_id and lease["state"] != "released":
                    lease["state"] = "unknown"
                    self._save_lease(connection, lease)
            run = self._record(connection, "runs", job["run_id"])
            run.update(
                {
                    "status": status,
                    "executed": job["executed"],
                    "result": result,
                    "finished_at": now,
                    "version": run["version"] + 1,
                }
            )
            self._update_mutable(connection, "runs", run)
            self._save_job(connection, job)
            self._engineering_event(
                connection,
                aggregate,
                "job_finished",
                {
                    "job_id": job_id,
                    "status": status,
                    "reason": reason,
                    "record_ids": {key: value.get(key + "_id") for key, value in promoted.items()},
                },
                f"worker:{job.get('worker_id')}",
                _id("finish"),
            )
            return job

        return self._worker_write(action)

    def recover_engineering_jobs(self):
        def action(connection):
            recovered = []
            for row in connection.execute(
                "SELECT job_id FROM engineering_jobs WHERE status='running' ORDER BY rowid"
            ).fetchall():
                job = self._job(connection, row[0])
                job.update(
                    {
                        "status": "state_unknown",
                        "executed": None,
                        "reason": "Previous worker ended without a confirmed terminal result; no automatic replay.",
                    }
                )
                self._save_job(connection, job)
                run = self._record(connection, "runs", job["run_id"])
                run.update({"status": "state_unknown", "executed": None, "version": run["version"] + 1})
                self._update_mutable(connection, "runs", run)
                workspace_id = "ews_" + hashlib.sha256(job["task_id"].encode()).hexdigest()[:24]
                lease = self._lease(connection, workspace_id)
                if lease and lease["job_id"] == job["job_id"] and lease["state"] != "released":
                    lease["state"] = "unknown"
                    self._save_lease(connection, lease)
                aggregate = self._aggregate(connection, job["task_id"])
                aggregate["state"], aggregate["engineering_result"] = "state_unknown", "unverified"
                self._engineering_event(
                    connection,
                    aggregate,
                    "job_unknown",
                    {"job_id": job["job_id"], "reason": job["reason"]},
                    "worker:recovery",
                    _id("recover"),
                )
                recovered.append(job)
            return recovered

        return self._worker_write(action)

    def replay_resolve_unknown(self, job_id, reason, *, expected_version, actor, idempotency_key):
        reason = text(reason, "reason")
        return self.replay_command(
            "p3.resolve_unknown",
            {"job_id": job_id, "reason": reason, "expected_version": expected_version},
            actor=actor,
            idempotency_key=idempotency_key,
        )

    def resolve_unknown_job(
        self, job_id, process_check, reason, *, expected_version, actor, key=None, idempotency_key=None
    ):
        if bool(key) == bool(idempotency_key):
            raise CollaborationError("invalid_idempotency_key", "Provide exactly one idempotency key.")
        reason = text(reason, "reason")
        if (
            not isinstance(process_check, dict)
            or process_check.get("verified_stopped") is not True
            or not isinstance(process_check.get("checked_processes"), list)
        ):
            raise CollaborationError(
                "process_check_required", "Verified process checks are required before resolving an unknown job.", 409
            )

        def action(connection, actor, key):
            job = self._job(connection, job_id)
            aggregate = self._aggregate(connection, job["task_id"])
            self._engineering_cas(aggregate, expected_version)
            if job["status"] != "state_unknown" or job.get("resolved_at"):
                raise CollaborationError("not_unknown", "This job has no unresolved unknown outcome.", 409)
            workspace_id = "ews_" + hashlib.sha256(job["task_id"].encode()).hexdigest()[:24]
            lease = self._lease(connection, workspace_id)
            recorded = (
                lease.get("processes", [])
                if lease and lease["job_id"] == job_id
                else job.get("execution_processes", [])
            )
            if self._live_processes(recorded):
                raise CollaborationError(
                    "process_still_alive", "An old recorded process is still alive; takeover is forbidden.", 409
                )
            if recorded and not process_check["checked_processes"]:
                raise CollaborationError(
                    "process_check_incomplete", "Retain checks for the recorded execution processes.", 409
                )
            job.update(
                {
                    "resolved_at": _now(),
                    "resolved_by": actor,
                    "resolution": "abandoned_after_process_check",
                    "resolution_reason": reason,
                    "process_check": _clean(process_check),
                }
            )
            self._save_job(connection, job)
            if lease and lease["job_id"] == job_id:
                lease["state"] = "released"
                self._save_lease(connection, lease)
            aggregate["state"], aggregate["engineering_result"] = "needs_confirmation", "unverified"
            self._engineering_event(
                connection,
                aggregate,
                "unknown_resolved",
                {"job_id": job_id, "reason": reason, "process_check": process_check},
                actor,
                key,
            )
            return {"job": job, "engineering": self._view(connection, job["task_id"])}

        return self._write(
            "p3.resolve_unknown",
            {"job_id": job_id, "reason": reason, "expected_version": expected_version},
            actor,
            idempotency_key or key,
            action,
        )

    def read_handoff_snapshot(self, task_id):
        with self._connection() as connection:
            connection.execute("BEGIN")
            task = self._get_task(connection, task_id)
            project = self._get_project(connection, task["project_id"])
            count = connection.execute("SELECT COUNT(*) FROM events WHERE task_id=?", (task_id,)).fetchone()[0]
            events = self._events(connection, task_id=task_id, limit=max(count, 1))["events"]
            event_seq = connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
            result = {
                "task": task,
                "project": project,
                "events": events,
                "event_seq": event_seq,
            }
            conversation = self._conversation(connection, task_id)
            if any(conversation[field] for field in ("sessions", "messages", "jobs", "runs")):
                result["conversation"] = conversation
            engineering = self._view(connection, task_id)
            if engineering["version"] > 0:
                result["engineering"] = engineering
            connection.commit()
            return result
