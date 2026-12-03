"""Strict receipts for the registered, non-research engineering pilot."""

from __future__ import annotations

import re

from .domain import CollaborationError

_SHA = re.compile(r"[0-9a-f]{64}\Z")


def check_pilot_result(objective, *, delivery, exit_code, adapter_id=None):
    from .pilot_registry import PILOT_ADAPTER_ID, engineering_pilot_policy

    policy = engineering_pilot_policy(adapter_id or delivery.get("adapter_id") or PILOT_ADAPTER_ID)

    def invalid():
        raise CollaborationError("pilot_result_invalid", "The actual pilot result must retain every registered check and its code binding.", 409)

    if (
        not isinstance(objective, dict)
        or objective.get("schema") != policy["result_schema"]
        or objective.get("command_id") != policy["command_id"]
        or objective.get("code_hash") != delivery["code_hash"]
        or type(objective.get("checks")) is not int
        or objective["checks"] != policy["check_count"]
        or type(objective.get("failed")) is not int
        or type(objective.get("success")) is not bool
        or type(exit_code) is not int
    ):
        invalid()
    checks = []
    for field, expected in (("original_tests", policy["original_tests"]), ("oracle_checks", policy["oracle_checks"])):
        values = objective.get(field)
        if (
            not isinstance(values, list)
            or len(values) != len(expected)
            or any(not isinstance(item, dict) or type(item.get("passed")) is not bool or not isinstance(item.get("name"), str) for item in values)
            or len({item["name"] for item in values}) != len(values)
            or {item["name"] for item in values} != set(expected)
        ):
            invalid()
        checks.extend(values)
    failed = sum(not item["passed"] for item in checks)
    if objective["failed"] != failed or objective["success"] != (failed == 0) or (exit_code == 0) != (failed == 0):
        invalid()
    return failed == 0


def check_isolation_receipt(receipt, *, process_info, recorded_processes):
    """Bind a parent-written native isolation observation to a persisted lease process."""
    from .pilot_isolation import expected_resource_limits, trusted_runtime_fingerprint

    invalid = CollaborationError("pilot_isolation_unverified", "A parent-observed AppContainer receipt bound before execution is required.", 409)
    limits = receipt.get("resource_limits") if isinstance(receipt, dict) else None
    if (
        not isinstance(receipt, dict)
        or receipt.get("schema") != "phoenix_pilot_isolation_v1"
        or receipt.get("policy") != "windows_appcontainer_zero_capabilities_v1"
        or not isinstance(receipt.get("appcontainer_sid"), str)
        or not receipt["appcontainer_sid"].startswith("S-1-15-2-")
        or type(receipt.get("capability_count")) is not int
        or receipt["capability_count"] != 0
        or receipt.get("capabilities") != []
        or receipt.get("network_capabilities") != []
        or receipt.get("workspace_access") != "read_execute"
        or receipt.get("output_access") != "modify"
        or receipt.get("profile_created") is not True
        or receipt.get("profile_cleanup_confirmed") is not True
        or not _SHA.fullmatch(str(receipt.get("profile_name_hash")))
        or receipt.get("acl_scope") != "managed_workspace_and_new_output_only"
        or receipt.get("assignment_before_resume") is not True
        or receipt.get("binding_before_resume") is not True
        or receipt.get("native_token_verified") is not True
        or receipt.get("code_resumed") is not True
        or not isinstance(limits, dict)
        or any(type(limits.get(field)) is not int for field in ("process_memory_bytes", "job_memory_bytes", "active_process_limit"))
        or limits.get("native_verified") is not True
        or limits != expected_resource_limits()
        or not _SHA.fullmatch(str(receipt.get("runtime_fingerprint")))
        or receipt.get("runtime_fingerprint") != trusted_runtime_fingerprint()
        or type(receipt.get("pid")) is not int
        or not isinstance(receipt.get("process_created_at"), str)
        or not receipt["process_created_at"].isdigit()
        or not isinstance(process_info, dict)
        or process_info.get("pid") != receipt["pid"]
        or process_info.get("start_token") != receipt["process_created_at"]
        or not isinstance(recorded_processes, list)
        or not any(isinstance(item, dict) and item.get("pid") == receipt["pid"] and item.get("start_token") == receipt["process_created_at"] for item in recorded_processes)
    ):
        raise invalid
    return True
