"""Owner commands for the restricted, manually triggered engineering pilot."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .conversation_service import ConversationService
from .domain import CollaborationError
from .pilot_registry import (
    EX01_ADAPTER_ID,
    EX02_ADAPTER_ID,
    EX03_ADAPTER_ID,
    PILOT_ADAPTER_ID,
    PILOT_ALLOWED_PATHS,
    adapter_for_plan,
    allowed_paths,
    engineering_pilot_policy,
    is_engineering_pilot,
)
from .worker_runtime import worker_status

_MODEL_ROLES = {"request_model_proposal": "implementer", "request_review": "reviewer", "request_acceptance": "acceptor"}


class EngineeringService:
    def __init__(self, store, source_root: str | Path):
        self.store = store
        self.source_root = Path(source_root).resolve()

    def profiles(self) -> list[dict[str, Any]]:
        result = ConversationService(self.store, self.source_root).profiles()
        for profile in result:
            profile["engineering_actions"] = [
                action for action, role in _MODEL_ROLES.items() if role in profile.get("roles", [])
            ]
        return result

    def get(self, task_id: str) -> dict[str, Any]:
        result = self.store.get_engineering(task_id)
        result["worker"] = worker_status(self.store.project_root, namespace="engineering")
        result["discussion_worker"] = worker_status(self.store.project_root)
        result["agent_workspace_enabled"] = False
        result["execution_mode"] = "proposal_apply"
        result["profiles"] = self.profiles()
        task = self.store.get_task(task_id)
        proposed = next((item for item in task.get("plan_revisions", [])
                         if item.get("plan_revision_id") == task.get("proposed_plan_revision_id")), {})
        revision = task.get("plan_revision") or proposed
        scope_error = None
        try:
            selected = adapter_for_plan(revision.get("content", {}))
        except CollaborationError as error:
            selected = None
            scope_error = error.code
        workspace_adapter = (result.get("workspace") or {}).get("adapter_id")
        registered = {"recoverable_sample_v1", PILOT_ADAPTER_ID, EX01_ADAPTER_ID, EX02_ADAPTER_ID, EX03_ADAPTER_ID}
        if revision and scope_error:
            selected, status = None, "unsupported"
        elif selected in registered:
            status = "registered"
        elif not revision and workspace_adapter in registered:
            selected, status = workspace_adapter, "registered"
        else:
            selected, status = None, "not_planned"
        result["selected_adapter_id"] = selected
        result["adapter_status"] = status
        result["unsupported_reason"] = (
            "当前计划的文件范围尚未登记工程执行适配。讨论、人工记录和交接仍可使用；工程修改与检查尚未开放。"
            if status == "unsupported" else None
        )
        result["adapter_notice"] = (
            result["unsupported_reason"] if status == "unsupported" else
            "尚无可核对的任务计划。请先保存计划提议，核对范围并明确批准。" if status == "not_planned" else
            "这是内置固定合成样例，不会加载用户原项目中同名的 strategy.py；检查结果仅适用于该样例。"
            if selected == "recoverable_sample_v1" else
            "这是震荡策略 EX01 的独立工程副本，只修复开盘资金时序；原项目和历史结果保留。"
            if selected == EX01_ADAPTER_ID else
            "这是继承 EX01 的 EX02 独立副本，统一复权记账基准；短路径、平铺文件，原项目与旧验收保留。"
            if selected == EX02_ADAPTER_ID else
            "这是继承 EX02 的 EX03 独立副本，绑定待买意图与参数版本；保留 EX01、EX02 回归，原项目与历史验收保留。"
            if selected == EX03_ADAPTER_ID else
            "这是已登记的真实工程副本，仅适用于当前证据清单路径校验范围；各执行阶段仍需单独触发。"
        )
        result["adapters"] = [
            {"adapter_id": "recoverable_sample_v1", "label": "可恢复合成样例", "allowed_paths": ["strategy.py"], "backtest_applicable": True},
            {"adapter_id": PILOT_ADAPTER_ID, "label": "真实工程试点 · 研究证据清单路径校验", "allowed_paths": list(PILOT_ALLOWED_PATHS), "backtest_applicable": False},
            {"adapter_id": EX01_ADAPTER_ID, "label": "震荡策略 EX01 · 开盘资金时序", "allowed_paths": list(allowed_paths(EX01_ADAPTER_ID)), "backtest_applicable": False},
            {"adapter_id": EX02_ADAPTER_ID, "label": "震荡策略 EX02 · 复权价格基准", "allowed_paths": list(allowed_paths(EX02_ADAPTER_ID)), "backtest_applicable": False},
            {"adapter_id": EX03_ADAPTER_ID, "label": "震荡策略 EX03 · 交易意图版本绑定", "allowed_paths": list(allowed_paths(EX03_ADAPTER_ID)), "backtest_applicable": False},
        ]
        if is_engineering_pilot(result["selected_adapter_id"]):
            result["pilot_spec"] = engineering_pilot_policy(selected)["spec"](self.source_root)
            result["backtest_applicable"] = False
            result["backtest_not_applicable_reason"] = "固定合成工程检查，不读取真实行情、不运行收益回测。"
            result["research_result"] = "not_applicable"
        return result

    def _scope(self, task_id: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        revision = task.get("plan_revision")
        content = revision.get("content", {}) if isinstance(revision, dict) else {}
        adapter_for_plan(content)
        return task

    def command(self, task_id: str, action: str, payload: dict[str, Any], **arguments):
        replay = self.store.replay_engineering_command(task_id, action, payload, **arguments)
        if replay is not None:
            return replay
        task = self._scope(task_id)
        selected_adapter = adapter_for_plan(task["plan_revision"]["content"])
        if is_engineering_pilot(selected_adapter) and action in {"register_experiment", "run_backtest"}:
            raise CollaborationError("backtest_not_applicable", "The engineering pilot has no research backtest.", 409)
        context = {}
        if action in _MODEL_ROLES:
            conversation = ConversationService(self.store, self.source_root)
            profile = conversation._profile(payload.get("profile_id"), _MODEL_ROLES[action])
            context["profile_snapshot"] = conversation.profile_snapshot(profile)
        if action == "register_experiment":
            from .workspace_factory import workspace_manager

            state = self.store.get_engineering(task_id)
            delivery = next(
                (item for item in state["deliveries"] if item["delivery_id"] == state["current_delivery_id"]), None
            )
            if self.store._pilot(state.get("workspace")):
                raise CollaborationError("backtest_not_applicable", "The engineering pilot has no research backtest.", 409)
            context["method_spec"] = workspace_manager(self.store.project_root, self.source_root, state["workspace"]).method_spec(
                state["workspace"], delivery
            )
        if action == "create_proposal":
            # No preview application here: only the worker may materialize/apply code.
            from model_committee_patch import ControlledPatchWorkflow

            state = self.store.get_engineering(task_id)
            workspace = state.get("workspace")
            if not workspace:
                raise CollaborationError("workspace_missing", "Prepare the isolated sample first.", 409)
            paths = ControlledPatchWorkflow(workspace["root"]).extract_patch_paths(payload.get("patch_text", ""))
            if set(paths) != set(allowed_paths(workspace.get("adapter_id", "recoverable_sample_v1"))):
                raise CollaborationError(
                    "scope_restricted", "The proposal must target exactly the registered source file.", 409
                )
            context["declared_patch_sha256"] = hashlib.sha256(payload["patch_text"].encode()).hexdigest()
        return self.store.command(task_id, action, payload, server_context=context, **arguments)

    def get_job(self, job_id: str):
        return self.store.get_engineering_job(job_id)

    def resolve_unknown(self, job_id: str, *, expected_version, reason, actor, idempotency_key):
        from .engineering_model_jobs import child_is_terminal, child_process_checks, find_engineering_child
        from .engineering_workspace import workspace_id_for
        from .worker_runtime import recorded_process_check

        replay = self.store.replay_resolve_unknown(
            job_id, reason, expected_version=expected_version, actor=actor, idempotency_key=idempotency_key
        )
        if replay is not None:
            return replay
        job = self.store.get_engineering_job(job_id)
        worker = worker_status(self.store.project_root, namespace="engineering")
        if worker.get("active_job_id") == job_id and (
            worker.get("available") or not recorded_process_check(job.get("process_info"))["stopped"]
        ):
            raise CollaborationError(
                "worker_still_busy", "The stage worker still owns this job; recovery is blocked.", 409
            )
        child_id = job.get("conversation_job_id")
        child = self.store.get_conversation_job(child_id) if child_id else find_engineering_child(self.store, job)
        child_checks = []
        if child:
            resolved = child["status"] == "dispatch_unknown" and child.get("resolved_at") and not child.get("active")
            if not child_is_terminal(child) and not resolved:
                raise CollaborationError(
                    "child_not_stopped", "Inspect and resolve the discussion child first; no automatic replay.", 409
                )
            discussion_worker = worker_status(self.store.project_root)
            if discussion_worker.get("active_job_id") == child["job_id"] and (
                discussion_worker.get("available")
                or not recorded_process_check(child.get("process_info"))["stopped"]
            ):
                raise CollaborationError("child_worker_busy", "The discussion worker still owns the child.", 409)
            child_checks = child_process_checks(self.store, child)
            if any(not check["stopped"] for check in child_checks):
                raise CollaborationError(
                    "child_process_alive", "A recorded native discussion process is still alive.", 409
                )
        with self.store._connection() as connection:
            lease = self.store._lease(connection, workspace_id_for(job["task_id"]))
        processes = (
            lease.get("processes", []) if lease and lease["job_id"] == job_id else job.get("execution_processes", [])
        )
        if not isinstance(processes, list):
            raise CollaborationError("process_identity_missing", "Recorded process identities cannot be verified.", 409)
        checked = child_checks[:]
        for recorded in processes:
            if type(recorded.get("pid")) is not int:
                raise CollaborationError("process_identity_missing", "A recorded process cannot be verified.", 409)
            check = recorded_process_check(recorded)
            checked.append(check)
            if not check["stopped"]:
                raise CollaborationError(
                    "process_still_alive" if check["reason"] == "same_process_alive" else "process_identity_unverified",
                    "An old execution process is alive or cannot be verified; takeover is blocked.", 409
                )
        return self.store.resolve_unknown_job(
            job_id,
            {"verified_stopped": True, "checked_processes": checked},
            reason,
            expected_version=expected_version,
            actor=actor,
            idempotency_key=idempotency_key,
        )

    def events(self, task_id: str, after_seq: int = 0, limit: int = 100):
        self.store.get_task(task_id)
        return self.store.list_events(task_id=task_id, after_seq=after_seq, limit=limit)

    def handoff(self, task_id: str):
        from .handoff import build_handoff

        return build_handoff(self.store, task_id)
