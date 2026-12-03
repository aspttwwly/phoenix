from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from .model_committee import CommitteeRunner, explain_provider_error
    from .model_committee_patch import ControlledPatchWorkflow
    from .phoenix_patch_plan import PhoenixPatchPlanStore
    from .phoenix_release import PhoenixReleasePreflight
    from .phoenix_reliability import ProviderReliabilityStore
    from .phoenix_research import PhoenixResearchStore
    from .phoenix_stage_plan import PhoenixStagePlanStore
    from .review_result import (
        aggregate_review_results,
        review_gate_passed,
        review_report_instructions,
        review_subject_hash,
        verification_evidence_valid,
    )
except ImportError:  # pragma: no cover - supports running as a script.
    from model_committee import CommitteeRunner, explain_provider_error
    from model_committee_patch import ControlledPatchWorkflow
    from phoenix_patch_plan import PhoenixPatchPlanStore
    from phoenix_release import PhoenixReleasePreflight
    from phoenix_reliability import ProviderReliabilityStore
    from phoenix_research import PhoenixResearchStore
    from phoenix_stage_plan import PhoenixStagePlanStore
    from review_result import (
        aggregate_review_results,
        review_gate_passed,
        review_report_instructions,
        review_subject_hash,
        verification_evidence_valid,
    )


DEFAULT_AUTOPILOT_CONFIG: dict[str, Any] = {
    "active_stage": "v0.4",
    "target_version": "v1.0",
    "max_cycles_per_start": 1,
    "allow_remote_calls": True,
    "require_deepseek": True,
    "allow_git_commit": False,
    "allow_git_tag": False,
    "auto_stage_plan": True,
    "stage_plan_id": "",
    "loop_state_file": "docs/autopilot/loop_state.json",
    "deepseek_key_file": "deepseek_api_key.txt",
    "deepseek_provider_ids": [],
    "models": [],
    "git_checkpoint_paths": [],
    "git_commit_message": "chore: phoenix autopilot checkpoint",
    "git_tag_name": "",
    "git_tag_message": "",
    "self_iteration_goal": (
        "Improve Phoenix itself through small rollback-safe slices: inspect the local codebase, "
        "propose focused changes, verify locally, ask the committee to review, and preserve git checkpoints."
    ),
    "self_iteration_files": [
        "phoenix_autopilot.py",
        "model_committee_gui.py",
        "model_committee_patch.py",
        "phoenix_patch_plan.py",
        "phoenix_stage_plan.py",
        "tests/test_phoenix_autopilot.py",
        "tests/test_phoenix_patch_plan.py",
        "README.md",
        "ROADMAP.md",
        "VERSION_LOG.md",
    ],
    "patch_work_order_files": [],
    "patch_loop_enabled": False,
    "patch_loop_max_iterations": 1,
    "patch_loop_allow_apply": False,
    "patch_loop_require_approval": True,
    "patch_loop_verify_command": "",
    "patch_loop_models": [],
    "patch_loop_auto_repair": True,
    "patch_loop_max_repair_attempts": 1,
    "patch_loop_semantic_review_required": True,
    "patch_loop_semantic_review_models": [],
    "patch_loop_research_memory_enabled": True,
    "patch_loop_research_project_id": "",
    "patch_loop_memory_lookup_enabled": True,
    "patch_loop_memory_lookup_limit": 8,
    "patch_loop_eval_regression_enabled": True,
    "patch_loop_eval_case_limit": 8,
    "patch_loop_eval_regression_blocking": False,
    "review_max_file_chars": 12000,
    "review_max_total_context_chars": 45000,
    "review_max_context_files": 14,
    "verification_commands": [
        [
            "python",
            "-m",
            "py_compile",
            "model_committee.py",
            "model_committee_gui.py",
            "model_committee_patch.py",
            "phoenix_patch_plan.py",
            "phoenix_autopilot.py",
            "phoenix_reliability.py",
            "phoenix_research.py",
            "phoenix_routing.py",
            "phoenix_stage_plan.py",
        ],
        [
            "python",
            "-m",
            "unittest",
            "tests.test_model_committee_patch",
            "tests.test_phoenix_autopilot",
            "tests.test_phoenix_patch_plan",
            "tests.test_phoenix_reliability",
            "tests.test_phoenix_research",
            "tests.test_phoenix_routing",
            "tests.test_phoenix_stage_plan",
        ],
    ],
}


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def default_autopilot_config_path(root: Path | None = None) -> Path:
    base = Path(root) if root else Path(__file__).resolve().parent
    return base / "autopilot_config.json"


def load_autopilot_config(path: Path) -> dict[str, Any]:
    config = json.loads(json.dumps(DEFAULT_AUTOPILOT_CONFIG))
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            incoming = json.load(fh)
        if isinstance(incoming, dict):
            config.update(incoming)
    return config


def save_autopilot_config(config: dict[str, Any], path: Path) -> None:
    merged = json.loads(json.dumps(DEFAULT_AUTOPILOT_CONFIG))
    merged.update(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(merged, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


@dataclass
class AutopilotRecord:
    cycle_id: str
    stage: str
    target_version: str
    status: str
    summary: str
    verification_path: str
    committee_review_path: str
    state_path: str
    report_path: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "cycle_id": self.cycle_id,
            "stage": self.stage,
            "target_version": self.target_version,
            "status": self.status,
            "summary": self.summary,
            "verification_path": self.verification_path,
            "committee_review_path": self.committee_review_path,
            "state_path": self.state_path,
            "report_path": self.report_path,
        }


class PhoenixAutopilot:
    def __init__(
        self,
        root: Path,
        committee_config: dict[str, Any],
        committee_config_path: Path,
        autopilot_config: dict[str, Any] | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.committee_config = committee_config
        self.committee_config_path = committee_config_path
        self.autopilot_config = json.loads(json.dumps(DEFAULT_AUTOPILOT_CONFIG))
        if isinstance(autopilot_config, dict):
            self.autopilot_config.update(autopilot_config)
        self.reliability_store = ProviderReliabilityStore(self.root)
        self.patch_plan_store = PhoenixPatchPlanStore(self.root)
        self.research_store = PhoenixResearchStore(self.root)
        self.stage_plan_store = PhoenixStagePlanStore(self.root)

    def run_cycle(self) -> dict[str, Any]:
        stage = str(self.autopilot_config.get("active_stage") or "v0.4")
        target = str(self.autopilot_config.get("target_version") or "v1.0")
        cycle_id = _dt.datetime.now().strftime("autopilot_%Y%m%d_%H%M%S")
        selected_models = self._selected_models()
        runtime_errors: list[str] = []
        try:
            stage_plan = self._ensure_stage_plan(stage, target)
        except Exception as exc:
            stage_plan = {}
            runtime_errors.append(f"Stage-plan initialization failed: {exc}")

        try:
            health = self._provider_health(selected_models)
        except Exception as exc:
            health = [
                {
                    "provider": "autopilot_provider_health",
                    "base_url": "",
                    "local": False,
                    "key_source": "",
                    "selected": True,
                    "ok": False,
                    "error": str(exc),
                    "diagnosis": explain_provider_error(str(exc)),
                    "model_count": 0,
                }
            ]
            runtime_errors.append(f"Provider health check failed: {exc}")
        try:
            self.reliability_store.record_health(cycle_id, health)
        except Exception as exc:
            runtime_errors.append(f"Provider health history write failed: {exc}")
        verification = self._run_verification()
        committee = self._run_committee_review(stage, target, cycle_id, selected_models, health, verification)
        decision = self._decision(verification, committee)

        records, record_errors = self._safe_write_records(
            cycle_id=cycle_id,
            stage=stage,
            target=target,
            selected_models=selected_models,
            health=health,
            verification=verification,
            committee=committee,
            decision=decision,
        )
        runtime_errors.extend(record_errors)
        if record_errors:
            decision = {
                **decision,
                "status": "BLOCKED",
                "summary": "Acceptance evidence could not be preserved; inspect the recorded write errors.",
            }
        checkpoint = self._git_checkpoint(cycle_id, decision)
        stage_plan_state = self._safe_record_stage_plan_cycle(
            plan=stage_plan,
            stage=stage,
            target=target,
            cycle_id=cycle_id,
            selected_models=selected_models,
            health=health,
            verification=verification,
            committee=committee,
            decision=decision,
            records=records,
            checkpoint=checkpoint,
            runtime_errors=runtime_errors,
        )
        payload = {
            "cycle_id": cycle_id,
            "stage": stage,
            "target_version": target,
            "selected_models": selected_models,
            "health": health,
            "verification": verification,
            "committee": committee,
            "decision": decision,
            "records": records.to_dict(),
            "checkpoint": checkpoint,
            "stage_plan": stage_plan_state,
            "runtime_errors": runtime_errors,
            "text": self._format_status(
                records,
                health,
                verification,
                committee,
                decision,
                stage_plan_state,
                checkpoint,
                runtime_errors,
            ),
        }
        return payload

    def run_loop(self, resume: bool = False) -> dict[str, Any]:
        max_cycles = max(1, int(self.autopilot_config.get("max_cycles_per_start") or 1))
        loop_id = _dt.datetime.now().strftime("autopilot_loop_%Y%m%d_%H%M%S")
        if resume:
            self.clear_stop_request()
        state = self._write_loop_state(
            {
                "loop_id": loop_id,
                "status": "running",
                "requested_stop": False,
                "max_cycles": max_cycles,
                "cycles_completed": 0,
                "last_cycle_id": "",
                "last_decision": "",
                "started_at": _utc_now(),
                "updated_at": _utc_now(),
                "stop_reason": "",
            }
        )
        cycles: list[dict[str, Any]] = []
        final_status = "completed"
        for index in range(max_cycles):
            if self.stop_requested():
                final_status = "stopped"
                break
            state.update({"status": "running", "current_cycle": index + 1, "updated_at": _utc_now()})
            self._write_loop_state(state)
            result = self.run_cycle()
            decision = result.get("decision") or {}
            records = result.get("records") or {}
            cycles.append(
                {
                    "cycle_id": result.get("cycle_id", ""),
                    "status": decision.get("status", ""),
                    "summary": decision.get("summary", ""),
                    "records": records,
                    "checkpoint": result.get("checkpoint") or {},
                }
            )
            state.update(
                {
                    "cycles_completed": len(cycles),
                    "last_cycle_id": result.get("cycle_id", ""),
                    "last_decision": decision.get("status", ""),
                    "updated_at": _utc_now(),
                }
            )
            self._write_loop_state(state)
            if decision.get("status") != "PASS":
                final_status = "blocked"
                break
            if self.stop_requested():
                final_status = "stopped"
                break
        state.update(
            {
                "status": final_status,
                "requested_stop": bool(self.stop_requested()),
                "updated_at": _utc_now(),
            }
        )
        self._write_loop_state(state)
        return {
            "loop": state,
            "cycles": cycles,
            "text": self._format_loop_status(state, cycles),
        }

    def request_stop(self, reason: str = "Stop requested by user.") -> dict[str, Any]:
        state = self.load_loop_state()
        if not state:
            state = {
                "loop_id": "",
                "status": "stopped",
                "max_cycles": int(self.autopilot_config.get("max_cycles_per_start") or 1),
                "cycles_completed": 0,
                "last_cycle_id": "",
                "last_decision": "",
                "started_at": "",
            }
        state.update(
            {
                "requested_stop": True,
                "status": "stop_requested" if state.get("status") == "running" else "stopped",
                "stop_reason": reason.strip() or "Stop requested by user.",
                "updated_at": _utc_now(),
            }
        )
        return self._write_loop_state(state)

    def clear_stop_request(self) -> dict[str, Any]:
        state = self.load_loop_state()
        if not state:
            state = {}
        state.update({"requested_stop": False, "stop_reason": "", "updated_at": _utc_now()})
        return self._write_loop_state(state)

    def stop_requested(self) -> bool:
        return bool(self.load_loop_state().get("requested_stop"))

    def load_loop_state(self) -> dict[str, Any]:
        path = self._loop_state_path()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {
                "status": "error",
                "requested_stop": True,
                "stop_reason": "Loop state could not be read; stop requested for safety.",
                "updated_at": _utc_now(),
            }

    def _write_loop_state(self, state: dict[str, Any]) -> dict[str, Any]:
        path = self._loop_state_path()
        state = dict(state)
        state.setdefault("schema", "phoenix_autopilot_loop_v1")
        state["state_path"] = str(path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            state["status"] = "error"
            state["requested_stop"] = True
            state["write_error"] = str(exc)
            state.setdefault("stop_reason", "Loop state could not be written; stop requested for safety.")
        return state

    def _loop_state_path(self) -> Path:
        raw = str(self.autopilot_config.get("loop_state_file") or "docs/autopilot/loop_state.json").strip()
        return self._safe_root_path(raw)

    def _ensure_stage_plan(self, stage: str, target: str) -> dict[str, Any]:
        if not bool(self.autopilot_config.get("auto_stage_plan", True)):
            return {}
        configured_id = str(self.autopilot_config.get("stage_plan_id") or "").strip()
        plan_id = configured_id or f"{target}-autonomous-rd-loop"
        stage_title = f"{stage} Autonomous R&D Loop"
        return self.stage_plan_store.ensure_plan(
            plan_id=plan_id,
            title=f"Phoenix {target} Autonomous R&D Loop",
            objective=(
                "Turn Phoenix into a rollback-safe autonomous research and development loop "
                "with explicit goals, staged work, verification gates, committee review, and release evidence."
            ),
            target_version=target,
            scope=[
                "Record objectives, stages, acceptance criteria, blockers, and completion status locally.",
                "Connect Autopilot cycles to stage-plan progress evidence.",
                "Keep runtime records local while versioning schemas and code.",
            ],
            acceptance_criteria=[
                "Phoenix can load the current plan state without reading release notes.",
                "Each Autopilot cycle records verification, committee, blocker, and artifact links.",
                "Blocked stages expose the concrete reason and next action.",
            ],
            safety_limits=[
                "No secrets are written to versioned files.",
                "Stage-plan runtime data stays ignored under stage_plans/.",
                "Passing a stage-plan update does not apply patches or tag releases by itself.",
            ],
            stages=[
                {
                    "id": stage,
                    "title": stage_title,
                    "objective": f"Build and verify Phoenix {target} as small rollback-safe slices.",
                    "status": "in_progress",
                    "acceptance_criteria": [
                        "Local verification passes.",
                        "DeepSeek participates in required gates.",
                        "Stage progress and blockers are recorded in the local plan.",
                    ],
                }
            ],
        )

    def _record_stage_plan_cycle(
        self,
        plan: dict[str, Any],
        stage: str,
        target: str,
        cycle_id: str,
        selected_models: list[str],
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
        committee: dict[str, Any],
        decision: dict[str, Any],
        records: AutopilotRecord,
        checkpoint: dict[str, Any] | None = None,
        runtime_errors: list[str] | None = None,
    ) -> dict[str, Any]:
        if not plan:
            return {}
        plan_id = str(plan.get("plan_id") or "")
        if not plan_id:
            return {}
        verification_total = len(verification)
        verification_passed = sum(1 for item in verification if item.get("ok"))
        blockers: list[str] = []
        failed_checks = [" ".join(item.get("command") or []) for item in verification if not item.get("ok")]
        if failed_checks:
            blockers.append("Failed verification: " + "; ".join(failed_checks))
        if decision.get("deepseek_required") and not decision.get("deepseek_ok"):
            blockers.append("Required DeepSeek gate did not pass.")
        if committee.get("error"):
            blockers.append(str(committee.get("diagnosis") or committee.get("error")))
        checkpoint = checkpoint or {}
        if checkpoint.get("status") == "ERROR":
            blockers.append(str(checkpoint.get("error") or "Git checkpoint failed."))
        for item in runtime_errors or []:
            blockers.append(str(item))
        if str(decision.get("status") or "") == "BLOCKED" and not blockers:
            blockers.append(str(decision.get("summary") or "Autopilot cycle is blocked."))

        self.stage_plan_store.record_progress(
            plan_id=plan_id,
            stage_id=stage,
            event_type="autopilot_cycle",
            summary=f"{cycle_id}: {decision.get('status')} - {decision.get('summary')}",
            details={
                "cycle_id": cycle_id,
                "target_version": target,
                "selected_models": selected_models,
                "verification_passed": verification_passed,
                "verification_total": verification_total,
                "deepseek_required": bool(decision.get("deepseek_required")),
                "deepseek_ok": bool(decision.get("deepseek_ok")),
                "committee_ok": bool(decision.get("committee_ok")),
                "git_checkpoint": checkpoint,
                "provider_health": [
                    {
                        "provider": item.get("provider"),
                        "ok": bool(item.get("ok")),
                        "selected": bool(item.get("selected")),
                        "diagnosis": item.get("diagnosis") or item.get("error") or "",
                    }
                    for item in health
                ],
            },
            blockers=blockers,
            completed_work=[
                f"Verification passed {verification_passed}/{verification_total}.",
                f"Committee decision: {decision.get('status')}.",
                f"Git checkpoint: {checkpoint.get('status', 'SKIPPED')}.",
            ],
            artifacts=[
                records.verification_path,
                records.committee_review_path,
                records.state_path,
                records.report_path,
            ],
        )
        return self.stage_plan_store.current_state(plan_id)

    def _safe_record_stage_plan_cycle(
        self,
        plan: dict[str, Any],
        stage: str,
        target: str,
        cycle_id: str,
        selected_models: list[str],
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
        committee: dict[str, Any],
        decision: dict[str, Any],
        records: AutopilotRecord,
        checkpoint: dict[str, Any] | None = None,
        runtime_errors: list[str] | None = None,
    ) -> dict[str, Any]:
        try:
            return self._record_stage_plan_cycle(
                plan=plan,
                stage=stage,
                target=target,
                cycle_id=cycle_id,
                selected_models=selected_models,
                health=health,
                verification=verification,
                committee=committee,
                decision=decision,
                records=records,
                checkpoint=checkpoint,
                runtime_errors=runtime_errors,
            )
        except Exception as exc:
            if runtime_errors is not None:
                runtime_errors.append(f"Stage-plan progress write failed: {exc}")
            plan_id = str((plan or {}).get("plan_id") or self.autopilot_config.get("stage_plan_id") or "")
            return {
                "plan_id": plan_id,
                "status": "error",
                "active_stage": {"id": stage, "title": f"{stage} Autonomous R&D Loop", "status": "blocked"},
                "progress_count": 0,
                "open_blockers": [{"summary": f"Stage-plan progress write failed: {exc}"}],
                "next_action": "Repair stage-plan storage and rerun the Autopilot cycle.",
                "plan_path": "",
            }

    def _git_checkpoint(self, cycle_id: str, decision: dict[str, Any]) -> dict[str, Any]:
        allow_commit = bool(self.autopilot_config.get("allow_git_commit", False))
        allow_tag = bool(self.autopilot_config.get("allow_git_tag", False))
        result: dict[str, Any] = {
            "status": "SKIPPED",
            "cycle_id": cycle_id,
            "commit_requested": allow_commit,
            "tag_requested": allow_tag,
            "commit": "",
            "tag": "",
            "details": [],
            "error": "",
        }
        if not allow_commit and not allow_tag:
            result["details"].append("Git checkpoint skipped: git commit and tag controls are disabled.")
            return result
        if decision.get("status") != "PASS":
            result["details"].append("Git checkpoint skipped: cycle decision was not PASS.")
            return result

        try:
            committed = False
            if allow_commit:
                committed = self._git_commit_checkpoint(result)
            if allow_tag:
                self._git_tag_checkpoint(result)
            if result.get("error"):
                result["status"] = "ERROR"
            elif committed or result.get("tag"):
                result["status"] = "PASS"
            else:
                result["status"] = "SKIPPED"
            return result
        except Exception as exc:
            result["status"] = "ERROR"
            result["error"] = str(exc)
            return result

    def preview_git_checkpoint(self, decision_status: str = "PASS") -> dict[str, Any]:
        allow_commit = bool(self.autopilot_config.get("allow_git_commit", False))
        allow_tag = bool(self.autopilot_config.get("allow_git_tag", False))
        result: dict[str, Any] = {
            "status": "READY",
            "decision_status": decision_status,
            "commit_requested": allow_commit,
            "tag_requested": allow_tag,
            "paths": [],
            "changed_paths": [],
            "rejected_paths": [],
            "tag": "",
            "details": [],
            "error": "",
        }
        if not allow_commit and not allow_tag:
            result["status"] = "SKIPPED"
            result["details"].append("Git checkpoint is disabled: commit and tag controls are both off.")
            return result
        if decision_status != "PASS":
            result["status"] = "SKIPPED"
            result["details"].append("Git checkpoint would be skipped because the cycle decision is not PASS.")
            return result

        raw_paths = self._raw_git_checkpoint_path_items()
        for raw in raw_paths:
            try:
                safe = self._safe_git_checkpoint_path(raw)
                if safe not in result["paths"]:
                    result["paths"].append(safe)
            except Exception as exc:
                result["rejected_paths"].append({"path": raw, "error": str(exc)})

        if allow_commit:
            if not raw_paths:
                result["details"].append("Commit would be skipped: no git checkpoint paths configured.")
            elif result["paths"]:
                status_result = self._run_git(["status", "--short", "--", *result["paths"]])
                if status_result["returncode"] == 0:
                    changed = []
                    for line in (status_result["stdout"] or "").splitlines():
                        if line.strip():
                            changed.append(line[3:].strip() if len(line) > 3 else line.strip())
                    result["changed_paths"] = changed
                    if changed:
                        result["details"].append(f"Commit-ready changed paths: {len(changed)}.")
                    else:
                        result["details"].append("Commit would be skipped: selected safe paths have no changes.")
                else:
                    result["status"] = "ERROR"
                    result["error"] = status_result["stderr"] or status_result["stdout"] or "git status failed."
            if result["rejected_paths"]:
                result["status"] = "ERROR"

        if allow_tag:
            tag_name = str(self.autopilot_config.get("git_tag_name") or "").strip()
            result["tag"] = tag_name
            if not tag_name:
                result["details"].append("Tag would be skipped: no git tag name configured.")
            elif not self._valid_tag_name(tag_name):
                result["status"] = "ERROR"
                result["error"] = f"Invalid git tag name: {tag_name}"
            else:
                existing = self._run_git(["tag", "--list", tag_name])
                if existing["returncode"] != 0:
                    result["status"] = "ERROR"
                    result["error"] = existing["stderr"] or "git tag --list failed."
                elif (existing["stdout"] or "").strip():
                    result["status"] = "ERROR"
                    result["error"] = f"Git tag already exists: {tag_name}"
                else:
                    result["details"].append(f"Tag is available: {tag_name}.")
        return result

    def create_patch_work_order(self, requirement: str = "") -> dict[str, Any]:
        stage = str(self.autopilot_config.get("active_stage") or "v0.4")
        target = str(self.autopilot_config.get("target_version") or "v1.0")
        runtime_errors: list[str] = []
        try:
            plan = self._ensure_stage_plan(stage, target)
        except Exception as exc:
            plan = {}
            runtime_errors.append(f"Stage-plan initialization failed: {exc}")
        state: dict[str, Any] = {}
        plan_id = str(
            plan.get("plan_id") or self.autopilot_config.get("stage_plan_id") or f"{target}-autonomous-rd-loop"
        )
        if plan:
            try:
                state = self.stage_plan_store.current_state(plan_id)
            except Exception as exc:
                runtime_errors.append(f"Stage-plan state read failed: {exc}")

        editable_paths = self._patch_work_order_files(stage)
        work_order = self.patch_plan_store.build_work_order(
            stage_plan=plan,
            stage_plan_state=state,
            target_version=target,
            active_stage=stage,
            requirement=requirement,
            editable_paths=editable_paths,
            source="autopilot",
        )
        paths = self.patch_plan_store.write_work_order(work_order)
        record_error = ""
        if plan and plan_id:
            try:
                self.stage_plan_store.record_progress(
                    plan_id=plan_id,
                    stage_id=stage,
                    event_type="patch_work_order_created",
                    summary=f"Patch work order created: {work_order.get('work_order_id')}",
                    details={
                        "target_version": target,
                        "work_order_id": work_order.get("work_order_id"),
                        "editable_path_count": len(work_order.get("editable_paths") or []),
                        "rejected_path_count": len(work_order.get("rejected_paths") or []),
                        "status": work_order.get("status"),
                    },
                    blockers=work_order.get("blockers") or [],
                    completed_work=[
                        "Converted the current stage-plan state into a local Patch Lab work order.",
                        "No patch was generated or applied.",
                    ],
                    artifacts=[paths.get("json_path", ""), paths.get("summary_path", "")],
                )
                state = self.stage_plan_store.current_state(plan_id)
            except Exception as exc:
                record_error = str(exc)
                runtime_errors.append(f"Patch work order progress record failed: {exc}")
        result = {
            "status": work_order.get("status"),
            "target_version": target,
            "active_stage": stage,
            "work_order": work_order,
            "paths": paths,
            "stage_plan_state": state,
            "runtime_errors": runtime_errors,
            "record_error": record_error,
        }
        result["text"] = self.format_patch_work_order_result(result)
        return result

    def format_patch_work_order_result(self, result: dict[str, Any]) -> str:
        work_order = result.get("work_order") or {}
        paths = result.get("paths") or {}
        editable = work_order.get("editable_paths") or []
        rejected = work_order.get("rejected_paths") or []
        lines = [
            "# Phoenix Patch Work Order",
            "",
            f"Status: {work_order.get('status')}",
            f"Work order: {work_order.get('work_order_id')}",
            f"Target: {result.get('target_version')}",
            f"Stage: {result.get('active_stage')}",
            f"Plan: {work_order.get('plan_id') or '(none)'}",
            "",
            "Files:",
            f"- JSON: {paths.get('json_path')}",
            f"- Markdown: {paths.get('summary_path')}",
            "",
            "Requirement:",
            str(work_order.get("requirement") or "").strip(),
            "",
            f"Editable paths ({len(editable)}):",
        ]
        lines.extend(f"- {item}" for item in editable[:30])
        if len(editable) > 30:
            lines.append(f"- ... {len(editable) - 30} more")
        if not editable:
            lines.append("- (none)")
        if rejected:
            lines.extend(["", f"Rejected paths ({len(rejected)}):"])
            lines.extend(f"- {item.get('path')}: {item.get('reason')}" for item in rejected[:12])
        errors = result.get("runtime_errors") or []
        if errors:
            lines.extend(["", "Runtime notes:"])
            lines.extend(f"- {item}" for item in errors)
        lines.extend(
            [
                "",
                "Next action:",
                "Open Patch Lab, generate a patch proposal against these editable paths, then run Review -> Approve -> Apply -> Verify.",
            ]
        )
        return "\n".join(lines).rstrip()

    def create_work_order_queue(
        self, work_orders: Iterable[dict[str, Any]] | None = None, title: str = ""
    ) -> dict[str, Any]:
        orders = list(work_orders or [])
        runtime_errors: list[str] = []
        if not orders:
            try:
                orders = [self.patch_plan_store.read_latest_work_order()]
            except Exception:
                created = self.create_patch_work_order()
                orders = [created.get("work_order") or {}]
                runtime_errors.extend(created.get("runtime_errors") or [])
        queue = self.patch_plan_store.build_work_order_queue(
            orders,
            title=title or f"Phoenix {self.autopilot_config.get('target_version') or 'work'} queue",
            source="autopilot",
        )
        paths = self.patch_plan_store.write_work_order_queue(queue)
        result = {
            "schema": "phoenix_work_order_queue_result_v1",
            "status": queue.get("status"),
            "queue": queue,
            "paths": paths,
            "runtime_errors": runtime_errors,
        }
        self._attach_work_order_queue_dossier(result, queue)
        result["text"] = self.format_work_order_queue_result(result)
        return result

    def run_work_order_queue(
        self,
        queue: dict[str, Any] | None = None,
        *,
        max_tasks: int | None = None,
    ) -> dict[str, Any]:
        if queue is None:
            try:
                queue = self.patch_plan_store.read_latest_work_order_queue()
            except Exception:
                queue = self.create_work_order_queue().get("queue") or {}
        queue = dict(queue or {})
        items = [dict(item) for item in queue.get("items") or []]
        queue["items"] = items
        queue["status"] = "running" if items else "empty"
        queue["started_at"] = queue.get("started_at") or _utc_now()
        queue["blockers"] = []
        executed = 0
        paths = self.patch_plan_store.write_work_order_queue(queue)
        stopped_on_blocker = False
        for item in items:
            if max_tasks is not None and executed >= max_tasks:
                break
            status = str(item.get("status") or "")
            if status in {"completed", "skipped"}:
                continue
            if status not in {"queued", "retry_ready"}:
                blockers = list(item.get("blockers") or [])
                if not blockers:
                    blockers = [
                        str(
                            item.get("result_summary")
                            or item.get("patch_loop_status")
                            or status
                            or "Work Order task is blocked."
                        )
                    ]
                item["blockers"] = blockers
                item["recovery_action"] = item.get("recovery_action") or "retry_or_skip"
                item["updated_at"] = _utc_now()
                queue["status"] = "blocked"
                queue["blockers"] = [f"{item.get('work_order_id')}: " + "; ".join(blockers)]
                queue["next_action"] = f"Resolve blocked task {item.get('work_order_id')} before continuing the queue."
                paths = self.patch_plan_store.write_work_order_queue(queue)
                stopped_on_blocker = True
                break
            work_order = item.get("work_order") or {}
            item["status"] = "running"
            item["started_at"] = item.get("started_at") or _utc_now()
            item["last_attempt_at"] = _utc_now()
            item["attempts"] = int(item.get("attempts") or 0) + 1
            item["updated_at"] = _utc_now()
            item["blockers"] = []
            item.setdefault("evidence_chain", [])
            item["evidence_chain"].append(
                {
                    "kind": "queue_task_attempt",
                    "summary": f"Started queue task attempt {item.get('attempts')} for {item.get('work_order_id')}.",
                    "attempt": item.get("attempts"),
                    "time": item.get("last_attempt_at"),
                }
            )
            self.patch_plan_store.write_work_order_queue(queue)
            work_order_paths = self.patch_plan_store.write_work_order(work_order)
            item["evidence_chain"].append(
                {
                    "kind": "work_order_latest",
                    "summary": "Published queued Work Order as latest before execution.",
                    "json_path": work_order_paths.get("json_path", ""),
                    "summary_path": work_order_paths.get("summary_path", ""),
                }
            )
            loop_result = self.run_patch_repair_loop()
            records = loop_result.get("records") or {}
            item["evidence_chain"].append(
                {
                    "kind": "patch_loop",
                    "summary": f"Patch loop finished with status {loop_result.get('status')}.",
                    "json_path": records.get("json_path", ""),
                    "summary_path": records.get("summary_path", ""),
                }
            )
            item["patch_loop_status"] = loop_result.get("status")
            item["result_summary"] = str(loop_result.get("next_action") or loop_result.get("status") or "")
            item["memory_summary"] = self._queue_memory_summary(loop_result)
            item["eval_regression_summary"] = self._queue_eval_regression_summary(loop_result)
            if item["memory_summary"]:
                item["evidence_chain"].append(
                    {
                        "kind": "research_memory",
                        "summary": item["memory_summary"],
                    }
                )
            if item["eval_regression_summary"]:
                item["evidence_chain"].append(
                    {
                        "kind": "eval_regression",
                        "summary": item["eval_regression_summary"],
                    }
                )
            item["updated_at"] = _utc_now()
            executed += 1
            if loop_result.get("status") == "verified":
                item["status"] = "completed"
                item["blockers"] = []
                item["recovery_action"] = ""
                item["completed_at"] = _utc_now()
                self.patch_plan_store.write_work_order_queue(queue)
                continue
            item["status"] = str(loop_result.get("status") or "blocked")
            item["blockers"] = list(loop_result.get("blockers") or [])
            if not item["blockers"]:
                item["blockers"] = [str(loop_result.get("next_action") or "Work Order task did not complete.")]
            item["recovery_action"] = "retry_or_skip"
            queue["status"] = "blocked"
            queue["blockers"] = [f"{item.get('work_order_id')}: " + "; ".join(item["blockers"])]
            queue["next_action"] = f"Resolve blocked task {item.get('work_order_id')} before continuing the queue."
            paths = self.patch_plan_store.write_work_order_queue(queue)
            stopped_on_blocker = True
            break
        if not stopped_on_blocker:
            incomplete = [
                item for item in items if str(item.get("status") or "") in {"queued", "retry_ready", "running"}
            ]
            blocked = [item for item in items if str(item.get("status") or "") not in {"completed", "skipped"}]
            if incomplete:
                for item in incomplete:
                    if str(item.get("status") or "") == "running":
                        item["status"] = "queued"
                queue["status"] = "paused"
                queue["next_action"] = "Run the queue again to continue remaining queued Work Orders."
            elif blocked:
                queue["status"] = "blocked"
                queue["blockers"] = [
                    f"{item.get('work_order_id')}: " + "; ".join(item.get("blockers") or [str(item.get("status"))])
                    for item in blocked
                ]
                queue["next_action"] = "Resolve blocked queue tasks."
            else:
                queue["status"] = "completed" if items else "empty"
                queue["completed_at"] = _utc_now()
                queue["next_action"] = "All queued Work Orders completed."
            paths = self.patch_plan_store.write_work_order_queue(queue)
        result = {
            "schema": "phoenix_work_order_queue_run_v1",
            "status": queue.get("status"),
            "queue": queue,
            "paths": paths,
            "executed": executed,
            "blockers": queue.get("blockers") or [],
            "next_action": queue.get("next_action"),
        }
        self._attach_work_order_queue_dossier(result, queue)
        result["text"] = self.format_work_order_queue_result(result)
        return result

    def retry_work_order_queue_task(self, task_id: str = "", reason: str = "") -> dict[str, Any]:
        return self._update_work_order_queue_task(action="retry", task_id=task_id, reason=reason)

    def skip_work_order_queue_task(self, task_id: str = "", reason: str = "") -> dict[str, Any]:
        return self._update_work_order_queue_task(action="skip", task_id=task_id, reason=reason)

    def resume_work_order_queue(self, *, max_tasks: int | None = None) -> dict[str, Any]:
        return self.run_work_order_queue(max_tasks=max_tasks)

    def generate_work_order_queue_dossier(self, queue: dict[str, Any] | None = None) -> dict[str, Any]:
        if queue is None:
            queue = self.patch_plan_store.read_latest_work_order_queue()
        queue = dict(queue or {})
        dossier = self.patch_plan_store.build_work_order_queue_dossier(
            queue,
            target_version=str(self.autopilot_config.get("target_version") or ""),
            title=f"Phoenix {self.autopilot_config.get('target_version') or 'work'} queue dossier",
        )
        paths = self.patch_plan_store.write_work_order_queue_dossier(dossier)
        result = {
            "schema": "phoenix_work_order_queue_dossier_result_v1",
            "status": dossier.get("readiness"),
            "queue": queue,
            "dossier": dossier,
            "paths": paths,
            "blockers": dossier.get("blockers") or [],
            "next_action": dossier.get("next_action"),
        }
        result["text"] = self.format_work_order_queue_dossier_result(result)
        return result

    def generate_autonomy_acceptance_dossier(self, baseline_version: str = "") -> dict[str, Any]:
        target = str(self.autopilot_config.get("target_version") or "").strip()
        stage = str(self.autopilot_config.get("active_stage") or target).strip()
        if not target:
            target = stage or "phoenix"
        preflight = PhoenixReleasePreflight(self.root)
        dossier = preflight.build_autonomy_acceptance_dossier(
            target,
            baseline_version=baseline_version,
            scope_note=(
                "Local-first Phoenix autonomy closure for Work Orders, Patch Loop, Semantic Gate, "
                "Repair Loop, Queue Recovery, Research Memory, queue dossiers, candidate commits, "
                "and release gates. GPT provider integration remains explicitly deferred."
            ),
        )
        paths = preflight.write_autonomy_acceptance_dossier(dossier)
        text = Path(paths["summary_path"]).read_text(encoding="utf-8", errors="replace")
        return {
            "schema": "phoenix_autonomy_acceptance_dossier_result_v1",
            "status": dossier.get("readiness"),
            "version": target,
            "baseline_version": baseline_version,
            "dossier": dossier,
            "paths": paths,
            "blockers": dossier.get("blockers") or [],
            "warnings": dossier.get("warnings") or [],
            "next_action": dossier.get("next_action"),
            "text": text,
        }

    def _attach_work_order_queue_dossier(self, result: dict[str, Any], queue: dict[str, Any]) -> None:
        try:
            dossier_result = self.generate_work_order_queue_dossier(queue)
            result["dossier"] = dossier_result.get("dossier") or {}
            result["dossier_paths"] = dossier_result.get("paths") or {}
        except Exception as exc:
            result["dossier_error"] = str(exc)

    def _update_work_order_queue_task(self, *, action: str, task_id: str = "", reason: str = "") -> dict[str, Any]:
        queue = self.patch_plan_store.read_latest_work_order_queue()
        queue = dict(queue or {})
        items = [dict(item) for item in queue.get("items") or []]
        queue["items"] = items
        task = self._select_queue_recovery_task(items, task_id)
        if not self._is_queue_recovery_candidate(task):
            task_name = task.get("work_order_id") or task.get("task_id") or "(unknown)"
            raise ValueError(f"Queue task is not blocked and cannot be recovered: {task_name}")
        now = _utc_now()
        task.setdefault("evidence_chain", [])
        reason = reason.strip() or ("Retry requested by user." if action == "retry" else "Skipped by user.")
        if action == "retry":
            task["status"] = "retry_ready"
            task["retry_count"] = int(task.get("retry_count") or 0) + 1
            task["blockers"] = []
            task["completed_at"] = ""
            task["skip_reason"] = ""
            task["recovery_action"] = "retry_ready"
            task["result_summary"] = reason
            task["updated_at"] = now
            task["evidence_chain"].append(
                {
                    "kind": "queue_retry",
                    "summary": reason,
                    "retry_count": task.get("retry_count"),
                    "time": now,
                }
            )
        elif action == "skip":
            task["status"] = "skipped"
            task["skip_reason"] = reason
            task["blockers"] = []
            task["recovery_action"] = "skipped"
            task["result_summary"] = reason
            task["completed_at"] = now
            task["updated_at"] = now
            task["evidence_chain"].append(
                {
                    "kind": "queue_skip",
                    "summary": reason,
                    "time": now,
                }
            )
        else:
            raise ValueError(f"Unsupported queue task action: {action}")
        self._recalculate_work_order_queue(queue)
        paths = self.patch_plan_store.write_work_order_queue(queue)
        result = {
            "schema": "phoenix_work_order_queue_action_v1",
            "action": action,
            "status": queue.get("status"),
            "queue": queue,
            "task": task,
            "paths": paths,
            "blockers": queue.get("blockers") or [],
            "next_action": queue.get("next_action"),
        }
        self._attach_work_order_queue_dossier(result, queue)
        result["text"] = self.format_work_order_queue_result(result)
        return result

    def _select_queue_recovery_task(self, items: list[dict[str, Any]], task_id: str = "") -> dict[str, Any]:
        clean = str(task_id or "").strip()
        if clean:
            for item in items:
                if clean in {str(item.get("task_id") or ""), str(item.get("work_order_id") or "")}:
                    return item
            raise ValueError(f"Queue task not found: {clean}")
        for item in items:
            if self._is_queue_recovery_candidate(item):
                return item
        raise ValueError("No blocked queue task is available for recovery.")

    def _is_queue_recovery_candidate(self, item: dict[str, Any]) -> bool:
        status = str(item.get("status") or "")
        if status in {"completed", "skipped", "queued", "retry_ready"}:
            return False
        return bool(status or item.get("blockers") or item.get("recovery_action") == "retry_or_skip")

    def _recalculate_work_order_queue(self, queue: dict[str, Any]) -> None:
        items = queue.get("items") or []
        blocked_items = [
            item
            for item in items
            if str(item.get("status") or "") not in {"completed", "skipped", "queued", "retry_ready"}
            or item.get("blockers")
        ]
        runnable = [item for item in items if str(item.get("status") or "") in {"queued", "retry_ready"}]
        if blocked_items:
            queue["status"] = "blocked"
            queue["blockers"] = [
                f"{item.get('work_order_id')}: " + "; ".join(item.get("blockers") or [str(item.get("status"))])
                for item in blocked_items
            ]
            queue["next_action"] = "Retry or skip blocked queue tasks before continuing."
        elif runnable:
            queue["status"] = "paused"
            queue["blockers"] = []
            queue["next_action"] = "Run or resume the queue to continue ready Work Orders."
        else:
            queue["status"] = "completed" if items else "empty"
            queue["blockers"] = []
            queue["completed_at"] = queue.get("completed_at") or _utc_now()
            queue["next_action"] = "All queued Work Orders completed or skipped."
        queue["updated_at"] = _utc_now()

    def _queue_memory_summary(self, loop_result: dict[str, Any]) -> str:
        memory = loop_result.get("research_memory") or {}
        records = memory.get("records") or []
        if memory:
            return (
                f"Research Memory project={memory.get('project_id') or '(none)'} "
                f"records={len(records)} errors={len(memory.get('errors') or [])}"
            )
        counts: list[str] = []
        for item in loop_result.get("iterations") or []:
            context = item.get("memory_context") or {}
            if context:
                counts.append(str(context.get("hit_count", 0)))
        if counts:
            return "Memory hits by iteration: " + ", ".join(counts)
        return ""

    def _queue_eval_regression_summary(self, loop_result: dict[str, Any]) -> str:
        summaries: list[str] = []
        for item in loop_result.get("iterations") or []:
            eval_result = item.get("eval_regression") or {}
            if not eval_result:
                continue
            summaries.append(
                f"ok={eval_result.get('ok')} "
                f"passed={eval_result.get('passed', 0)} "
                f"failed={eval_result.get('failed', 0)} "
                f"inconclusive={eval_result.get('inconclusive', 0)}"
            )
        return "; ".join(summaries)

    def format_work_order_queue_result(self, result: dict[str, Any]) -> str:
        queue = result.get("queue") or {}
        paths = result.get("paths") or {}
        dossier = result.get("dossier") or {}
        dossier_paths = result.get("dossier_paths") or {}
        lines = [
            "# Phoenix Work Order Queue",
            "",
            f"Status: {queue.get('status')}",
            f"Queue: {queue.get('queue_id')}",
            f"Title: {queue.get('title')}",
            f"Executed this run: {result.get('executed', 0)}",
        ]
        if dossier:
            lines.extend(
                [
                    f"Readiness: {dossier.get('readiness')}",
                    f"Completion: {dossier.get('completion_percent')}%",
                    f"Evidence items: {dossier.get('evidence_count', 0)}",
                ]
            )
        lines.extend(
            [
                "",
                "Files:",
                f"- JSON: {paths.get('json_path')}",
                f"- Markdown: {paths.get('summary_path')}",
                f"- Dossier JSON: {dossier_paths.get('json_path', '')}",
                f"- Dossier Markdown: {dossier_paths.get('summary_path', '')}",
                "",
                "Next action:",
                str(queue.get("next_action") or result.get("next_action") or ""),
                "",
                "Tasks:",
            ]
        )
        for item in queue.get("items") or []:
            lines.append(
                f"- #{item.get('position')} {item.get('status')} "
                f"task={item.get('task_id')} work_order={item.get('work_order_id')} "
                f"attempts={item.get('attempts', 0)} retries={item.get('retry_count', 0)}"
            )
            if item.get("result_summary"):
                lines.append(f"  result: {item.get('result_summary')}")
            if item.get("skip_reason"):
                lines.append(f"  skip: {item.get('skip_reason')}")
            if item.get("memory_summary"):
                lines.append(f"  memory: {item.get('memory_summary')}")
            if item.get("eval_regression_summary"):
                lines.append(f"  eval: {item.get('eval_regression_summary')}")
            for blocker in item.get("blockers") or []:
                lines.append(f"  blocker: {blocker}")
            evidence = item.get("evidence_chain") or []
            if evidence:
                lines.append(f"  evidence: {len(evidence)} item(s)")
        blockers = queue.get("blockers") or []
        if blockers:
            lines.extend(["", "Queue blockers:"])
            lines.extend(f"- {item}" for item in blockers)
        if result.get("dossier_error"):
            lines.extend(["", f"Dossier error: {result.get('dossier_error')}"])
        return "\n".join(lines).rstrip()

    def format_work_order_queue_dossier_result(self, result: dict[str, Any]) -> str:
        dossier = result.get("dossier") or {}
        paths = result.get("paths") or {}
        counts = dossier.get("counts") or {}
        lines = [
            "# Phoenix Work Order Queue Dossier",
            "",
            f"Status: {dossier.get('readiness')}",
            f"Queue: {dossier.get('queue_id')}",
            f"Completion: {dossier.get('completion_percent')}%",
            f"Settled: {dossier.get('settled_percent')}%",
            f"Evidence items: {dossier.get('evidence_count', 0)}",
            f"Tasks: total={counts.get('total', 0)} completed={counts.get('completed', 0)} "
            f"skipped={counts.get('skipped', 0)} runnable={counts.get('runnable', 0)} blocked={counts.get('blocked', 0)}",
            "",
            "Files:",
            f"- JSON: {paths.get('json_path')}",
            f"- Markdown: {paths.get('summary_path')}",
            "",
            "Recommended actions:",
        ]
        lines.extend(f"- {item}" for item in dossier.get("recommended_actions") or [])
        blockers = dossier.get("blockers") or []
        if blockers:
            lines.extend(["", "Blockers:"])
            lines.extend(f"- {item}" for item in blockers)
        memory = dossier.get("memory_summaries") or []
        if memory:
            lines.extend(["", "Research Memory:"])
            lines.extend(f"- {item}" for item in memory)
        evals = dossier.get("eval_regression_summaries") or []
        if evals:
            lines.extend(["", "Eval regression:"])
            lines.extend(f"- {item}" for item in evals)
        return "\n".join(lines).rstrip()

    def run_patch_repair_loop(
        self,
        proposal_diff: str = "",
        semantic_review: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        stage = str(self.autopilot_config.get("active_stage") or "v0.4")
        target = str(self.autopilot_config.get("target_version") or "v1.0")
        loop_id = _dt.datetime.now().strftime("patch_loop_%Y%m%d_%H%M%S")
        max_iterations = self._patch_loop_max_iterations()
        allow_apply = bool(self.autopilot_config.get("patch_loop_allow_apply", False))
        require_approval = bool(self.autopilot_config.get("patch_loop_require_approval", True))
        approved_for_apply = bool(allow_apply and not require_approval)
        auto_repair = bool(self.autopilot_config.get("patch_loop_auto_repair", True))
        max_repair_attempts = self._patch_loop_max_repair_attempts(max_iterations)
        semantic_review_required = bool(self.autopilot_config.get("patch_loop_semantic_review_required", True))
        verify_command = str(self.autopilot_config.get("patch_loop_verify_command") or "").strip()
        eval_regression_enabled = bool(self.autopilot_config.get("patch_loop_eval_regression_enabled", True))
        eval_regression_blocking = bool(self.autopilot_config.get("patch_loop_eval_regression_blocking", False))
        workflow = ControlledPatchWorkflow(self.root)
        iterations: list[dict[str, Any]] = []
        blockers: list[str] = []
        repair_attempts_used = 0
        status = "blocked"
        next_action = "Inspect the patch loop record and repair the blocker."

        try:
            work_order = self.patch_plan_store.read_latest_work_order()
        except Exception:
            work_order = self.create_patch_work_order().get("work_order") or {}

        current_work_order = work_order
        seeded_diff = proposal_diff.strip()
        for index in range(1, max_iterations + 1):
            if self.stop_requested():
                status = "stopped"
                next_action = "Clear the Autopilot stop request before continuing the patch loop."
                break
            iteration: dict[str, Any] = {
                "iteration": index,
                "work_order_id": current_work_order.get("work_order_id", ""),
                "work_order_source": current_work_order.get("source", ""),
                "attempt_type": "repair"
                if str(current_work_order.get("source") or "") == "verification_failure_repair"
                else "initial",
                "repair_attempt": repair_attempts_used
                if str(current_work_order.get("source") or "") == "verification_failure_repair"
                else 0,
                "status": "running",
                "session_id": "",
                "proposal_source": "provided" if seeded_diff else "model",
                "artifacts": {},
                "blockers": [],
            }
            iterations.append(iteration)
            try:
                inputs = self.patch_plan_store.patch_lab_inputs(current_work_order)
                target_files = list(inputs.get("target_files") or [])
                requirement = str(inputs.get("requirement") or "")
                memory_context = self._patch_loop_memory_context(current_work_order, inputs, target=target, stage=stage)
                iteration["memory_context"] = memory_context
                session_id = workflow.start_session(
                    requirement=requirement,
                    selected_paths=target_files,
                    metadata={
                        "source": "autopilot_patch_loop",
                        "loop_id": loop_id,
                        "iteration": index,
                        "target_version": target,
                        "active_stage": stage,
                        "work_order_id": current_work_order.get("work_order_id", ""),
                        "allow_apply": allow_apply,
                        "require_approval": require_approval,
                        "auto_repair": auto_repair,
                        "max_repair_attempts": max_repair_attempts,
                        "repair_attempt": iteration.get("repair_attempt", 0),
                        "semantic_review_required": semantic_review_required,
                        "memory_context": self._patch_loop_memory_context_summary(memory_context),
                    },
                )
                iteration["session_id"] = session_id
            except Exception as exc:
                message = f"Patch loop could not prepare work order inputs: {exc}"
                iteration["status"] = "blocked"
                iteration["blockers"].append(message)
                blockers.append(message)
                break

            diff_text = seeded_diff
            model_payload: dict[str, Any] = {}
            if not diff_text:
                model_payload = self._generate_patch_loop_diff(
                    loop_id=loop_id,
                    iteration=index,
                    work_order=current_work_order,
                    inputs=inputs,
                    memory_context=memory_context,
                )
                diff_text = str(model_payload.get("diff") or "").strip()
                iteration["model_generation"] = model_payload
            seeded_diff = ""
            if not diff_text:
                message = "No unified diff was produced. Patch loop is waiting for a model proposal or manual diff."
                iteration["status"] = "waiting_for_proposal"
                iteration["blockers"].append(message)
                blockers.append(message)
                status = "waiting_for_proposal"
                next_action = "Generate a patch proposal in Patch Lab or rerun with patch-capable models."
                break
            if not diff_text.endswith("\n"):
                diff_text += "\n"

            proposal_path = self._write_patch_loop_diff(session_id, diff_text)
            iteration["artifacts"]["proposal_diff"] = proposal_path
            manifest = workflow.build_patch_manifest(
                diff_text,
                requirement=requirement,
                allowed_paths=target_files,
                approved=approved_for_apply,
                verification_command=verify_command,
            )
            manifest_files = workflow.write_patch_manifest(session_id, manifest)
            manifest["manifest_files"] = manifest_files
            try:
                Path(manifest_files["manifest_path"]).write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception:
                pass
            iteration["artifacts"]["manifest"] = manifest_files

            review_status = "completed" if (manifest.get("check") or {}).get("ok") else "blocked"
            pipeline = workflow.build_patch_pipeline_plan(
                manifest,
                review_status=review_status,
                work_order=current_work_order,
            )
            pipeline_files = workflow.write_patch_pipeline_plan(session_id, pipeline)
            pipeline["pipeline_files"] = pipeline_files
            iteration["artifacts"]["pipeline"] = pipeline_files
            iteration["manifest"] = {
                "risk_level": manifest.get("risk_level"),
                "can_apply": manifest.get("can_apply"),
                "approved": manifest.get("approved"),
                "touched_files": manifest.get("touched_files") or [],
                "check_ok": bool((manifest.get("check") or {}).get("ok")),
            }

            if not (manifest.get("check") or {}).get("ok"):
                message = str((manifest.get("check") or {}).get("message") or "Patch check failed.")
                iteration["status"] = "blocked"
                iteration["blockers"].append(message)
                blockers.append(message)
                status = "blocked"
                next_action = "Ask the patch models for a corrected diff that passes `git apply --check`."
                break

            if not approved_for_apply:
                iteration["status"] = "waiting_for_approval"
                status = "waiting_for_approval"
                next_action = (
                    "Open Patch Lab, inspect the proposal/manifest/pipeline, approve deliberately, "
                    "or enable controlled apply only for trusted scopes."
                )
                break

            semantic_gate = self._normalize_patch_semantic_review(semantic_review)
            if semantic_gate is None:
                semantic_gate = self._run_patch_semantic_review(
                    loop_id=loop_id,
                    iteration=index,
                    work_order=current_work_order,
                    inputs=inputs,
                    diff_text=diff_text,
                    manifest=manifest,
                    memory_context=memory_context,
                )
            expected_subject, review_evidence, review_snapshot = self._patch_review_materials(
                current_work_order, inputs, diff_text, manifest
            )
            if isinstance(semantic_gate.get("reviews"), list):
                # Recheck raw participant reports against current trusted input;
                # callers cannot authorize apply by supplying qualified flags.
                expected_models = self._patch_loop_semantic_review_models()
                expected_runner = CommitteeRunner(
                    self._committee_config_for_models(expected_models), self.committee_config_path
                )
                rebound = aggregate_review_results(
                    semantic_gate["reviews"],
                    expected_subject_hash=expected_subject,
                    evidence_refs=review_evidence,
                    required_evidence_refs=review_evidence,
                    required_aliases=expected_models,
                    required_participants=expected_runner.expected_review_participants(expected_models),
                    dry_run=bool(semantic_gate.get("dry_run")),
                    subject_current=self._review_material_available(review_snapshot),
                )
                semantic_gate.update(rebound)
                semantic_gate["ok"] = review_gate_passed(rebound)
            semantic_apply_blocked = bool(semantic_review_required and not semantic_gate.get("ok"))
            semantic_gate["apply_blocked"] = semantic_apply_blocked
            semantic_files = self._write_patch_semantic_review(session_id, semantic_gate)
            iteration["semantic_review"] = {
                "required": semantic_review_required,
                "ok": bool(semantic_gate.get("ok")),
                "verdict": semantic_gate.get("verdict"),
                "reason": semantic_gate.get("reason") or semantic_gate.get("error") or "",
                "models": semantic_gate.get("models") or [],
                "dry_run": bool(semantic_gate.get("dry_run")),
                "report_path": semantic_gate.get("report_path", ""),
                "apply_blocked": semantic_apply_blocked,
                "evidence_files": semantic_files,
            }
            iteration["artifacts"]["semantic_review"] = semantic_files
            if semantic_apply_blocked:
                message = (
                    "Semantic review gate blocked apply: "
                    f"{semantic_gate.get('verdict') or 'NO_VERDICT'} - "
                    f"{semantic_gate.get('reason') or semantic_gate.get('error') or 'No explicit approval.'}"
                )
                iteration["status"] = "semantic_review_blocked"
                iteration["blockers"].append(message)
                blockers.append(message)
                status = "semantic_review_blocked"
                next_action = "Revise the diff or obtain an explicit semantic APPROVE before controlled apply."
                break

            apply_result = workflow.apply_patch(diff_text, approved=True, allowed_paths=target_files).to_dict()
            iteration["apply_result"] = apply_result
            pipeline = workflow.build_patch_pipeline_plan(
                manifest,
                review_status="completed",
                work_order=current_work_order,
                apply_result=apply_result,
            )
            pipeline_files = workflow.write_patch_pipeline_plan(session_id, pipeline)
            pipeline["pipeline_files"] = pipeline_files
            iteration["artifacts"]["pipeline"] = pipeline_files
            if not apply_result.get("ok"):
                message = str(apply_result.get("message") or "Patch apply failed.")
                iteration["status"] = "blocked"
                iteration["blockers"].append(message)
                blockers.append(message)
                status = "blocked"
                next_action = "Revise the diff or rollback before continuing."
                break

            verify_result = workflow.verify(
                apply_result.get("touched_files") or manifest.get("touched_files") or [],
                command=verify_command,
            )
            iteration["verify_result"] = verify_result
            if eval_regression_enabled:
                eval_regression = self._run_patch_loop_eval_regression(
                    memory_context=memory_context,
                    diff_text=diff_text,
                    verify_result=verify_result,
                    iteration=iteration,
                )
                iteration["eval_regression"] = eval_regression
            pipeline = workflow.build_patch_pipeline_plan(
                manifest,
                review_status="completed",
                work_order=current_work_order,
                apply_result=apply_result,
                verify_result=verify_result,
            )
            pipeline_files = workflow.write_patch_pipeline_plan(session_id, pipeline)
            pipeline["pipeline_files"] = pipeline_files
            iteration["artifacts"]["pipeline"] = pipeline_files
            if verify_result.get("ok"):
                eval_regression = iteration.get("eval_regression") or {}
                if eval_regression_blocking and eval_regression and not eval_regression.get("ok", True):
                    message = str(eval_regression.get("summary") or "Research Memory eval regression did not pass.")
                    iteration["status"] = "eval_regression_blocked"
                    iteration["blockers"].append(message)
                    blockers.append(message)
                    status = "eval_regression_blocked"
                    next_action = "Inspect the Research Memory eval regression before accepting this patch-loop result."
                    break
                iteration["status"] = "verified"
                status = "verified"
                next_action = "Preserve the patch-loop evidence and proceed to release verification."
                break

            failure_sample = workflow.build_verification_failure_sample(
                verify_result,
                touched_files=apply_result.get("touched_files") or manifest.get("touched_files") or [],
                requirement=requirement,
                work_order=current_work_order,
                manifest=manifest,
                pipeline=pipeline,
                apply_result=apply_result,
            )
            failure_files = workflow.write_verification_failure_sample(session_id, failure_sample)
            repair_work_order = self.patch_plan_store.build_repair_work_order_from_failure(
                original_work_order=current_work_order,
                failure_sample=failure_sample,
                editable_paths=apply_result.get("touched_files") or manifest.get("touched_files") or [],
            )
            repair_paths = self.patch_plan_store.write_work_order(repair_work_order)
            iteration["status"] = "repair_work_order_created"
            iteration["artifacts"]["verification_failure"] = failure_files
            iteration["artifacts"]["repair_work_order"] = repair_paths
            repair_status = {
                "auto_repair_enabled": auto_repair,
                "repair_attempts_used": repair_attempts_used,
                "max_repair_attempts": max_repair_attempts,
                "repair_work_order_id": repair_work_order.get("work_order_id", ""),
                "will_retry": False,
                "next_iteration": None,
                "limit_reason": "",
            }
            current_work_order = repair_work_order
            if auto_repair and repair_attempts_used < max_repair_attempts and index < max_iterations:
                repair_attempts_used += 1
                repair_status["repair_attempts_used"] = repair_attempts_used
                repair_status["will_retry"] = True
                repair_status["next_iteration"] = index + 1
                iteration["repair"] = repair_status
                status = "repair_retry_pending"
                next_action = (
                    f"Automatic repair attempt {repair_attempts_used}/{max_repair_attempts} "
                    "will generate a repair diff, run semantic review, apply, and verify next."
                )
                continue
            if not auto_repair:
                repair_status["limit_reason"] = "Auto repair is disabled."
                status = "repair_needed"
                next_action = "Auto repair is disabled; inspect the repair Work Order before continuing manually."
            elif repair_attempts_used >= max_repair_attempts:
                message = f"Auto repair attempt limit reached ({repair_attempts_used}/{max_repair_attempts})."
                repair_status["limit_reason"] = message
                iteration["blockers"].append(message)
                blockers.append(message)
                status = "blocked"
                next_action = (
                    "Inspect the repair Work Order and raise the repair limit only if the scope is still safe."
                )
            else:
                repair_status["limit_reason"] = "Patch loop reached max iterations."
                status = "repair_needed"
                next_action = (
                    "Patch loop reached its iteration limit after verification failure; inspect the repair Work Order."
                )
            iteration["repair"] = repair_status
            break

        if status == "repair_needed" and len(iterations) >= max_iterations:
            status = "blocked"
            next_action = (
                "Patch loop reached its iteration limit after verification failure; inspect the repair Work Order."
            )
            blockers.append("Patch loop reached max iterations before verification passed.")

        result = {
            "schema": "phoenix_autopilot_patch_loop_v1",
            "loop_id": loop_id,
            "created_at": _utc_now(),
            "target_version": target,
            "active_stage": stage,
            "status": status,
            "max_iterations": max_iterations,
            "allow_apply": allow_apply,
            "require_approval": require_approval,
            "approved_for_apply": approved_for_apply,
            "auto_repair": auto_repair,
            "max_repair_attempts": max_repair_attempts,
            "repair_attempts_used": repair_attempts_used,
            "semantic_review_required": semantic_review_required,
            "verify_command": verify_command,
            "eval_regression_enabled": eval_regression_enabled,
            "eval_regression_blocking": eval_regression_blocking,
            "iterations": iterations,
            "blockers": blockers,
            "next_action": next_action,
        }
        record_paths = self._write_patch_loop_record(result)
        result["records"] = record_paths
        result["research_memory"] = self._record_patch_loop_research_memory(result)
        self._write_patch_loop_record(result)
        self._record_patch_loop_stage_progress(result)
        result["text"] = self.format_patch_loop_result(result)
        return result

    def _patch_loop_memory_context(
        self,
        work_order: dict[str, Any],
        inputs: dict[str, Any],
        *,
        target: str,
        stage: str,
    ) -> dict[str, Any]:
        context: dict[str, Any] = {
            "schema": "phoenix_patch_loop_memory_context_v1",
            "enabled": bool(
                self.autopilot_config.get("patch_loop_memory_lookup_enabled", True)
                and self.autopilot_config.get("patch_loop_research_memory_enabled", True)
            ),
            "project_id": "",
            "target_version": target,
            "active_stage": stage,
            "query": "",
            "hit_count": 0,
            "deduped_count": 0,
            "hits": {
                "failures": [],
                "eval_cases": [],
                "decisions": [],
                "hypotheses": [],
                "evidence": [],
            },
            "errors": [],
        }
        if not context["enabled"]:
            return context
        try:
            project = self._patch_loop_research_project({"target_version": target, "active_stage": stage})
            project_id = str(project.get("project_id") or "")
            context["project_id"] = project_id
            query = "\n".join(
                [
                    str(work_order.get("work_order_id") or ""),
                    str(work_order.get("requirement") or ""),
                    str(work_order.get("objective") or ""),
                    str(work_order.get("next_action") or ""),
                    str(inputs.get("requirement") or ""),
                    "\n".join(str(item) for item in inputs.get("editable_paths") or []),
                ]
            ).strip()
            context["query"] = self._clip_text(query, 2000)
            limit = self._patch_loop_memory_lookup_limit()
            per_kind_limit = max(1, min(limit, 4))
            kind_map = {
                "failures": "failures",
                "eval_cases": "eval_cases",
                "decisions": "decisions",
                "hypotheses": "hypotheses",
                "evidence": "evidence",
            }
            for output_kind, store_kind in kind_map.items():
                records = self.research_store.read_records(project_id, store_kind)
                context["deduped_count"] = int(context.get("deduped_count") or 0) + self._research_duplicate_count(
                    output_kind,
                    records,
                )
                hits = self._rank_research_memory_records(
                    records,
                    output_kind,
                    query,
                    inputs.get("editable_paths") or [],
                    per_kind_limit,
                )
                context["hits"][output_kind] = hits
            context["hit_count"] = sum(len(items) for items in (context.get("hits") or {}).values())
        except Exception as exc:
            context["errors"].append(str(exc))
        return context

    def _patch_loop_memory_lookup_limit(self) -> int:
        try:
            value = int(self.autopilot_config.get("patch_loop_memory_lookup_limit") or 8)
        except (TypeError, ValueError):
            value = 8
        return min(max(value, 1), 20)

    def _rank_research_memory_records(
        self,
        records: list[dict[str, Any]],
        kind: str,
        query: str,
        editable_paths: Iterable[str],
        limit: int,
    ) -> list[dict[str, Any]]:
        query_tokens = set(self._memory_tokens(query))
        path_tokens = [str(path).lower() for path in editable_paths if str(path).strip()]
        ranked: list[tuple[float, int, dict[str, Any]]] = []
        recent_offset = max(len(records), 1)
        for index, record in enumerate(records):
            text = self._research_record_search_text(record, kind)
            lower = text.lower()
            score = 0.0
            if query_tokens:
                record_tokens = set(self._memory_tokens(text))
                score += float(len(query_tokens & record_tokens))
            for path in path_tokens:
                if path and path in lower:
                    score += 4.0
                name = Path(path).name.lower()
                if name and name in lower:
                    score += 2.0
            if str(record.get("id") or "").lower() in query.lower():
                score += 6.0
            recency = (index + 1) / recent_offset
            score += recency * 0.05
            if score <= 0.05 and kind not in {"decisions", "hypotheses"}:
                continue
            ranked.append((score, index, record))
        ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
        deduped: list[tuple[float, dict[str, Any]]] = []
        seen_fingerprints = set()
        for score, _index, record in ranked:
            fingerprint = self._research_record_fingerprint(kind, record)
            if fingerprint in seen_fingerprints:
                continue
            seen_fingerprints.add(fingerprint)
            deduped.append((score, record))
            if len(deduped) >= limit:
                break
        return [self._summarize_research_record(kind, record, score) for score, record in deduped]

    def _research_duplicate_count(self, kind: str, records: list[dict[str, Any]]) -> int:
        seen = set()
        duplicates = 0
        for record in records:
            fingerprint = self._research_record_fingerprint(kind, record)
            if fingerprint in seen:
                duplicates += 1
            seen.add(fingerprint)
        return duplicates

    def _research_record_fingerprint(self, kind: str, record: dict[str, Any]) -> str:
        if kind == "failures":
            fields = [record.get("task"), record.get("output"), record.get("expected"), record.get("reason")]
        elif kind == "eval_cases":
            fields = [record.get("input"), record.get("expected"), record.get("bad_output"), record.get("grading_note")]
        elif kind == "decisions":
            fields = [record.get("decision"), record.get("rationale")]
        elif kind == "hypotheses":
            fields = [record.get("statement"), record.get("confidence")]
        else:
            fields = [
                record.get("summary"),
                record.get("source_type"),
                record.get("source_path"),
                record.get("content"),
            ]
        text = "\n".join(str(item or "").strip().lower() for item in fields if str(item or "").strip())
        return re.sub(r"\s+", " ", text)[:2000] or str(record.get("id") or "")

    def _memory_tokens(self, text: str) -> list[str]:
        return [
            item.lower()
            for item in re.findall(r"[A-Za-z0-9_./:-]{2,}|[\u4e00-\u9fff]", str(text or ""))
            if item.strip()
        ]

    def _research_record_search_text(self, record: dict[str, Any], kind: str) -> str:
        fields = [
            record.get("id"),
            record.get("kind"),
            record.get("summary"),
            record.get("content"),
            record.get("source_path"),
            record.get("task"),
            record.get("output"),
            record.get("expected"),
            record.get("reason"),
            record.get("model"),
            record.get("input"),
            record.get("bad_output"),
            record.get("grading_note"),
            record.get("decision"),
            record.get("rationale"),
            record.get("statement"),
            record.get("confidence"),
        ]
        metadata = record.get("metadata") or {}
        if isinstance(metadata, dict):
            fields.append(json.dumps(metadata, ensure_ascii=False, sort_keys=True))
        return "\n".join(str(item) for item in fields if item)

    def _summarize_research_record(self, kind: str, record: dict[str, Any], score: float) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": str(record.get("id") or ""),
            "kind": kind,
            "score": round(float(score), 3),
            "created_at": str(record.get("created_at") or ""),
        }
        if kind == "failures":
            item.update(
                {
                    "task": self._clip_text(str(record.get("task") or ""), 500),
                    "reason": self._clip_text(str(record.get("reason") or ""), 500),
                    "expected": self._clip_text(str(record.get("expected") or ""), 500),
                    "bad_output": self._clip_text(str(record.get("output") or ""), 700),
                    "model": str(record.get("model") or ""),
                }
            )
        elif kind == "eval_cases":
            item.update(
                {
                    "input": self._clip_text(str(record.get("input") or ""), 600),
                    "expected": self._clip_text(str(record.get("expected") or ""), 500),
                    "bad_output": self._clip_text(str(record.get("bad_output") or ""), 700),
                    "grading_note": self._clip_text(str(record.get("grading_note") or ""), 500),
                    "source_failure_id": str(record.get("source_failure_id") or ""),
                }
            )
        elif kind == "decisions":
            item.update(
                {
                    "decision": self._clip_text(str(record.get("decision") or ""), 700),
                    "rationale": self._clip_text(str(record.get("rationale") or ""), 700),
                    "evidence_ids": list(record.get("evidence_ids") or []),
                }
            )
        elif kind == "hypotheses":
            item.update(
                {
                    "statement": self._clip_text(str(record.get("statement") or ""), 700),
                    "confidence": str(record.get("confidence") or ""),
                    "evidence_ids": list(record.get("evidence_ids") or []),
                }
            )
        else:
            item.update(
                {
                    "summary": self._clip_text(str(record.get("summary") or ""), 700),
                    "source_type": str(record.get("source_type") or ""),
                    "source_path": str(record.get("source_path") or ""),
                    "content": self._clip_text(str(record.get("content") or ""), 700),
                }
            )
        return item

    def _patch_loop_memory_context_summary(self, memory_context: dict[str, Any]) -> dict[str, Any]:
        hits = memory_context.get("hits") or {}
        return {
            "enabled": bool(memory_context.get("enabled")),
            "project_id": memory_context.get("project_id", ""),
            "hit_count": memory_context.get("hit_count", 0),
            "deduped_count": memory_context.get("deduped_count", 0),
            "hits": {kind: len(items or []) for kind, items in hits.items()},
            "errors": list(memory_context.get("errors") or []),
        }

    def _format_patch_loop_memory_prompt(self, memory_context: dict[str, Any] | None) -> str:
        if not memory_context or not memory_context.get("enabled"):
            return ""
        hits = memory_context.get("hits") or {}
        if not memory_context.get("hit_count"):
            errors = memory_context.get("errors") or []
            suffix = "\n".join(f"- {item}" for item in errors)
            return "\n\nRelevant Research Memory:\n- No relevant records found." + (
                f"\nErrors:\n{suffix}" if suffix else ""
            )
        lines = [
            "",
            "",
            "Relevant Research Memory:",
            f"- Project: {memory_context.get('project_id') or '(none)'}",
            f"- Deduped records: {memory_context.get('deduped_count', 0)}",
            "- Use these records as constraints. Avoid repeating bad outputs, respect prior decisions, and satisfy relevant eval expectations.",
        ]
        labels = [
            ("failures", "Prior failures"),
            ("eval_cases", "Eval cases"),
            ("decisions", "Decisions"),
            ("hypotheses", "Hypotheses"),
            ("evidence", "Evidence"),
        ]
        for kind, label in labels:
            items = hits.get(kind) or []
            if not items:
                continue
            lines.extend(["", f"{label}:"])
            for item in items:
                lines.append(self._format_memory_hit_for_prompt(kind, item))
        return "\n".join(lines)

    def _format_memory_hit_for_prompt(self, kind: str, item: dict[str, Any]) -> str:
        prefix = f"- {item.get('id') or '(no id)'} score={item.get('score')}: "
        if kind == "failures":
            return (
                prefix
                + f"task={item.get('task')}; expected={item.get('expected')}; "
                + f"bad_output={item.get('bad_output')}; reason={item.get('reason')}"
            )
        if kind == "eval_cases":
            return (
                prefix
                + f"input={item.get('input')}; expected={item.get('expected')}; "
                + f"bad_output={item.get('bad_output')}; grading={item.get('grading_note')}"
            )
        if kind == "decisions":
            return prefix + f"decision={item.get('decision')}; rationale={item.get('rationale')}"
        if kind == "hypotheses":
            return prefix + f"hypothesis={item.get('statement')}; confidence={item.get('confidence')}"
        return prefix + f"summary={item.get('summary')}; source={item.get('source_path') or item.get('source_type')}"

    def _run_patch_loop_eval_regression(
        self,
        *,
        memory_context: dict[str, Any],
        diff_text: str,
        verify_result: dict[str, Any],
        iteration: dict[str, Any],
    ) -> dict[str, Any]:
        eval_cases = list((memory_context.get("hits") or {}).get("eval_cases") or [])
        try:
            limit = int(self.autopilot_config.get("patch_loop_eval_case_limit") or 8)
        except (TypeError, ValueError):
            limit = 8
        eval_cases = eval_cases[: min(max(limit, 1), 50)]
        result: dict[str, Any] = {
            "schema": "phoenix_patch_loop_eval_regression_v1",
            "enabled": bool(self.autopilot_config.get("patch_loop_eval_regression_enabled", True)),
            "blocking": bool(self.autopilot_config.get("patch_loop_eval_regression_blocking", False)),
            "project_id": memory_context.get("project_id", ""),
            "total": len(eval_cases),
            "passed": 0,
            "failed": 0,
            "inconclusive": 0,
            "ok": True,
            "summary": "No relevant Research Memory eval cases were found.",
            "cases": [],
        }
        if not result["enabled"] or not eval_cases:
            return result
        haystack = "\n".join(
            [
                diff_text,
                str((verify_result or {}).get("stdout") or ""),
                str((verify_result or {}).get("stderr") or ""),
                str((iteration.get("semantic_review") or {}).get("reason") or ""),
            ]
        ).lower()
        for case in eval_cases:
            expected = str(case.get("expected") or "").strip()
            bad_output = str(case.get("bad_output") or "").strip()
            status = "inconclusive"
            reason = "Expected behavior was not directly observable in the diff or verification output."
            if bad_output and len(bad_output) >= 3 and bad_output.lower() in haystack:
                status = "failed"
                reason = "Saved bad output appeared again in the patch-loop diff or verification output."
            elif expected and len(expected) >= 3 and expected.lower() in haystack:
                status = "passed"
                reason = "Expected behavior appeared in the patch-loop diff or verification output."
            elif verify_result.get("ok") is False:
                status = "inconclusive"
                reason = "Verification failed before this eval case could be confirmed."
            result["cases"].append(
                {
                    "eval_case_id": case.get("id", ""),
                    "source_failure_id": case.get("source_failure_id", ""),
                    "status": status,
                    "reason": reason,
                    "expected": expected,
                    "bad_output": bad_output,
                    "score": case.get("score"),
                }
            )
            if status == "passed":
                result["passed"] += 1
            elif status == "failed":
                result["failed"] += 1
            else:
                result["inconclusive"] += 1
        result["ok"] = int(result["failed"]) == 0
        result["summary"] = (
            f"Research Memory eval regression: {result['passed']} passed, "
            f"{result['failed']} failed, {result['inconclusive']} inconclusive."
        )
        return result

    def _record_patch_loop_research_memory(self, result: dict[str, Any]) -> dict[str, Any]:
        memory = {
            "enabled": bool(self.autopilot_config.get("patch_loop_research_memory_enabled", True)),
            "project_id": "",
            "records": [],
            "errors": [],
        }
        if not memory["enabled"]:
            return memory
        try:
            project = self._patch_loop_research_project(result)
            project_id = str(project.get("project_id") or "")
            memory["project_id"] = project_id
            linked_evidence: list[str] = []

            def remember(kind: str, record: dict[str, Any]) -> None:
                if not isinstance(record, dict):
                    return
                item = {
                    "kind": kind,
                    "id": str(record.get("id") or ""),
                    "summary": str(
                        record.get("summary")
                        or record.get("decision")
                        or record.get("statement")
                        or record.get("task")
                        or ""
                    ),
                }
                if record.get("source_path"):
                    item["source_path"] = str(record.get("source_path"))
                memory["records"].append(item)

            loop_evidence = self.research_store.add_evidence(
                project_id,
                summary=(
                    f"Patch loop {result.get('loop_id')} finished with status {result.get('status')} "
                    f"for {result.get('target_version')}."
                ),
                source_type="patch_loop",
                source_path=self._research_source_path(result.get("records") or {}),
                metadata={
                    "loop_id": result.get("loop_id"),
                    "target_version": result.get("target_version"),
                    "active_stage": result.get("active_stage"),
                    "status": result.get("status"),
                    "next_action": result.get("next_action"),
                    "blockers": result.get("blockers") or [],
                    "records": result.get("records") or {},
                },
            )
            remember("evidence", loop_evidence)
            linked_evidence.append(str(loop_evidence["id"]))

            for iteration in result.get("iterations") or []:
                if not isinstance(iteration, dict):
                    continue
                for evidence in self._patch_loop_iteration_research_evidence(project_id, result, iteration):
                    remember("evidence", evidence)
                    linked_evidence.append(str(evidence["id"]))
                verify_result = iteration.get("verify_result") or {}
                if verify_result and not verify_result.get("ok"):
                    failure = self._record_patch_loop_failure(project_id, result, iteration, linked_evidence)
                    remember("failure", failure)
                    try:
                        eval_case = self.research_store.add_eval_case_from_failure(project_id, str(failure["id"]))
                        remember("eval_case", eval_case)
                    except Exception as exc:
                        memory["errors"].append(f"Eval case write failed: {exc}")

            evidence_for_decision = linked_evidence[:12]
            hypothesis = self.research_store.add_hypothesis(
                project_id,
                self._patch_loop_research_hypothesis(result),
                confidence=self._patch_loop_research_confidence(result),
                evidence_ids=evidence_for_decision,
            )
            remember("hypothesis", hypothesis)
            decision = self.research_store.add_decision(
                project_id,
                self._patch_loop_research_decision(result),
                rationale=self._patch_loop_research_rationale(result),
                evidence_ids=evidence_for_decision,
            )
            remember("decision", decision)
        except Exception as exc:
            memory["errors"].append(str(exc))
        return memory

    def _patch_loop_research_project(self, result: dict[str, Any]) -> dict[str, Any]:
        configured = str(self.autopilot_config.get("patch_loop_research_project_id") or "").strip()
        if configured:
            return self.research_store.load_project(configured)
        target = str(result.get("target_version") or self.autopilot_config.get("target_version") or "phoenix")
        stage = str(result.get("active_stage") or self.autopilot_config.get("active_stage") or target)
        required_tags = {"phoenix", "patch-loop", f"target:{target}"}
        for project in self.research_store.list_projects():
            tags = {str(item) for item in project.get("tags") or []}
            if required_tags.issubset(tags):
                return project
        return self.research_store.create_project(
            title=f"Phoenix {target} Patch Loop Memory",
            question=f"What patch-loop evidence, failures, decisions, and hypotheses should guide Phoenix {target}?",
            description=(
                "Automatically populated by Phoenix Autopilot patch/repair loops. "
                "Runtime records remain local under research_projects/."
            ),
            tags=["phoenix", "patch-loop", f"target:{target}", f"stage:{stage}"],
        )

    def _patch_loop_iteration_research_evidence(
        self,
        project_id: str,
        result: dict[str, Any],
        iteration: dict[str, Any],
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        artifacts = iteration.get("artifacts") or {}
        loop_id = str(result.get("loop_id") or "")
        iteration_no = iteration.get("iteration")
        base_metadata = {
            "loop_id": loop_id,
            "iteration": iteration_no,
            "session_id": iteration.get("session_id"),
            "work_order_id": iteration.get("work_order_id"),
            "work_order_source": iteration.get("work_order_source"),
            "attempt_type": iteration.get("attempt_type"),
            "repair_attempt": iteration.get("repair_attempt", 0),
            "status": iteration.get("status"),
        }
        manifest = iteration.get("manifest") or {}
        memory_context = iteration.get("memory_context") or {}
        if memory_context:
            summary = self._patch_loop_memory_context_summary(memory_context)
            records.append(
                self.research_store.add_evidence(
                    project_id,
                    summary=(
                        f"Research Memory lookup for {loop_id} iteration {iteration_no}: "
                        f"{summary.get('hit_count', 0)} relevant record(s)."
                    ),
                    source_type="research_memory_lookup",
                    content=self._clip_text(json.dumps(summary, ensure_ascii=False, indent=2), 4000),
                    metadata={**base_metadata, "memory_context": summary},
                )
            )
        if artifacts.get("manifest"):
            records.append(
                self.research_store.add_evidence(
                    project_id,
                    summary=(
                        f"Patch manifest for {loop_id} iteration {iteration_no}: "
                        f"check={manifest.get('check_ok')} risk={manifest.get('risk_level')}."
                    ),
                    source_type="patch_manifest",
                    source_path=self._research_source_path(artifacts.get("manifest") or {}),
                    metadata={**base_metadata, "manifest": manifest},
                )
            )
        semantic = iteration.get("semantic_review") or {}
        if semantic:
            records.append(
                self.research_store.add_evidence(
                    project_id,
                    summary=(
                        f"Semantic Gate {semantic.get('verdict') or 'NO_VERDICT'} for {loop_id} "
                        f"iteration {iteration_no}; apply_blocked={semantic.get('apply_blocked')}."
                    ),
                    source_type="semantic_review",
                    source_path=self._research_source_path(
                        semantic.get("evidence_files") or artifacts.get("semantic_review") or {}
                    ),
                    content=self._clip_text(str(semantic.get("reason") or "")),
                    metadata={**base_metadata, "semantic_review": semantic},
                )
            )
        verify_result = iteration.get("verify_result") or {}
        if verify_result:
            records.append(
                self.research_store.add_evidence(
                    project_id,
                    summary=(
                        f"Verification {'passed' if verify_result.get('ok') else 'failed'} for {loop_id} "
                        f"iteration {iteration_no}."
                    ),
                    source_type="verification_result",
                    source_path=self._research_source_path(artifacts.get("pipeline") or {}),
                    content=self._clip_text(json.dumps(verify_result, ensure_ascii=False, indent=2), 5000),
                    metadata={
                        **base_metadata,
                        "verify_ok": bool(verify_result.get("ok")),
                        "command": verify_result.get("command"),
                    },
                )
            )
        eval_regression = iteration.get("eval_regression") or {}
        if eval_regression:
            records.append(
                self.research_store.add_evidence(
                    project_id,
                    summary=(
                        f"Research Memory eval regression for {loop_id} iteration {iteration_no}: "
                        f"{eval_regression.get('passed', 0)} passed, {eval_regression.get('failed', 0)} failed, "
                        f"{eval_regression.get('inconclusive', 0)} inconclusive."
                    ),
                    source_type="eval_regression",
                    content=self._clip_text(json.dumps(eval_regression, ensure_ascii=False, indent=2), 5000),
                    metadata={**base_metadata, "eval_regression": eval_regression},
                )
            )
        if artifacts.get("verification_failure"):
            records.append(
                self.research_store.add_evidence(
                    project_id,
                    summary=f"Verification failure sample for {loop_id} iteration {iteration_no}.",
                    source_type="verification_failure_sample",
                    source_path=self._research_source_path(artifacts.get("verification_failure") or {}),
                    metadata=base_metadata,
                )
            )
        repair = iteration.get("repair") or {}
        if artifacts.get("repair_work_order"):
            records.append(
                self.research_store.add_evidence(
                    project_id,
                    summary=(
                        f"Repair Work Order for {loop_id} iteration {iteration_no}: "
                        f"will_retry={repair.get('will_retry')}."
                    ),
                    source_type="repair_work_order",
                    source_path=self._research_source_path(artifacts.get("repair_work_order") or {}),
                    metadata={**base_metadata, "repair": repair},
                )
            )
        return records

    def _record_patch_loop_failure(
        self,
        project_id: str,
        result: dict[str, Any],
        iteration: dict[str, Any],
        linked_evidence: list[str],
    ) -> dict[str, Any]:
        verify_result = iteration.get("verify_result") or {}
        output = (
            str(verify_result.get("stderr") or "").strip()
            or str(verify_result.get("stdout") or "").strip()
            or json.dumps(verify_result, ensure_ascii=False, indent=2)
        )
        semantic = iteration.get("semantic_review") or {}
        model_aliases = semantic.get("models") or (iteration.get("model_generation") or {}).get("models") or []
        task = (
            f"Patch loop {result.get('loop_id')} iteration {iteration.get('iteration')} "
            f"for Work Order {iteration.get('work_order_id')}."
        )
        return self.research_store.add_failure(
            project_id,
            task=task,
            output=self._clip_text(output, 5000),
            expected="Verification passes after applying the patch-loop diff.",
            reason=(
                f"Verification command failed: {verify_result.get('command') or '(default command)'}. "
                f"Linked evidence: {', '.join(linked_evidence[-6:]) or '(none)'}."
            ),
            model=", ".join(str(item) for item in model_aliases),
        )

    def _patch_loop_research_hypothesis(self, result: dict[str, Any]) -> str:
        status = str(result.get("status") or "")
        loop_id = str(result.get("loop_id") or "")
        if status == "verified" and int(result.get("repair_attempts_used") or 0) > 0:
            return f"Bounded repair attempts can recover patch-loop verification failures for {loop_id} without widening scope."
        if status == "verified":
            return f"The current Patch Work Order path can reach verified status through the controlled patch loop for {loop_id}."
        if status == "semantic_review_blocked":
            return f"Semantic Gate blockers are useful failure signals before apply for {loop_id}."
        if status in {"blocked", "repair_needed", "repair_retry_pending"}:
            return f"Verification and repair evidence should guide a smaller follow-up diff for {loop_id}."
        if status == "waiting_for_approval":
            return f"Human approval remains the correct boundary before applying patch-loop diffs for {loop_id}."
        return f"Patch-loop evidence for {loop_id} should be retained as reusable research memory."

    def _patch_loop_research_confidence(self, result: dict[str, Any]) -> str:
        status = str(result.get("status") or "")
        if status == "verified":
            return "high"
        if status in {"blocked", "semantic_review_blocked", "repair_needed"}:
            return "medium"
        return "low"

    def _patch_loop_research_decision(self, result: dict[str, Any]) -> str:
        status = str(result.get("status") or "")
        loop_id = str(result.get("loop_id") or "")
        if status == "verified":
            return f"Accept Patch Loop {loop_id} as verified evidence for the current Work Order."
        if status == "semantic_review_blocked":
            return f"Block apply for Patch Loop {loop_id} until the Semantic Gate concern is resolved."
        if status == "waiting_for_approval":
            return f"Pause Patch Loop {loop_id} before apply until explicit approval is granted."
        if status in {"blocked", "repair_needed"}:
            return f"Keep Patch Loop {loop_id} blocked and use the repair Work Order or recorded failure evidence next."
        return f"Preserve Patch Loop {loop_id} evidence before continuing."

    def _patch_loop_research_rationale(self, result: dict[str, Any]) -> str:
        lines = [
            f"Status: {result.get('status')}",
            f"Next action: {result.get('next_action')}",
            f"Iterations: {len(result.get('iterations') or [])}/{result.get('max_iterations')}",
            f"Repair attempts: {result.get('repair_attempts_used')}/{result.get('max_repair_attempts')}",
        ]
        blockers = result.get("blockers") or []
        if blockers:
            lines.append("Blockers: " + "; ".join(str(item) for item in blockers))
        return "\n".join(lines)

    def _research_source_path(self, paths: dict[str, Any]) -> str:
        if not isinstance(paths, dict):
            return ""
        for key in (
            "summary_path",
            "failure_path",
            "review_path",
            "manifest_path",
            "pipeline_path",
            "json_path",
            "latest_summary_path",
            "latest_json_path",
        ):
            value = str(paths.get(key) or "").strip()
            if value:
                return value
        return ""

    def _clip_text(self, value: str, limit: int = 3000) -> str:
        text = str(value or "")
        if len(text) <= limit:
            return text
        return text[:limit].rstrip() + "\n...[truncated]"

    def format_patch_loop_result(self, result: dict[str, Any]) -> str:
        lines = [
            "# Phoenix Autopilot Patch Loop",
            "",
            f"Status: {result.get('status')}",
            f"Loop: {result.get('loop_id')}",
            f"Target: {result.get('target_version')}",
            f"Stage: {result.get('active_stage')}",
            f"Iterations: {len(result.get('iterations') or [])}/{result.get('max_iterations')}",
            f"Apply allowed: {result.get('allow_apply')}",
            f"Require approval: {result.get('require_approval')}",
            f"Auto repair: {result.get('auto_repair')} ({result.get('repair_attempts_used')}/{result.get('max_repair_attempts')})",
            f"Semantic review required: {result.get('semantic_review_required')}",
            "",
            "Next action:",
            str(result.get("next_action") or ""),
            "",
            "Records:",
        ]
        records = result.get("records") or {}
        lines.extend(f"- {key}: {value}" for key, value in records.items())
        if not records:
            lines.append("- (none)")
        research_memory = result.get("research_memory") or {}
        if research_memory:
            research_records = research_memory.get("records") or []
            lines.extend(
                [
                    "",
                    "Research Memory:",
                    f"- Enabled: {research_memory.get('enabled')}",
                    f"- Project: {research_memory.get('project_id') or '(none)'}",
                    f"- Records: {len(research_records)}",
                ]
            )
            for item in research_records[:8]:
                lines.append(
                    f"  - {item.get('kind')}: {item.get('id') or '(no id)'}"
                    f"{(' - ' + str(item.get('summary'))) if item.get('summary') else ''}"
                )
            if len(research_records) > 8:
                lines.append(f"  - ... {len(research_records) - 8} more")
            for error in research_memory.get("errors") or []:
                lines.append(f"  error: {error}")
        blockers = result.get("blockers") or []
        if blockers:
            lines.extend(["", "Blockers:"])
            lines.extend(f"- {item}" for item in blockers)
        lines.extend(["", "Iterations:"])
        for item in result.get("iterations") or []:
            lines.append(
                f"- #{item.get('iteration')} {item.get('status')} "
                f"type={item.get('attempt_type', 'initial')} repair_attempt={item.get('repair_attempt', 0)} "
                f"work_order={item.get('work_order_id')} session={item.get('session_id')}"
            )
            manifest = item.get("manifest") or {}
            if manifest:
                lines.append(
                    f"  manifest: check={manifest.get('check_ok')} risk={manifest.get('risk_level')} "
                    f"touched={len(manifest.get('touched_files') or [])}"
                )
            memory_context = item.get("memory_context") or {}
            if memory_context:
                summary = self._patch_loop_memory_context_summary(memory_context)
                lines.append(
                    "  memory: "
                    f"project={summary.get('project_id') or 'none'} "
                    f"hits={summary.get('hit_count')} "
                    f"by_kind={summary.get('hits')}"
                )
                for error in summary.get("errors") or []:
                    lines.append(f"  memory error: {error}")
            semantic = item.get("semantic_review") or {}
            if semantic:
                lines.append(
                    f"  semantic review: ok={semantic.get('ok')} verdict={semantic.get('verdict')} "
                    f"apply_blocked={semantic.get('apply_blocked')} "
                    f"models={', '.join(semantic.get('models') or []) or 'none'}"
                )
                reason = str(semantic.get("reason") or "").strip()
                if reason:
                    lines.append(f"  semantic reason: {reason[:500]}")
                evidence = semantic.get("evidence_files") or (item.get("artifacts") or {}).get("semantic_review") or {}
                if evidence:
                    lines.append("  semantic evidence:")
                    if isinstance(evidence, dict):
                        lines.extend(f"    - {key}: {value}" for key, value in evidence.items())
                    else:
                        lines.append(f"    - {evidence}")
            eval_regression = item.get("eval_regression") or {}
            if eval_regression:
                lines.append(
                    "  eval regression: "
                    f"ok={eval_regression.get('ok')} "
                    f"passed={eval_regression.get('passed', 0)} "
                    f"failed={eval_regression.get('failed', 0)} "
                    f"inconclusive={eval_regression.get('inconclusive', 0)}"
                )
                summary = str(eval_regression.get("summary") or "").strip()
                if summary:
                    lines.append(f"  eval summary: {summary[:500]}")
            repair = item.get("repair") or {}
            if repair:
                lines.append(
                    "  repair: "
                    f"auto={repair.get('auto_repair_enabled')} "
                    f"will_retry={repair.get('will_retry')} "
                    f"attempts={repair.get('repair_attempts_used')}/{repair.get('max_repair_attempts')} "
                    f"next_iteration={repair.get('next_iteration') or 'none'}"
                )
                if repair.get("limit_reason"):
                    lines.append(f"  repair limit: {repair.get('limit_reason')}")
            for blocker in item.get("blockers") or []:
                lines.append(f"  blocker: {blocker}")
        return "\n".join(lines).rstrip()

    def _patch_loop_max_iterations(self) -> int:
        try:
            value = int(self.autopilot_config.get("patch_loop_max_iterations") or 1)
        except (TypeError, ValueError):
            value = 1
        return min(max(value, 1), 5)

    def _patch_loop_max_repair_attempts(self, max_iterations: int | None = None) -> int:
        if max_iterations is None:
            max_iterations = self._patch_loop_max_iterations()
        try:
            value = int(self.autopilot_config.get("patch_loop_max_repair_attempts", 1))
        except (TypeError, ValueError):
            value = 1
        return min(max(value, 0), max(max_iterations - 1, 0), 4)

    def _patch_loop_models(self) -> list[str]:
        configured = self.autopilot_config.get("patch_loop_models") or []
        if isinstance(configured, str):
            candidates = [
                item.strip() for item in configured.replace(";", "\n").replace(",", "\n").splitlines() if item.strip()
            ]
        else:
            candidates = [str(item).strip() for item in configured if str(item).strip()]
        if not candidates:
            candidates = self._selected_models()
        models = self.committee_config.get("models", {})
        return [alias for alias in candidates if alias in models]

    def _patch_loop_semantic_review_models(self) -> list[str]:
        configured = self.autopilot_config.get("patch_loop_semantic_review_models") or []
        if isinstance(configured, str):
            candidates = [
                item.strip() for item in configured.replace(";", "\n").replace(",", "\n").splitlines() if item.strip()
            ]
        else:
            candidates = [str(item).strip() for item in configured if str(item).strip()]
        if not candidates:
            candidates = self._selected_models()
            generator_models = self._patch_loop_models()
            if len(candidates) > 1 and generator_models:
                primary = generator_models[0]
                filtered = [alias for alias in candidates if alias != primary]
                candidates = filtered or candidates
        models = self.committee_config.get("models", {})
        return [alias for alias in candidates if alias in models]

    def _generate_patch_loop_diff(
        self,
        *,
        loop_id: str,
        iteration: int,
        work_order: dict[str, Any],
        inputs: dict[str, Any],
        memory_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        models = self._patch_loop_models()
        allow_remote = bool(self.autopilot_config.get("allow_remote_calls", True))
        if not models:
            return {"ok": False, "diff": "", "error": "No patch-loop models are configured."}
        task = self._patch_loop_task(work_order, inputs, iteration, memory_context=memory_context)
        try:
            runner = CommitteeRunner(self._committee_config_for_models(models), self.committee_config_path)
            payload = runner.run(
                task=task,
                mode="debug",
                model_aliases=models,
                files=inputs.get("target_files") or [],
                out_dir=self.root / "runs" / loop_id / f"iteration_{iteration}",
                dry_run=not allow_remote,
                max_workers=1,
            )
            report_path = Path(str(payload.get("report_path") or ""))
            report = report_path.read_text(encoding="utf-8", errors="replace") if report_path.exists() else ""
            diff_text = self._extract_patch_diff(report)
            return {
                "ok": bool(diff_text),
                "diff": diff_text,
                "dry_run": not allow_remote,
                "models": models,
                "report_path": str(report_path) if report_path else "",
                "error": "" if diff_text else "No fenced unified diff was found in the model report.",
            }
        except Exception as exc:
            return {
                "ok": False,
                "diff": "",
                "dry_run": not allow_remote,
                "models": models,
                "report_path": "",
                "error": str(exc),
                "diagnosis": explain_provider_error(str(exc)),
            }

    def _patch_loop_task(
        self,
        work_order: dict[str, Any],
        inputs: dict[str, Any],
        iteration: int,
        memory_context: dict[str, Any] | None = None,
    ) -> str:
        editable = list(inputs.get("editable_paths") or [])
        requirement = str(inputs.get("requirement") or "").strip()
        memory_section = self._format_patch_loop_memory_prompt(memory_context)
        return (
            "You are Phoenix Autopilot running a controlled local code rewrite loop.\n"
            "Generate exactly one unified diff in a fenced ```diff block. Do not apply changes.\n"
            "The diff must be compatible with `git apply`, use paths relative to the allowed root, "
            "and only touch the editable files listed below.\n\n"
            f"Iteration: {iteration}\n"
            f"Work order: {work_order.get('work_order_id')}\n"
            f"Allowed root: {inputs.get('allowed_root')}\n"
            "Editable files:\n"
            + "".join(f"- {path}\n" for path in editable)
            + "\nRequirement and context:\n"
            + requirement
            + memory_section
            + "\n\nReturn sections: findings, repair plan, ```diff patch proposal```, risks, verification command."
        )

    def _patch_review_materials(
        self,
        work_order: dict[str, Any],
        inputs: dict[str, Any],
        diff_text: str,
        manifest: dict[str, Any],
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        snapshot = self._review_code_snapshot(list(inputs.get("target_files") or []))
        scope = {
            "work_order_id": work_order.get("work_order_id"),
            "requirement": inputs.get("requirement"),
            "editable_paths": inputs.get("editable_paths") or [],
            "touched_files": manifest.get("touched_files") or [],
        }
        subject_hash = review_subject_hash(
            {"kind": "patch_semantic", "diff": diff_text, "scope": scope, "code": snapshot}
        )
        evidence = {
            f"diff:{review_subject_hash(diff_text)}": "Exact proposed diff supplied below; tests have not run yet.",
            f"scope:{review_subject_hash(scope)}": json.dumps(scope, ensure_ascii=False, sort_keys=True),
        }
        return subject_hash, evidence, snapshot

    def _run_patch_semantic_review(
        self,
        *,
        loop_id: str,
        iteration: int,
        work_order: dict[str, Any],
        inputs: dict[str, Any],
        diff_text: str,
        manifest: dict[str, Any],
        memory_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        models = self._patch_loop_semantic_review_models()
        allow_remote = bool(self.autopilot_config.get("allow_remote_calls", True))
        if not models:
            return (
                self._normalize_patch_semantic_review(
                    {
                        "ok": False,
                        "verdict": "BLOCK",
                        "reason": "No semantic review models are configured.",
                        "models": [],
                        "dry_run": not allow_remote,
                    }
                )
                or {}
            )
        subject_hash, evidence, snapshot = self._patch_review_materials(work_order, inputs, diff_text, manifest)
        task = self._patch_semantic_review_task(work_order, inputs, diff_text, manifest, memory_context=memory_context)
        try:
            runner = CommitteeRunner(self._committee_config_for_models(models), self.committee_config_path)
            expected_participants = runner.expected_review_participants(models)
            payload = runner.run(
                task=task,
                mode="review",
                model_aliases=models,
                files=inputs.get("target_files") or [],
                out_dir=self.root / "runs" / loop_id / f"iteration_{iteration}_semantic_review",
                dry_run=not allow_remote,
                max_workers=1,
            )
            review = self._semantic_review_from_payload(
                payload,
                "",
                dry_run=not allow_remote or payload.get("dry_run") is not False,
                subject_hash=subject_hash,
                evidence_refs=tuple(evidence),
                required_aliases=models,
                required_participants=expected_participants,
                subject_current=self._review_material_available(snapshot)
                and snapshot == self._review_code_snapshot(list(inputs.get("target_files") or [])),
            )
            review["report_path"] = str(payload.get("report_path") or "")
            review["models"] = models
            return review
        except Exception as exc:
            return (
                self._normalize_patch_semantic_review(
                    {
                        "ok": False,
                        "verdict": "BLOCK",
                        "reason": str(exc),
                        "error": str(exc),
                        "diagnosis": explain_provider_error(str(exc)),
                        "models": models,
                        "dry_run": not allow_remote,
                    }
                )
                or {}
            )

    def _patch_semantic_review_task(
        self,
        work_order: dict[str, Any],
        inputs: dict[str, Any],
        diff_text: str,
        manifest: dict[str, Any],
        memory_context: dict[str, Any] | None = None,
    ) -> str:
        manifest_summary = {
            "risk_level": manifest.get("risk_level"),
            "risk_reasons": manifest.get("risk_reasons") or [],
            "touched_files": manifest.get("touched_files") or [],
            "check_ok": bool((manifest.get("check") or {}).get("ok")),
            "approval_state": manifest.get("approval_state"),
        }
        subject_hash, evidence, _snapshot = self._patch_review_materials(work_order, inputs, diff_text, manifest)
        return (
            "You are the second-model semantic review gate for Phoenix Autopilot.\n"
            "Your job is to decide whether this patch is safe to apply, not to generate a new patch.\n\n"
            "Approve only if the diff is semantically aligned with the Work Order, stays inside the editable scope, "
            "does not broaden behavior unexpectedly, and the verification plan is adequate. Block if there is any "
            "scope, safety, data-loss, secret, runtime, or unclear behavior risk.\n\n"
            f"Work order: {work_order.get('work_order_id')}\n"
            f"Allowed root: {inputs.get('allowed_root')}\n"
            "Editable files:\n"
            + "".join(f"- {path}\n" for path in inputs.get("editable_paths") or [])
            + "\nManifest summary:\n"
            + json.dumps(manifest_summary, ensure_ascii=False, indent=2)
            + "\n\nRequirement:\n"
            + str(inputs.get("requirement") or "")
            + self._format_patch_loop_memory_prompt(memory_context)
            + "\n\nPatch proposal:\n```diff\n"
            + diff_text.strip()
            + "\n```\n\n"
            + review_report_instructions(subject_hash, evidence)
        )

    def _semantic_review_from_payload(
        self,
        payload: dict[str, Any],
        report: str,
        *,
        dry_run: bool,
        subject_hash: str = "",
        evidence_refs: tuple[str, ...] = (),
        required_aliases: list[str] | None = None,
        required_participants: list[tuple[str, str]] | None = None,
        subject_current: bool = False,
    ) -> dict[str, Any]:
        # The synthesized report is not an independent reviewer and cannot
        # override missing, failed, or conflicting participant results.
        summary = aggregate_review_results(
            payload.get("results"),
            expected_subject_hash=subject_hash,
            evidence_refs=evidence_refs,
            required_evidence_refs=evidence_refs,
            required_aliases=required_aliases or (),
            required_participants=required_participants or (),
            dry_run=dry_run,
            subject_current=subject_current,
        )
        return {**summary, "schema": "phoenix_patch_semantic_review_v1", "ok": review_gate_passed(summary)}

    def _parse_semantic_verdict(self, text: str) -> str:
        match = re.search(r"(?im)^\s*VERDICT\s*:\s*(APPROVE|BLOCK|NEEDS_CHANGES)\b", text)
        if match:
            return match.group(1).upper()
        return "BLOCK"

    def _semantic_review_reason(self, outputs: list[str]) -> str:
        for output in outputs:
            for line in str(output or "").splitlines():
                clean = line.strip()
                if clean and not clean.upper().startswith("VERDICT:"):
                    return clean[:500]
        return "No semantic review rationale was provided."

    def _normalize_patch_semantic_review(self, review: dict[str, Any] | None) -> dict[str, Any] | None:
        if review is None:
            return None
        verdict = str(review.get("verdict") or "UNVERIFIED").strip().upper()
        if verdict not in {"APPROVE", "BLOCK", "NEEDS_CHANGES", "ISSUES", "NEEDS_DECISION", "UNVERIFIED"}:
            verdict = "UNVERIFIED"
        normalized = dict(review)
        normalized.setdefault("schema", "phoenix_patch_semantic_review_v1")
        normalized.setdefault("created_at", _utc_now())
        normalized["verdict"] = verdict
        if isinstance(normalized.get("reviews"), list):
            reparsed = aggregate_review_results(
                normalized["reviews"],
                expected_subject_hash=str(normalized.get("subject_hash") or ""),
                evidence_refs=normalized.get("evidence_refs") or (),
                required_evidence_refs=normalized.get("evidence_refs") or (),
                required_participants=[tuple(item) for item in normalized.get("expected_participants") or ()],
                dry_run=bool(normalized.get("dry_run")),
                subject_current=normalized.get("subject_match") is True,
            )
            normalized.update(reparsed)
        normalized["ok"] = bool(normalized.get("reviews")) and review_gate_passed(normalized)
        if verdict == "APPROVE" and not normalized["ok"]:
            normalized["verdict"] = "UNVERIFIED"
            normalized["reason"] = "Legacy or incomplete semantic approval is not bound to review material."
        normalized.setdefault("reason", "")
        normalized.setdefault("models", [])
        normalized.setdefault("dry_run", False)
        return normalized

    def _extract_patch_diff(self, text: str) -> str:
        for pattern in (
            r"```(?:diff|patch)\s*\n(.*?)```",
            r"```(?:udiff|unified diff)\s*\n(.*?)```",
        ):
            match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
            if match:
                return match.group(1).strip()
        raw_match = re.search(r"(?ms)^(diff --git .+)$", text)
        if raw_match:
            return raw_match.group(1).strip()
        return ""

    def _write_patch_loop_diff(self, session_id: str, diff_text: str) -> str:
        session_dir = (self.root / "patch_sessions" / session_id).resolve()
        try:
            session_dir.relative_to((self.root / "patch_sessions").resolve())
        except ValueError as exc:
            raise ValueError("Patch loop session path escapes managed patch_sessions.") from exc
        session_dir.mkdir(parents=True, exist_ok=True)
        path = session_dir / "proposal.diff"
        path.write_text(diff_text.rstrip() + "\n", encoding="utf-8")
        return str(path)

    def _write_patch_semantic_review(self, session_id: str, review: dict[str, Any]) -> dict[str, str]:
        session_dir = (self.root / "patch_sessions" / session_id).resolve()
        try:
            session_dir.relative_to((self.root / "patch_sessions").resolve())
        except ValueError as exc:
            raise ValueError("Semantic review path escapes managed patch_sessions.") from exc
        session_dir.mkdir(parents=True, exist_ok=True)
        json_path = session_dir / "semantic_review.json"
        md_path = session_dir / "semantic_review.md"
        json_path.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self._format_patch_semantic_review_markdown(review), encoding="utf-8")
        return {"review_path": str(json_path), "summary_path": str(md_path)}

    def _format_patch_semantic_review_markdown(self, review: dict[str, Any]) -> str:
        lines = [
            "# Phoenix Patch Semantic Review Gate",
            "",
            f"- Schema: `{review.get('schema')}`",
            f"- Created: `{review.get('created_at')}`",
            f"- Verdict: `{review.get('verdict')}`",
            f"- OK: `{review.get('ok')}`",
            f"- Dry run: `{review.get('dry_run')}`",
            f"- Apply blocked by gate: `{review.get('apply_blocked', False)}`",
            f"- Models: `{', '.join(review.get('models') or [])}`",
            f"- Report: `{review.get('report_path', '')}`",
            "",
            "## Reason",
            "",
            str(review.get("reason") or review.get("error") or "(none)"),
        ]
        if review.get("diagnosis"):
            lines.extend(["", "## Diagnosis", "", str(review.get("diagnosis"))])
        return "\n".join(lines).rstrip() + "\n"

    def _write_patch_loop_record(self, result: dict[str, Any]) -> dict[str, str]:
        root = self.root / "patch_sessions" / "autopilot_loops"
        root.mkdir(parents=True, exist_ok=True)
        loop_id = str(result.get("loop_id") or _dt.datetime.now().strftime("patch_loop_%Y%m%d_%H%M%S"))
        json_path = root / f"{loop_id}.json"
        md_path = root / f"{loop_id}.md"
        json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_patch_loop_result(result), encoding="utf-8")
        latest_json = root / "latest.json"
        latest_md = root / "latest.md"
        latest_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        latest_md.write_text(self.format_patch_loop_result(result), encoding="utf-8")
        return {
            "json_path": str(json_path),
            "summary_path": str(md_path),
            "latest_json_path": str(latest_json),
            "latest_summary_path": str(latest_md),
        }

    def _record_patch_loop_stage_progress(self, result: dict[str, Any]) -> None:
        if not bool(self.autopilot_config.get("auto_stage_plan", True)):
            return
        stage = str(result.get("active_stage") or self.autopilot_config.get("active_stage") or "v0.4")
        target = str(result.get("target_version") or self.autopilot_config.get("target_version") or "v1.0")
        try:
            plan = self._ensure_stage_plan(stage, target)
            plan_id = str(plan.get("plan_id") or "")
            if not plan_id:
                return
            self.stage_plan_store.record_progress(
                plan_id=plan_id,
                stage_id=stage,
                event_type="autopilot_patch_loop",
                summary=f"{result.get('loop_id')}: {result.get('status')} - {result.get('next_action')}",
                details={
                    "loop_id": result.get("loop_id"),
                    "status": result.get("status"),
                    "iterations": len(result.get("iterations") or []),
                    "max_iterations": result.get("max_iterations"),
                    "allow_apply": result.get("allow_apply"),
                    "require_approval": result.get("require_approval"),
                    "auto_repair": result.get("auto_repair"),
                    "max_repair_attempts": result.get("max_repair_attempts"),
                    "repair_attempts_used": result.get("repair_attempts_used"),
                    "semantic_review_required": result.get("semantic_review_required"),
                    "research_memory": result.get("research_memory") or {},
                    "memory_lookup": [
                        self._patch_loop_memory_context_summary(item.get("memory_context") or {})
                        for item in result.get("iterations") or []
                        if item.get("memory_context")
                    ],
                    "eval_regression": [
                        item.get("eval_regression")
                        for item in result.get("iterations") or []
                        if item.get("eval_regression")
                    ],
                },
                blockers=result.get("blockers") or [],
                completed_work=[
                    "Autopilot connected Patch Work Order, semantic review gate, manifest, pipeline, apply/verify, repair-loop evidence, and Research Memory.",
                    f"Patch loop status: {result.get('status')}.",
                ],
                artifacts=list((result.get("records") or {}).values()),
            )
        except Exception:
            return

    def _git_commit_checkpoint(self, result: dict[str, Any]) -> bool:
        paths = self._git_checkpoint_paths()
        if not paths:
            result["details"].append("Commit skipped: no explicit git_checkpoint_paths configured.")
            return False
        add_result = self._run_git(["add", "--", *paths])
        if add_result["returncode"] != 0:
            result["error"] = add_result["stderr"] or add_result["stdout"] or "git add failed."
            return False
        diff_result = self._run_git(["diff", "--cached", "--quiet"])
        if diff_result["returncode"] == 0:
            result["details"].append("Commit skipped: selected checkpoint paths had no staged changes.")
            return False
        if diff_result["returncode"] not in {0, 1}:
            result["error"] = diff_result["stderr"] or "git diff --cached failed."
            return False
        message = str(self.autopilot_config.get("git_commit_message") or "").strip()
        if not message:
            message = f"chore: phoenix autopilot checkpoint {result.get('cycle_id')}"
        commit_result = self._run_git(["commit", "-m", message])
        if commit_result["returncode"] != 0:
            result["error"] = commit_result["stderr"] or commit_result["stdout"] or "git commit failed."
            return False
        head = self._run_git(["rev-parse", "--short", "HEAD"])
        result["commit"] = (head["stdout"] or "").strip()
        result["details"].append(f"Committed explicit checkpoint paths: {', '.join(paths)}")
        return True

    def _git_tag_checkpoint(self, result: dict[str, Any]) -> None:
        tag_name = str(self.autopilot_config.get("git_tag_name") or "").strip()
        if not tag_name:
            result["details"].append("Tag skipped: no git_tag_name configured.")
            return
        if not self._valid_tag_name(tag_name):
            result["error"] = f"Invalid git tag name: {tag_name}"
            return
        existing = self._run_git(["tag", "--list", tag_name])
        if existing["returncode"] != 0:
            result["error"] = existing["stderr"] or "git tag --list failed."
            return
        if (existing["stdout"] or "").strip():
            result["error"] = f"Git tag already exists: {tag_name}"
            return
        message = str(self.autopilot_config.get("git_tag_message") or "").strip() or f"Phoenix checkpoint {tag_name}"
        tag_result = self._run_git(["tag", "-a", tag_name, "-m", message])
        if tag_result["returncode"] != 0:
            result["error"] = tag_result["stderr"] or tag_result["stdout"] or "git tag failed."
            return
        result["tag"] = tag_name
        result["details"].append(f"Created tag: {tag_name}")

    def _git_checkpoint_paths(self) -> list[str]:
        paths: list[str] = []
        for item in self._raw_git_checkpoint_path_items():
            if not item:
                continue
            safe = self._safe_git_checkpoint_path(item)
            if safe not in paths:
                paths.append(safe)
        return paths

    def _raw_git_checkpoint_path_items(self) -> list[str]:
        raw = self.autopilot_config.get("git_checkpoint_paths") or []
        if isinstance(raw, str):
            return [part.strip() for part in raw.replace(";", "\n").replace(",", "\n").splitlines() if part.strip()]
        return [str(part).strip() for part in raw if str(part).strip()]

    def _safe_git_checkpoint_path(self, raw: str) -> str:
        path = self._safe_root_path(raw)
        rel = path.relative_to(self.root)
        rel_parts = {part.lower() for part in rel.parts}
        denied_dirs = {
            ".git",
            ".secrets",
            "runs",
            "captures",
            "chat_sessions",
            "patch_sessions",
            "research_projects",
            "stage_plans",
            "provider_health",
            ".model_committee_backups",
        }
        denied_files = {
            ".env",
            "committee_config.json",
            "committee_config.local.json",
            "autopilot_config.json",
            "deepseek_api_key.txt",
        }
        if rel_parts & denied_dirs:
            raise ValueError(f"Git checkpoint path is runtime/private data: {raw}")
        if rel.name.lower() in denied_files:
            raise ValueError(f"Git checkpoint path is configuration or secret-bearing data: {raw}")
        if len(rel.parts) >= 2 and rel.parts[0].lower() == "docs":
            if rel.parts[1].lower() == "autopilot":
                raise ValueError(f"Git checkpoint path is runtime Autopilot data: {raw}")
            if rel.parts[1].lower() in {"verification", "committee_reviews"} and "-autopilot_" in rel.name:
                raise ValueError(f"Git checkpoint path is runtime gate evidence: {raw}")
        return rel.as_posix()

    def _safe_root_path(self, raw: str) -> Path:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.root / path
        resolved = path.resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path escapes Phoenix root: {raw}") from exc
        return resolved

    def _run_git(self, args: list[str]) -> dict[str, Any]:
        completed = subprocess.run(
            ["git", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        return {
            "args": ["git", *args],
            "returncode": completed.returncode,
            "stdout": completed.stdout[-4000:],
            "stderr": completed.stderr[-4000:],
        }

    def _valid_tag_name(self, value: str) -> bool:
        if not value or value.startswith("-") or ".." in value:
            return False
        forbidden = set(" ~^:?*[\\")
        return not any(char in forbidden for char in value)

    def _config_with_deepseek_key_file(self) -> dict[str, Any]:
        config = json.loads(json.dumps(self.committee_config))
        raw_key_file = str(self.autopilot_config.get("deepseek_key_file") or "").strip()
        if not raw_key_file:
            return config
        key_path = Path(raw_key_file).expanduser()
        if not key_path.is_absolute():
            key_path = self.root / key_path
        if not key_path.exists():
            return config
        target_provider_ids = self._deepseek_provider_ids(config)
        for provider_name, provider in config.get("providers", {}).items():
            if provider_name in target_provider_ids:
                provider["api_key_file"] = str(key_path)
        return config

    def _deepseek_provider_ids(self, config: dict[str, Any] | None = None) -> set:
        source = config or self.committee_config
        explicit = {
            str(item).strip() for item in self.autopilot_config.get("deepseek_provider_ids", []) if str(item).strip()
        }
        if explicit:
            return explicit
        providers = source.get("providers", {})
        return {
            provider_name
            for provider_name, provider in providers.items()
            if "deepseek" in f"{provider_name} {provider.get('base_url', '')}".lower()
        }

    def _selected_models(self) -> list[str]:
        configured = [str(item).strip() for item in self.autopilot_config.get("models", []) if str(item).strip()]
        models = self.committee_config.get("models", {})
        if configured:
            return [alias for alias in configured if alias in models]

        deepseek = []
        local = []
        providers = self.committee_config.get("providers", {})
        deepseek_provider_ids = self._deepseek_provider_ids()
        for alias, model_cfg in sorted(models.items()):
            provider_id = str(model_cfg.get("provider") or "")
            provider = providers.get(provider_id, {})
            if provider_id in deepseek_provider_ids:
                deepseek.append(alias)
            elif provider.get("local"):
                local.append(alias)
        return (deepseek[:4] + local[:2]) or sorted(models)[:4]

    def _provider_health(self, selected_models: list[str]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        effective_config = self._config_with_deepseek_key_file()
        runner = CommitteeRunner(effective_config, self.committee_config_path)
        allow_remote = bool(self.autopilot_config.get("allow_remote_calls", True))
        selected_provider_ids = {
            str(effective_config.get("models", {}).get(alias, {}).get("provider") or "") for alias in selected_models
        }
        for name, provider in sorted(effective_config.get("providers", {}).items()):
            base_url = str(provider.get("base_url") or "").strip()
            local = bool(provider.get("local"))
            key_source = self._key_source(provider)
            entry: dict[str, Any] = {
                "provider": name,
                "base_url": base_url,
                "local": local,
                "key_source": key_source,
                "selected": name in selected_provider_ids,
                "ok": False,
                "error": "",
                "diagnosis": "",
                "model_count": 0,
            }
            if not base_url:
                entry["error"] = "Provider has no base_url."
                entry["diagnosis"] = explain_provider_error(entry["error"])
                results.append(entry)
                continue
            if not local and not allow_remote:
                entry["error"] = "Remote calls disabled by autopilot_config."
                entry["diagnosis"] = "Enable allow_remote_calls before requiring remote provider acceptance."
                results.append(entry)
                continue
            try:
                models = runner.list_provider_models(name)
                entry["ok"] = True
                entry["model_count"] = len(models)
                entry["sample_models"] = models[:6]
            except Exception as exc:
                entry["error"] = str(exc)
                entry["diagnosis"] = explain_provider_error(str(exc))
            results.append(entry)
        return results

    def _key_source(self, provider: dict[str, Any]) -> str:
        if provider.get("local"):
            return "not required"
        if str(provider.get("api_key") or "").strip():
            return "runtime/config key present"
        key_file = str(provider.get("api_key_file") or "").strip()
        if key_file and Path(key_file).expanduser().exists():
            return f"file:{key_file}"
        env_name = str(provider.get("api_key_env") or "").strip()
        if env_name and os.environ.get(env_name):
            return f"env:{env_name}"
        if env_name:
            return f"missing env:{env_name}"
        return "missing key"

    def _run_verification(self) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []
        for raw in self.autopilot_config.get("verification_commands", []):
            if isinstance(raw, list):
                args = [str(part) for part in raw if str(part).strip()]
            elif isinstance(raw, str):
                args = raw.split()
            else:
                checks.append(
                    {
                        "command": [],
                        "returncode": -1,
                        "ok": False,
                        "stdout": "",
                        "stderr": f"Invalid verification command type: {type(raw).__name__}. Expected list or string.",
                    }
                )
                continue
            if not args:
                continue
            try:
                completed = subprocess.run(
                    args,
                    cwd=self.root,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
                checks.append(
                    {
                        "command": args,
                        "returncode": completed.returncode,
                        "ok": completed.returncode == 0,
                        "stdout": completed.stdout[-4000:],
                        "stderr": completed.stderr[-4000:],
                    }
                )
            except Exception as exc:
                checks.append(
                    {
                        "command": args,
                        "returncode": -1,
                        "ok": False,
                        "stdout": "",
                        "stderr": str(exc),
                    }
                )
        return checks

    def _review_code_snapshot(self, files: list[str]) -> dict[str, Any]:
        """Fingerprint review inputs without storing source or credential values."""
        head = self._run_git(["rev-parse", "HEAD"])
        source_files: dict[str, Any] = {}
        for raw in files:
            path = Path(raw)
            if not path.is_absolute():
                path = self.root / path
            path = path.resolve()
            try:
                relative = path.relative_to(self.root.resolve()).as_posix()
            except ValueError:
                source_files[str(raw)] = {"unavailable": "outside_project_root"}
                continue
            if path.name.lower() in ControlledPatchWorkflow.blocked_file_names or ".git" in path.parts:
                source_files[relative] = {"unavailable": "private_or_managed_file"}
                continue
            try:
                source_files[relative] = (
                    {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                    if path.is_file()
                    else {"unavailable": "missing_file"}
                )
            except OSError:
                source_files[relative] = {"unavailable": "unreadable_file"}
        return {
            "head": str(head.get("stdout") or "").strip() if head.get("returncode") == 0 else None,
            "files": source_files,
        }

    @staticmethod
    def _review_material_available(snapshot: dict[str, Any]) -> bool:
        materials = snapshot.get("files") or {}
        return bool(materials) and all(
            isinstance(item, dict) and isinstance(item.get("sha256"), str) and len(item["sha256"]) == 64
            for item in materials.values()
        )

    def _run_committee_review(
        self,
        stage: str,
        target: str,
        cycle_id: str,
        models: list[str],
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
    ) -> dict[str, Any]:
        allow_remote = bool(self.autopilot_config.get("allow_remote_calls", True))
        files = self._review_files(stage)
        snapshot = self._review_code_snapshot(files)
        subject = {
            "kind": "autopilot_acceptance",
            "cycle_id": cycle_id,
            "stage": stage,
            "target": target,
            "goal": self.autopilot_config.get("self_iteration_goal")
            or DEFAULT_AUTOPILOT_CONFIG["self_iteration_goal"],
            "code": snapshot,
            "verification": verification,
        }
        subject_hash = review_subject_hash(subject)
        evidence = {
            f"verification:{index}:{review_subject_hash(item)}": json.dumps(item, ensure_ascii=False, sort_keys=True)
            for index, item in enumerate(verification, start=1)
        }
        required_refs = tuple(evidence)
        task = self._committee_task(stage, target, health, verification) + "\n\n" + review_report_instructions(
            subject_hash, evidence
        )
        try:
            runner = CommitteeRunner(self._committee_config_for_models(models), self.committee_config_path)
            expected_participants = runner.expected_review_participants(models or None)
            payload = runner.run(
                task=task,
                mode="review",
                model_aliases=models or None,
                files=files,
                out_dir=self.root / "runs" / cycle_id,
                dry_run=not allow_remote,
                max_workers=1,
            )
            report_path = str(payload.get("report_path") or "")
            summary = aggregate_review_results(
                payload.get("results"),
                expected_subject_hash=subject_hash,
                evidence_refs=evidence,
                required_evidence_refs=required_refs,
                required_aliases=models or payload.get("models") or (),
                required_participants=expected_participants,
                dry_run=not allow_remote or payload.get("dry_run") is not False,
                subject_current=bool(snapshot.get("head"))
                and self._review_material_available(snapshot)
                and snapshot == self._review_code_snapshot(files),
            )
            return {
                **summary,
                "deepseek_ok": self._deepseek_ok(summary),
                "report_path": report_path,
                "models": models,
                "source_snapshot": snapshot,
                "error": "",
            }
        except Exception as exc:
            return {
                "ok": False,
                "transport_ok": False,
                "report_valid": False,
                "subject_match": False,
                "evidence_valid": False,
                "verdict": "UNVERIFIED",
                "subject_hash": subject_hash,
                "reason": str(exc),
                "deepseek_ok": False,
                "dry_run": not allow_remote,
                "report_path": "",
                "models": models,
                "error": str(exc),
                "diagnosis": explain_provider_error(str(exc)),
            }

    def _committee_config_for_models(self, models: list[str]) -> dict[str, Any]:
        config = json.loads(json.dumps(self.reliability_store.enrich_config(self._config_with_deepseek_key_file())))
        settings = config.setdefault("settings", {})
        review_max_file_chars = int(self.autopilot_config.get("review_max_file_chars") or 12000)
        review_max_total_context_chars = int(self.autopilot_config.get("review_max_total_context_chars") or 45000)
        review_max_context_files = int(self.autopilot_config.get("review_max_context_files") or 14)
        settings["max_file_chars"] = max(1000, review_max_file_chars)
        settings["max_total_context_chars"] = max(4000, review_max_total_context_chars)
        settings["max_context_files"] = max(3, review_max_context_files)
        settings["max_workers"] = 1
        if not models:
            return config
        configured_models = config.get("models", {})
        planner_alias = ""
        for alias in models:
            if "planner" in (configured_models.get(alias, {}).get("roles") or []):
                planner_alias = alias
                break
        if not planner_alias:
            planner_alias = models[0]
        config.setdefault("settings", {})["orchestrator_model"] = planner_alias
        return config

    def _committee_task(
        self,
        stage: str,
        target: str,
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
    ) -> str:
        health_lines = []
        for item in health:
            status = "OK" if item.get("ok") else "ERROR"
            scope = "selected" if item.get("selected") else "optional"
            detail = item.get("diagnosis") or f"{item.get('model_count', 0)} model(s)"
            health_lines.append(
                f"- {item.get('provider')}: {status}; scope={scope}; key={item.get('key_source')}; {detail}"
            )
        verification_lines = []
        for item in verification:
            status = "PASS" if item.get("ok") else "FAIL"
            verification_lines.append(f"- {status}: {' '.join(item.get('command') or [])}")
        return (
            "You are the Phoenix release acceptance committee. Review the current Autopilot cycle evidence.\n"
            "Your response is the committee review for this cycle and will be written to docs/committee_reviews after you answer. "
            "Do not reject the cycle merely because the current-cycle review file does not exist yet.\n"
            f"Active stage: {stage}\n"
            f"Target version: {target}\n\n"
            "Phoenix self-iteration goal:\n"
            f"{self.autopilot_config.get('self_iteration_goal') or DEFAULT_AUTOPILOT_CONFIG['self_iteration_goal']}\n\n"
            "Current cycle provider health:\n" + "\n".join(health_lines) + "\n\n"
            "Current cycle local verification:\n" + "\n".join(verification_lines) + "\n\n"
            "Important: the current cycle evidence above is authoritative. Older draft notes may describe prior failed key attempts and must not override the current health results. Optional/non-selected provider failures are not blocking for this cycle unless the selected committee models depend on them.\n\n"
            "Judge whether this stage is moving safely toward the roadmap. Focus on:\n"
            "1. Whether the implementation matches AUTONOMOUS_PROTOCOL.md.\n"
            "2. Whether DeepSeek is truly participating when required.\n"
            "3. Whether local verification evidence is sufficient.\n"
            "4. Whether the system should proceed, pause, or require a fix.\n\n"
            "Return: Key judgment, evidence, risks, required fixes, and acceptance decision."
        )

    def _review_files(self, stage: str) -> list[str]:
        candidates = [
            "README.md",
            "ROADMAP.md",
            "AUTONOMOUS_PROTOCOL.md",
            "VERSION_LOG.md",
            f"docs/verification/{stage}-draft.md",
            f"docs/committee_reviews/{stage}-draft.md",
            f"docs/releases/{stage}-draft.md",
            f"docs/verification/{stage}.md",
            f"docs/committee_reviews/{stage}.md",
            f"docs/releases/{stage}.md",
            "phoenix_autopilot.py",
            "phoenix_reliability.py",
            "phoenix_research.py",
            "phoenix_routing.py",
            "phoenix_patch_plan.py",
            "phoenix_stage_plan.py",
            "model_committee_patch.py",
            "model_committee_gui.py",
            "tests/test_model_committee_patch.py",
            "tests/test_phoenix_autopilot.py",
            "tests/test_phoenix_patch_plan.py",
            "tests/test_phoenix_reliability.py",
            "tests/test_phoenix_research.py",
            "tests/test_phoenix_routing.py",
            "tests/test_phoenix_stage_plan.py",
            "docs/schemas/research_memory_v1.md",
            "docs/schemas/stage_plan_v1.md",
        ]
        configured = []
        for item in self.autopilot_config.get("self_iteration_files") or []:
            try:
                safe = self._safe_root_path(str(item))
            except Exception:
                continue
            if safe.is_file():
                configured.append(str(safe))
        default_files = [str(self.root / item) for item in candidates if (self.root / item).exists()]
        merged: list[str] = []
        for item in configured + default_files:
            if item not in merged:
                merged.append(item)
        return merged

    def _patch_work_order_files(self, stage: str) -> list[str]:
        configured = self.autopilot_config.get("patch_work_order_files") or []
        if isinstance(configured, str):
            raw_items = [
                item.strip() for item in configured.replace(";", "\n").replace(",", "\n").splitlines() if item.strip()
            ]
        else:
            raw_items = [str(item).strip() for item in configured if str(item).strip()]
        if not raw_items:
            raw_items = self._review_files(stage)
        safe, _rejected = self.patch_plan_store.normalize_editable_paths(raw_items)
        return [str(self.root / item) for item in safe]

    def _deepseek_ok(self, payload: dict[str, Any]) -> bool:
        deepseek_provider_ids = self._deepseek_provider_ids()
        for item in payload.get("reviews", []):
            if str(item.get("provider") or "") in deepseek_provider_ids and review_gate_passed(item):
                return True
        return False

    def _decision(self, verification: list[dict[str, Any]], committee: dict[str, Any]) -> dict[str, Any]:
        verification_ok = verification_evidence_valid(verification)
        require_deepseek = bool(self.autopilot_config.get("require_deepseek", True))
        deepseek_ok = bool(committee.get("deepseek_ok"))
        committee_ok = review_gate_passed(committee)
        if verification_ok and (not require_deepseek or deepseek_ok) and committee_ok:
            status = "PASS"
            summary = "Verification and committee gates passed."
        elif verification_ok and committee.get("dry_run"):
            status = "NEEDS_ATTENTION"
            summary = "Local verification passed, but live DeepSeek acceptance is still required; dry runs cannot pass."
        elif verification_ok and (not require_deepseek or deepseek_ok):
            status = "NEEDS_ATTENTION"
            summary = "Core gates passed, but at least one committee participant reported an issue."
        else:
            status = "BLOCKED"
            summary = "Required verification or DeepSeek acceptance did not pass."
        return {
            "status": status,
            "summary": summary,
            "verification_ok": verification_ok,
            "deepseek_required": require_deepseek,
            "deepseek_ok": deepseek_ok,
            "committee_ok": committee_ok,
            "transport_ok": committee.get("transport_ok") is True,
            "report_valid": committee.get("report_valid") is True,
            "review_verdict": committee.get("verdict", "UNVERIFIED"),
            "subject_match": committee.get("subject_match") is True,
            "evidence_valid": committee.get("evidence_valid") is True,
            "review_subject_hash": committee.get("subject_hash", ""),
        }

    def _write_records(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        selected_models: list[str],
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
        committee: dict[str, Any],
        decision: dict[str, Any],
    ) -> AutopilotRecord:
        autopilot_dir = self.root / "docs" / "autopilot"
        verification_dir = self.root / "docs" / "verification"
        review_dir = self.root / "docs" / "committee_reviews"
        for folder in (autopilot_dir, verification_dir, review_dir):
            folder.mkdir(parents=True, exist_ok=True)

        state_path = autopilot_dir / f"{cycle_id}.json"
        verification_path = verification_dir / f"{stage}-{cycle_id}.md"
        review_path = review_dir / f"{stage}-{cycle_id}.md"

        state = {
            "cycle_id": cycle_id,
            "stage": stage,
            "target_version": target,
            "selected_models": selected_models,
            "health": health,
            "verification": verification,
            "committee": committee,
            "decision": decision,
        }
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        verification_path.write_text(
            self._verification_markdown(cycle_id, stage, target, verification),
            encoding="utf-8",
        )
        review_path.write_text(
            self._review_markdown(cycle_id, stage, target, selected_models, health, committee, decision),
            encoding="utf-8",
        )
        latest_path = autopilot_dir / "latest.md"
        latest_path.write_text(
            self._cycle_markdown(cycle_id, stage, target, selected_models, health, verification, committee, decision),
            encoding="utf-8",
        )
        return AutopilotRecord(
            cycle_id=cycle_id,
            stage=stage,
            target_version=target,
            status=str(decision.get("status")),
            summary=str(decision.get("summary")),
            verification_path=str(verification_path),
            committee_review_path=str(review_path),
            state_path=str(state_path),
            report_path=str(committee.get("report_path") or ""),
        )

    def _safe_write_records(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        selected_models: list[str],
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
        committee: dict[str, Any],
        decision: dict[str, Any],
    ) -> tuple[AutopilotRecord, list[str]]:
        try:
            return (
                self._write_records(
                    cycle_id=cycle_id,
                    stage=stage,
                    target=target,
                    selected_models=selected_models,
                    health=health,
                    verification=verification,
                    committee=committee,
                    decision=decision,
                ),
                [],
            )
        except Exception as exc:
            error = f"Autopilot record write failed: {exc}"
            return (
                AutopilotRecord(
                    cycle_id=cycle_id,
                    stage=stage,
                    target_version=target,
                    status=str(decision.get("status") or "BLOCKED"),
                    summary=f"{decision.get('summary') or 'Cycle completed with record-write failure.'} {error}",
                    verification_path="",
                    committee_review_path="",
                    state_path="",
                    report_path=str(committee.get("report_path") or ""),
                ),
                [error],
            )

    def _verification_markdown(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        verification: list[dict[str, Any]],
    ) -> str:
        lines = [
            f"# Phoenix {stage} Autopilot Verification",
            "",
            f"- Cycle: `{cycle_id}`",
            f"- Target: `{target}`",
            "",
            "## Checks",
            "",
        ]
        for item in verification:
            status = "PASS" if item.get("ok") else "FAIL"
            command = " ".join(item.get("command") or [])
            lines.append(f"### {status}: `{command}`")
            if item.get("stdout"):
                lines.append("\n```text\n" + str(item.get("stdout")).strip() + "\n```")
            if item.get("stderr"):
                lines.append("\n```text\n" + str(item.get("stderr")).strip() + "\n```")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def _review_markdown(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        models: list[str],
        health: list[dict[str, Any]],
        committee: dict[str, Any],
        decision: dict[str, Any],
    ) -> str:
        lines = [
            f"# Phoenix {stage} Autopilot Committee Review",
            "",
            f"- Cycle: `{cycle_id}`",
            f"- Target: `{target}`",
            f"- Models: `{', '.join(models) or 'auto'}`",
            f"- Decision: `{decision.get('status')}`",
            f"- DeepSeek OK: `{decision.get('deepseek_ok')}`",
            f"- Report: `{committee.get('report_path') or '(not generated)'}`",
            "",
            "## Provider Health",
            "",
        ]
        for item in health:
            status = "OK" if item.get("ok") else "ERROR"
            scope = "selected" if item.get("selected") else "optional"
            lines.append(
                f"- `{item.get('provider')}`: {status}; {scope}; {item.get('diagnosis') or item.get('model_count')}"
            )
        lines.extend(["", "## Summary", "", str(decision.get("summary") or "")])
        if committee.get("error"):
            lines.extend(["", "## Committee Error", "", str(committee.get("error"))])
            if committee.get("diagnosis"):
                lines.extend(["", "Diagnosis: " + str(committee.get("diagnosis"))])
        return "\n".join(lines).rstrip() + "\n"

    def _cycle_markdown(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        models: list[str],
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
        committee: dict[str, Any],
        decision: dict[str, Any],
    ) -> str:
        return (
            "\n".join(
                [
                    f"# Phoenix Autopilot Cycle `{cycle_id}`",
                    "",
                    f"- Stage: `{stage}`",
                    f"- Target: `{target}`",
                    f"- Status: `{decision.get('status')}`",
                    f"- Summary: {decision.get('summary')}",
                    f"- Models: `{', '.join(models) or 'auto'}`",
                    f"- Verification checks: `{sum(1 for item in verification if item.get('ok'))}/{len(verification)}`",
                    f"- DeepSeek OK: `{decision.get('deepseek_ok')}`",
                    f"- Committee report: `{committee.get('report_path') or '(not generated)'}`",
                    "",
                    "## Provider Health",
                    "",
                    *[
                        f"- `{item.get('provider')}`: {'OK' if item.get('ok') else 'ERROR'}; {'selected' if item.get('selected') else 'optional'}; {item.get('diagnosis') or str(item.get('model_count')) + ' model(s)'}"
                        for item in health
                    ],
                ]
            ).rstrip()
            + "\n"
        )

    def _format_status(
        self,
        record: AutopilotRecord,
        health: list[dict[str, Any]],
        verification: list[dict[str, Any]],
        committee: dict[str, Any],
        decision: dict[str, Any],
        stage_plan: dict[str, Any] | None = None,
        checkpoint: dict[str, Any] | None = None,
        runtime_errors: list[str] | None = None,
    ) -> str:
        lines = [
            "# Phoenix Autopilot Cycle",
            "",
            f"Cycle: {record.cycle_id}",
            f"Stage: {record.stage}",
            f"Target: {record.target_version}",
            f"Decision: {record.status}",
            f"Summary: {record.summary}",
            "",
            f"Verification: {sum(1 for item in verification if item.get('ok'))}/{len(verification)} passed",
            f"DeepSeek required: {decision.get('deepseek_required')}",
            f"DeepSeek OK: {decision.get('deepseek_ok')}",
            f"Committee OK: {decision.get('committee_ok')}",
            f"Git checkpoint: {(checkpoint or {}).get('status', 'SKIPPED')}",
            "",
            "Records:",
            f"- {record.verification_path}",
            f"- {record.committee_review_path}",
            f"- {record.state_path}",
        ]
        if record.report_path:
            lines.append(f"- {record.report_path}")
        if stage_plan:
            lines.extend(
                [
                    "",
                    "Stage plan:",
                    f"- Plan: {stage_plan.get('plan_id')}",
                    f"- Status: {stage_plan.get('status')}",
                    f"- Next action: {stage_plan.get('next_action')}",
                    f"- Path: {stage_plan.get('plan_path')}",
                ]
            )
        if checkpoint:
            lines.extend(
                [
                    "",
                    "Git checkpoint:",
                    f"- Status: {checkpoint.get('status')}",
                    f"- Commit: {checkpoint.get('commit') or '(none)'}",
                    f"- Tag: {checkpoint.get('tag') or '(none)'}",
                ]
            )
            for detail in checkpoint.get("details") or []:
                lines.append(f"- {detail}")
            if checkpoint.get("error"):
                lines.append(f"- Error: {checkpoint.get('error')}")
        if runtime_errors:
            lines.extend(["", "Runtime issues:"])
            for item in runtime_errors:
                lines.append(f"- {item}")
        failed_health = [item for item in health if not item.get("ok")]
        if failed_health:
            lines.extend(["", "Provider issues:"])
            for item in failed_health:
                lines.append(f"- {item.get('provider')}: {item.get('diagnosis') or item.get('error')}")
        if committee.get("error"):
            lines.extend(["", "Committee error:", str(committee.get("error"))])
        return "\n".join(lines).rstrip()

    def _format_loop_status(self, state: dict[str, Any], cycles: list[dict[str, Any]]) -> str:
        lines = [
            "# Phoenix Autopilot Loop",
            "",
            f"Loop: {state.get('loop_id') or '(no loop id)'}",
            f"Status: {state.get('status')}",
            f"Cycles: {state.get('cycles_completed', 0)}/{state.get('max_cycles', 0)}",
            f"Stop requested: {state.get('requested_stop')}",
            f"Last cycle: {state.get('last_cycle_id') or '(none)'}",
            f"Last decision: {state.get('last_decision') or '(none)'}",
            f"State file: {state.get('state_path')}",
        ]
        if state.get("stop_reason"):
            lines.append(f"Stop reason: {state.get('stop_reason')}")
        if cycles:
            lines.extend(["", "Cycles:"])
            for item in cycles:
                checkpoint = item.get("checkpoint") or {}
                lines.append(
                    f"- {item.get('cycle_id')}: {item.get('status')} | "
                    f"{item.get('summary')} | git {checkpoint.get('status', 'SKIPPED')}"
                )
        return "\n".join(lines).rstrip()
