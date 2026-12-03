"""Owner-facing discussion operations; HTTP handlers never invoke a model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .domain import CollaborationError
from .domain import text as normalize_text


class ConversationService:
    def __init__(self, store, source_root: str | Path):
        self.store = store
        self.source_root = Path(source_root).resolve()

    def _profiles(self) -> list[dict[str, Any]]:
        from runners.profiles import load_profiles

        return load_profiles(self.source_root)

    def profiles(self) -> list[dict[str, Any]]:
        from runners.profiles import public_profile

        return [public_profile(profile) for profile in self._profiles()]

    def _profile(self, profile_id: str, role: str | None = None) -> dict[str, Any]:
        profile = next((item for item in self._profiles() if item.get("profile_id") == profile_id), None)
        if profile is None:
            raise CollaborationError("profile_not_found", "Discussion profile was not found.", 404)
        if not profile.get("enabled"):
            raise CollaborationError(
                "profile_unavailable", "Discussion profile is not ready.", 409,
                {"blocked_reasons": profile.get("blocked_reasons", [])},
            )
        if role is not None and role not in profile.get("roles", []):
            raise CollaborationError("profile_role_mismatch", "This profile cannot serve the selected role.", 409)
        if profile.get("capabilities", {}).get("read_only") != "supported":
            raise CollaborationError("permissions_unverified", "Discussion-only permissions are not verified.", 409)
        return profile

    @staticmethod
    def profile_snapshot(profile: dict[str, Any]) -> dict[str, Any]:
        fields = ("profile_id", "label", "runner", "model", "provider", "roles", "capabilities", "fingerprint")
        return {field: profile[field] for field in fields if field in profile}

    def get(self, task_id: str) -> dict[str, Any]:
        from .worker_runtime import worker_status

        result = self.store.get_conversation(task_id)
        result["worker"] = worker_status(self.store.project_root)
        result["profiles"] = self.profiles()
        return result

    def create_session(self, task_id: str, role: str, profile_id: str, **kwargs) -> dict[str, Any]:
        command = {
            "task_id": task_id, "role": role, "profile_id": profile_id, "replace_session_id": None,
            "reason": normalize_text(kwargs.get("reason", ""), "reason", required=False, max_length=4000),
            "expected_version": kwargs.get("expected_version"),
        }
        replay = self._replay("p2.create_agent_session", command, kwargs)
        if replay is not None:
            return replay
        profile = self._profile(profile_id, role)
        return self.store.create_agent_session(task_id, role, self.profile_snapshot(profile), **kwargs)

    def _replay(self, operation: str, request: dict[str, Any], arguments: dict[str, Any]):
        if not hasattr(self.store, "replay_command"):
            return None  # Fixed read/write doubles used by isolated service tests.
        return self.store.replay_command(
            operation, request, actor=arguments.get("actor"), idempotency_key=arguments.get("idempotency_key")
        )

    def _session(self, task_id: str, session_id: str) -> dict[str, Any]:
        session = next(
            (item for item in self.store.list_agent_sessions(task_id) if item.get("session_id") == session_id), None
        )
        if session is None:
            raise CollaborationError("session_not_found", "Role session was not found in this task.", 404)
        return session

    def send(self, task_id: str, session_id: str, text: str, **kwargs) -> dict[str, Any]:
        command = {
            "task_id": task_id, "session_id": session_id,
            "text": normalize_text(text, "text", max_length=200000), "expected_version": kwargs.get("expected_version"),
        }
        replay = self._replay("p2.enqueue_message", command, kwargs)
        if replay is not None:
            return replay
        session = self._session(task_id, session_id)
        profile_id = session.get("profile_id") or session.get("profile", {}).get("profile_id")
        profile = self._profile(profile_id, session["role"])
        original = session.get("profile_snapshot") or session.get("profile") or session
        if original.get("fingerprint") != profile.get("fingerprint"):
            raise CollaborationError(
                "profile_changed", "Profile changed; explicitly create a replacement session before sending.", 409
            )
        return self.store.enqueue_message(task_id, session_id, text, **kwargs)

    def recover(self, task_id: str, session_id: str, profile_id: str, **kwargs) -> dict[str, Any]:
        session = self._session(task_id, session_id)
        command = {
            "task_id": task_id, "role": session["role"], "profile_id": profile_id,
            "replace_session_id": session_id,
            "reason": normalize_text(kwargs.get("reason"), "reason", max_length=4000),
            "expected_version": kwargs.get("expected_version"),
        }
        replay = self._replay("p2.create_agent_session", command, kwargs)
        if replay is not None:
            return replay
        profile = self._profile(profile_id, session["role"])
        return self.store.create_agent_session(
            task_id, session["role"], self.profile_snapshot(profile), replace_session_id=session_id, **kwargs
        )

    def cancel(self, job_id: str, **kwargs) -> dict[str, Any]:
        return self.store.cancel_job(job_id, **kwargs)

    def resolve_unknown(self, job_id: str, **kwargs) -> dict[str, Any]:
        from .engineering_model_jobs import child_process_checks
        from .worker_runtime import recorded_process_check, worker_status

        reason = normalize_text(kwargs.get("reason"), "reason", max_length=4000)
        command = {"job_id": job_id, "decision": kwargs.get("decision", "abandon"),
                   "reason": reason, "expected_version": kwargs.get("expected_version")}
        replay = self._replay("p2.resolve_unknown", command, kwargs)
        if replay is not None:
            return replay
        job = self.store.get_conversation_job(job_id)
        worker = worker_status(self.store.project_root)
        if worker.get("active_job_id") == job_id and (
            worker.get("available") or not recorded_process_check(job.get("process_info"))["stopped"]
        ):
            raise CollaborationError("worker_still_busy", "The discussion worker may still own this turn; inspect it before recovery.", 409)
        checks = child_process_checks(self.store, job)
        if any(check.get("stopped") is not True for check in checks):
            raise CollaborationError("native_process_unverified", "The recorded native process tree is alive or unverified; replacement is blocked.", 409)
        return self.store.resolve_unknown(job_id, process_check={"verified_stopped": True, "checked_processes": checks}, **kwargs)

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self.store.get_conversation_job(job_id)

    def handoff(self, task_id: str) -> dict[str, Any]:
        from .handoff import build_handoff

        return build_handoff(self.store, task_id)

    def events(self, task_id: str, after_seq: int = 0, limit: int = 100) -> dict[str, Any]:
        self.store.get_task(task_id)
        return self.store.list_events(task_id=task_id, after_seq=after_seq, limit=limit)
