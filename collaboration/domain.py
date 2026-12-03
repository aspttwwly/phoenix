"""Validation and redaction for the P1 manual collaboration workflow."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .redaction import redact

ROLES = {"planner", "implementer", "reviewer", "acceptor"}
REPORT_KINDS = {"implementation", "review", "acceptance", "research"}
VERDICTS = {"pass", "rework", "needs_decision", "unverified"}
TASK_STATUSES = {"planning", "ready", "implementing", "review_pending", "acceptance_pending", "completed"}
COMPLETION_KINDS = {"manual_record", "negative_research", "stopped"}


class CollaborationError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CollaborationError("invalid_json", "Record must contain finite JSON values.") from exc


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def text(value: Any, name: str, *, required: bool = True, max_length: int = 200_000) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise CollaborationError("invalid_field", f"{name} must be text.")
    clean = value.strip()
    if required and not clean:
        raise CollaborationError("invalid_field", f"{name} is required.")
    if len(clean) > max_length:
        raise CollaborationError("invalid_field", f"{name} exceeds the supported length.")
    return redact(clean)


def strings(value: Any, name: str, *, required: bool = False, paths: bool = False) -> list[str]:
    if value is None:
        value = []
    if not isinstance(value, list) or len(value) > 200:
        raise CollaborationError("invalid_field", f"{name} must be an array of at most 200 strings.")
    result = []
    for item in value:
        clean = text(item, name, max_length=2048)
        if paths:
            clean = clean.replace("\\", "/")
            if clean.startswith("/") or re.match(r"^[A-Za-z]:", clean) or ".." in clean.split("/"):
                raise CollaborationError("invalid_scope", f"{name} must use project-relative paths without traversal.")
        if clean not in result:
            result.append(clean)
    if required and not result:
        raise CollaborationError("invalid_field", f"{name} must not be empty.")
    return result


def payload(value: Any, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CollaborationError("invalid_payload", "Request payload must be an object.")
    if set(value) - allowed:
        raise CollaborationError(
            "unknown_field", "Request contains unsupported fields.", details={"fields": sorted(set(value) - allowed)}
        )
    if len(canonical_json(value).encode("utf-8")) > 1_000_000:
        raise CollaborationError("payload_too_large", "Request payload exceeds one megabyte.")
    return redact(value)


def goal_content(value: Any) -> dict[str, Any]:
    data = payload(value, {"objective", "success_criteria", "constraints"})
    return {
        "objective": text(data.get("objective"), "objective"),
        "success_criteria": strings(data.get("success_criteria"), "success_criteria", required=True),
        "constraints": strings(data.get("constraints"), "constraints"),
    }


def plan_content(value: Any) -> dict[str, Any]:
    data = payload(value, {"objective", "allowed_paths", "forbidden_paths", "acceptance_criteria", "steps"})
    allowed = strings(data.get("allowed_paths"), "allowed_paths", required=True, paths=True)
    forbidden = strings(data.get("forbidden_paths"), "forbidden_paths", paths=True)
    if set(allowed) & set(forbidden):
        raise CollaborationError("invalid_scope", "A path cannot be both allowed and forbidden.")
    return {
        "objective": text(data.get("objective"), "objective"),
        "allowed_paths": allowed,
        "forbidden_paths": forbidden,
        "acceptance_criteria": strings(data.get("acceptance_criteria"), "acceptance_criteria", required=True),
        "steps": strings(data.get("steps"), "steps"),
    }
