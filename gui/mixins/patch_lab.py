"""Patch Lab panel mixin for the Phoenix Command Center GUI.

This module provides ``PatchLabMixin``, which owns every method related to
the **Patch Lab** tab – the controlled script-rewrite workflow covering plan,
propose, review, approve, apply, verify, and rollback operations.

The mixin is designed to be combined with ``CommitteeApp`` (or any class that
exposes the same instance attributes).  It does **not** define ``__init__``;
all required widgets, variables, and data structures are expected to already
exist on ``self`` when these methods are called.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import tkinter as tk
from collections.abc import Iterable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from collaboration.legacy_guard import guard_bound_legacy_action

try:
    from tkinterdnd2 import DND_FILES  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - tkinter still works without tkdnd.
    DND_FILES = ""

try:
    from ..execution_gatekeeper import run_execution_gate_file
    from ..model_committee import CommitteeRunner, collect_context_paths
    from ..model_committee_patch import ControlledPatchWorkflow, PatchApplyResult
    from ..model_committee_patch_engine import PatchEngineRouter
    from ..model_committee_patch_engine_evidence import PatchEngineEvidenceStore
    from ..patch_result_recorder import record_patch_result_file
    from ..phoenix_patch_plan import PhoenixPatchPlanStore
    from ..task_handoff_manager import claim_stage_file
    from ..task_plan_generator import (
        first_executable_stage_id,
        summarize_task_plan,
    )
    from ..task_plan_schema import load_task_plan
    from .shared import (
        patch_auto_repair_diff_format_allowed,
        patch_diff_check_failure_guidance,
        patch_repair_current_diff_enabled,
        resolve_patch_target_inputs,
        task_plan_patch_lab_inputs,
    )
except ImportError:  # pragma: no cover - supports running this file directly.
    try:
        from execution_gatekeeper import run_execution_gate_file
        from gui.mixins.shared import (
            patch_auto_repair_diff_format_allowed,
            patch_diff_check_failure_guidance,
            patch_repair_current_diff_enabled,
            resolve_patch_target_inputs,
            task_plan_patch_lab_inputs,
        )
        from model_committee import CommitteeRunner, collect_context_paths
        from model_committee_patch import ControlledPatchWorkflow, PatchApplyResult
        from model_committee_patch_engine import PatchEngineRouter
        from model_committee_patch_engine_evidence import PatchEngineEvidenceStore
        from patch_result_recorder import record_patch_result_file
        from phoenix_patch_plan import PhoenixPatchPlanStore
        from task_handoff_manager import claim_stage_file
        from task_plan_generator import (
            first_executable_stage_id,
            summarize_task_plan,
        )
        from task_plan_schema import load_task_plan
    except ImportError:  # pragma: no cover - flat layout fallback.
        from execution_gatekeeper import run_execution_gate_file
        from gui.mixins.shared import (
            patch_auto_repair_diff_format_allowed,
            patch_diff_check_failure_guidance,
            patch_repair_current_diff_enabled,
            resolve_patch_target_inputs,
            task_plan_patch_lab_inputs,
        )
        from model_committee import CommitteeRunner, collect_context_paths
        from model_committee_patch import ControlledPatchWorkflow, PatchApplyResult
        from model_committee_patch_engine import PatchEngineRouter
        from model_committee_patch_engine_evidence import PatchEngineEvidenceStore
        from patch_result_recorder import record_patch_result_file
        from phoenix_patch_plan import PhoenixPatchPlanStore
        from task_handoff_manager import claim_stage_file
        from task_plan_generator import (
            first_executable_stage_id,
            summarize_task_plan,
        )
        from task_plan_schema import load_task_plan


class PatchLabMixin:
    """Mixin providing the entire Patch Lab tab.

    Covers plan construction, proposal generation, diff checking/repair,
    review pipelines, apply/verify/rollback, work-order integration,
    task-plan binding, session management, and manifest writing.
    """

    # ------------------------------------------------------------------
    # Tab construction
    # ------------------------------------------------------------------

    def _build_patch_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Patch Lab")
        self._remember_tab(
            tab,
            "Patch Lab",
            "Controlled script rewrite workflow: plan, propose, review, approve, apply, verify, rollback.",
        )

        shell = ttk.Frame(tab, style="Surface.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(shell, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        right_shell = ttk.Frame(shell, style="Panel.TFrame")
        right_shell.pack(side=tk.LEFT, fill=tk.Y, padx=(14, 0))
        self.patch_controls_canvas = tk.Canvas(
            right_shell,
            width=340,
            bg=self.colors["panel"],
            bd=0,
            highlightthickness=0,
            yscrollincrement=24,
        )
        self.patch_controls_scrollbar = ttk.Scrollbar(
            right_shell,
            orient=tk.VERTICAL,
            command=self.patch_controls_canvas.yview,
        )
        self.patch_controls_canvas.configure(yscrollcommand=self.patch_controls_scrollbar.set)
        self.patch_controls_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.patch_controls_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        right = ttk.Frame(self.patch_controls_canvas, padding=16, style="Panel.TFrame")
        self.patch_controls_window = self.patch_controls_canvas.create_window((0, 0), window=right, anchor=tk.NW)
        right.bind(
            "<Configure>",
            lambda _event: self.patch_controls_canvas.configure(scrollregion=self.patch_controls_canvas.bbox("all")),
        )
        self.patch_controls_canvas.bind(
            "<Configure>",
            lambda event: self.patch_controls_canvas.itemconfigure(self.patch_controls_window, width=event.width),
        )
        self._bind_canvas_mousewheel(self.patch_controls_canvas)

        ttk.Label(left, text="Script Rewrite", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(
            left,
            text="Build -> Review -> Apply with automatic verification. Advanced queue and repair tools are folded on the right.",
            style="Muted.TLabel",
        ).pack(anchor=tk.W, pady=(2, 10))

        self.patch_root_var = tk.StringVar(value=str(Path.cwd()))
        root_row = ttk.Frame(left, style="Panel.TFrame")
        root_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(root_row, text="Allowed root").pack(side=tk.LEFT)
        ttk.Entry(root_row, textvariable=self.patch_root_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 8))
        ttk.Button(root_row, text="Browse", command=self._patch_browse_root).pack(side=tk.LEFT)

        self.patch_files_var = tk.StringVar()
        files_row = ttk.Frame(left, style="Panel.TFrame")
        files_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(files_row, text="Target files / folders").pack(side=tk.LEFT)
        ttk.Entry(files_row, textvariable=self.patch_files_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 8))
        ttk.Button(files_row, text="Files", command=self._patch_browse_files).pack(side=tk.LEFT)
        ttk.Button(files_row, text="Folder", command=self._patch_browse_folder).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(files_row, text="Use Root", command=self._patch_use_root).pack(side=tk.LEFT, padx=(6, 0))

        plan_panel = ttk.Frame(left, style="Panel.TFrame")
        plan_panel.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(plan_panel, text="Plan / evidence attachments").pack(anchor=tk.W)
        self.patch_plan_attachment_list = tk.Listbox(plan_panel, height=3, exportselection=False)
        self.patch_plan_attachment_list.pack(fill=tk.X, pady=(4, 4))
        self._style_listbox(self.patch_plan_attachment_list)
        self.patch_plan_drop_zone = tk.Label(
            plan_panel,
            text="Drop plan reports or evidence files here",
            bg=self.colors["surface_2"],
            fg=self.colors["muted"],
            bd=1,
            relief=tk.SOLID,
            padx=8,
            pady=7,
        )
        self.patch_plan_drop_zone.pack(fill=tk.X, pady=(2, 4))
        plan_buttons = ttk.Frame(plan_panel, style="Panel.TFrame")
        plan_buttons.pack(fill=tk.X)
        ttk.Button(plan_buttons, text="Attach Plans", command=self._patch_attach_plan_files).pack(side=tk.LEFT)
        ttk.Button(plan_buttons, text="Attach Folder", command=self._patch_attach_plan_folder).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(plan_buttons, text="Clear Plans", command=self._patch_clear_plan_attachments).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        self._enable_patch_plan_drag_drop(self.patch_plan_drop_zone, self.patch_plan_attachment_list)

        ttk.Label(left, text="Requirement").pack(anchor=tk.W)
        self.patch_requirement_text = tk.Text(left, height=5, wrap=tk.WORD)
        self.patch_requirement_text.pack(fill=tk.X, pady=(4, 8))
        self._style_text(self.patch_requirement_text)
        self.patch_requirement_text.insert("1.0", self.patch_requirement_placeholder)

        ttk.Label(left, text="Patch Diff").pack(anchor=tk.W)
        self.patch_diff_text = tk.Text(left, height=18, wrap=tk.NONE)
        self.patch_diff_text.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self._style_text(self.patch_diff_text)
        self.patch_diff_text.bind("<KeyRelease>", self._on_patch_diff_changed)

        ttk.Label(right, text="Controls", style="Section.TLabel").pack(anchor=tk.W)
        self.patch_approved_var = tk.BooleanVar(value=False)
        self.patch_backup_dir_var = tk.StringVar(value="")
        self.patch_verify_command_var = tk.StringVar(value="")
        self.patch_session_id_var = tk.StringVar(value="Session: none")
        self.patch_status_var = tk.StringVar(value="Ready. No patch has been applied.")
        self.patch_session_id = ""

        ttk.Label(right, textvariable=self.patch_session_id_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W, pady=(4, 0)
        )
        self.patch_task_plan_status_var = tk.StringVar(value="Task Plan: none")
        ttk.Label(right, textvariable=self.patch_task_plan_status_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W, pady=(4, 0)
        )

        progress_box = ttk.Frame(right, padding=(0, 10, 0, 8), style="Panel.TFrame")
        progress_box.pack(fill=tk.X)
        self.patch_run_status_var = tk.StringVar(value="Idle")
        self.patch_run_detail_var = tk.StringVar(value="No Patch Lab run is active.")
        ttk.Label(progress_box, textvariable=self.patch_run_status_var, style="CardTitle.TLabel").pack(anchor=tk.W)
        self.patch_run_progress = ttk.Progressbar(progress_box, mode="determinate", maximum=100)
        self.patch_run_progress.pack(fill=tk.X, pady=(6, 4))
        ttk.Label(progress_box, textvariable=self.patch_run_detail_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W
        )
        self.patch_run_route_var = tk.StringVar(
            value="○ Inputs  ○ Gate  ○ Models  ○ Materialize  ○ Review  ○ Apply  ○ Verify"
        )
        ttk.Label(progress_box, textvariable=self.patch_run_route_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W, pady=(4, 0)
        )

        ttk.Label(right, text="Patch models").pack(anchor=tk.W, pady=(12, 2))
        self.patch_models_list = tk.Listbox(right, width=34, height=6, selectmode=tk.MULTIPLE, exportselection=False)
        self.patch_models_list.pack(fill=tk.X, pady=(4, 6))
        self._style_listbox(self.patch_models_list)
        self._populate_patch_models()
        ttk.Button(right, text="Safe Default", command=self._select_default_patch_models).pack(fill=tk.X, pady=(0, 10))

        ttk.Label(right, text="Patch Workflow", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(4, 2))
        self.patch_review_button = ttk.Button(right, text="Manual Plan", command=self._patch_generate_controller_plan)
        self.patch_review_button.pack(fill=tk.X, pady=(6, 0))
        self.patch_start_button = ttk.Button(
            right, text="Start", command=self._patch_start_from_plan, style="Accent.TButton"
        )
        self.patch_start_button.pack(fill=tk.X, pady=(8, 0))
        self.patch_approve_checkbutton = ttk.Checkbutton(
            right, text="Approve patch", variable=self.patch_approved_var, command=self._update_patch_apply_state
        )
        self.patch_approve_checkbutton.pack(anchor=tk.W, pady=(12, 0))
        self.patch_apply_button = ttk.Button(right, text="Apply", command=self._patch_apply_and_auto_verify)
        self.patch_apply_button.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Rollback", command=self._patch_rollback).pack(fill=tk.X, pady=(8, 0))
        self.patch_repair_button = ttk.Button(
            right, text="Repair Current Diff", command=self._patch_repair_current_diff
        )
        self.patch_repair_button.pack(fill=tk.X, pady=(8, 0))

        self.patch_advanced_visible = tk.BooleanVar(value=False)
        self.patch_advanced_toggle_var = tk.StringVar(value="Show Work Orders / Repair")
        ttk.Button(right, textvariable=self.patch_advanced_toggle_var, command=self._toggle_patch_advanced).pack(
            fill=tk.X, pady=(12, 0)
        )
        self.patch_advanced_frame = ttk.Frame(right, style="Panel.TFrame")
        ttk.Button(self.patch_advanced_frame, text="Check Current Diff", command=self._patch_check_diff).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(self.patch_advanced_frame, text="Review Current Diff", command=self._patch_review_proposal).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Label(self.patch_advanced_frame, text="Verify command").pack(anchor=tk.W, pady=(12, 2))
        ttk.Entry(self.patch_advanced_frame, textvariable=self.patch_verify_command_var).pack(fill=tk.X)
        ttk.Label(
            self.patch_advanced_frame,
            text="Blank = compile touched Python files after Apply.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor=tk.W, pady=(3, 0))
        ttk.Button(self.patch_advanced_frame, text="Run Verify Only", command=self._patch_verify).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(self.patch_advanced_frame, text="Load Work Order", command=self._patch_load_latest_work_order).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(
            self.patch_advanced_frame, text="Generate From Work Order", command=self._patch_generate_from_work_order
        ).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(
            self.patch_advanced_frame, text="Work Order Review Pipeline", command=self._patch_work_order_review_pipeline
        ).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(
            self.patch_advanced_frame, text="Apply + Verify Approved", command=self._patch_apply_verify_approved
        ).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(
            self.patch_advanced_frame, text="Generate Repair Diff", command=self._patch_generate_repair_diff
        ).pack(fill=tk.X, pady=(8, 0))

        ttk.Label(right, text="Lab Feedback").pack(anchor=tk.W, pady=(16, 2))
        patch_status_frame = ttk.Frame(right, style="Panel.TFrame")
        patch_status_frame.pack(fill=tk.BOTH, expand=True)
        self.patch_status_text = tk.Text(patch_status_frame, width=42, height=18, wrap=tk.WORD)
        self.patch_status_scrollbar = ttk.Scrollbar(
            patch_status_frame, orient=tk.VERTICAL, command=self.patch_status_text.yview
        )
        self.patch_status_text.configure(yscrollcommand=self.patch_status_scrollbar.set)
        self.patch_status_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.patch_status_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._style_text(self.patch_status_text)
        self._replace_text(self.patch_status_text, self.patch_status_var.get())
        self._update_patch_apply_state()

    # ------------------------------------------------------------------
    # Build + state helpers
    # ------------------------------------------------------------------

    def _patch_plan_store(self) -> PhoenixPatchPlanStore:
        return PhoenixPatchPlanStore(Path(__file__).resolve().parent)

    def _patch_workflow(self) -> ControlledPatchWorkflow:
        return ControlledPatchWorkflow(self.patch_root_var.get().strip() or Path.cwd())

    def _patch_engine(self) -> PatchEngineRouter:
        return PatchEngineRouter(self.patch_root_var.get().strip() or Path.cwd())

    def _patch_engine_evidence_store(self) -> PatchEngineEvidenceStore:
        return PatchEngineEvidenceStore(self.patch_root_var.get().strip() or Path.cwd())

    def _patch_set_status(self, text: str) -> None:
        stamp = _dt.datetime.now().strftime("%H:%M:%S")
        message = f"[{stamp}] {text}"
        if hasattr(self, "patch_status_text"):
            self._replace_text(self.patch_status_text, message)
        self._log(message)

    def _patch_target_files(self) -> list[str]:
        return [item.strip() for item in self.patch_files_var.get().split(";") if item.strip()]

    def _patch_requirement_value(self) -> str:
        if not hasattr(self, "patch_requirement_text"):
            return ""
        value = self.patch_requirement_text.get("1.0", tk.END).strip()
        placeholder = str(getattr(self, "patch_requirement_placeholder", "")).strip()
        return "" if placeholder and value == placeholder else value

    def _patch_clear_generated_plan(self) -> None:
        self.patch_generated_plan = ""
        self.patch_last_plan_report_path = ""
        self._update_patch_apply_state()

    def _patch_diff_ready(self) -> bool:
        if not hasattr(self, "patch_diff_text"):
            return False
        return bool(self.patch_diff_text.get("1.0", tk.END).strip())

    def _remember_patch_diff_check(self, result: Any) -> None:
        if hasattr(result, "to_dict"):
            self.patch_last_diff_check_result = result.to_dict()
        elif isinstance(result, dict):
            self.patch_last_diff_check_result = dict(result)
        else:
            self.patch_last_diff_check_result = {}

    def _on_patch_diff_changed(self, _event: tk.Event | None = None) -> None:
        self.patch_diff_check_ok = False
        self.patch_last_diff_check_result = {}
        if hasattr(self, "patch_approved_var") and self.patch_approved_var.get():
            self.patch_approved_var.set(False)
        self._update_patch_apply_state()

    # ------------------------------------------------------------------
    # Review pipeline state
    # ------------------------------------------------------------------

    def _set_patch_review_busy(self, busy: bool) -> None:
        self.patch_review_running = bool(busy)
        self._update_patch_apply_state()

    def _patch_run_route(self, active_stage: str, failed: bool = False) -> str:
        stages = [
            ("inputs", "Inputs"),
            ("gate", "Gate"),
            ("models", "Models"),
            ("materialize", "Materialize"),
            ("review", "Review"),
            ("apply", "Apply"),
            ("verify", "Verify"),
        ]
        order = [stage for stage, _label in stages]
        active_index = order.index(active_stage) if active_stage in order else -1
        parts: list[str] = []
        for idx, (stage, label) in enumerate(stages):
            if failed and idx == active_index:
                marker = "!"
            elif stage == active_stage:
                marker = "●"
            elif active_index >= 0 and idx < active_index:
                marker = "✓"
            else:
                marker = "○"
            parts.append(f"{marker} {label}")
        return "  ".join(parts)

    def _reset_patch_run_progress(self, detail: str = "") -> None:
        if hasattr(self, "patch_run_progress"):
            self.patch_run_progress.configure(mode="determinate", maximum=100)
            self.patch_run_progress["value"] = 3
        if hasattr(self, "patch_run_status_var"):
            self.patch_run_status_var.set("Running")
        if hasattr(self, "patch_run_detail_var"):
            self.patch_run_detail_var.set(detail or "Patch Lab run started.")
        if hasattr(self, "patch_run_route_var"):
            self.patch_run_route_var.set(self._patch_run_route("inputs"))

    def _update_patch_run_progress(self, event: dict[str, Any]) -> None:
        stage = str(event.get("stage") or "inputs")
        status = str(event.get("status") or "running")
        failed = status in {"blocked", "error", "failed"}
        message = str(event.get("message") or "")
        completed = int(event.get("completed") or 0)
        total = int(event.get("total") or 0)

        value = 5
        if stage == "inputs":
            value = 12 if not failed else 100
        elif stage == "gate":
            value = 25 if status == "running" else (35 if not failed else 100)
        elif stage == "models":
            value = 40 + int(35 * max(0, min(completed, total)) / total) if total else 45
        elif stage == "materialize":
            value = 82 if status == "running" else (88 if not failed else 100)
        elif stage == "review":
            value = 92 if status == "running" else (95 if not failed else 100)
        elif stage == "apply":
            value = 96 if status == "running" else (98 if not failed else 100)
        elif stage == "verify":
            value = 99 if status == "running" else 100
        elif stage == "complete":
            value = 100

        if hasattr(self, "patch_run_progress"):
            self.patch_run_progress["value"] = value
        if hasattr(self, "patch_run_route_var"):
            route_stage = "verify" if stage == "complete" else stage
            self.patch_run_route_var.set(self._patch_run_route(route_stage, failed=failed))
        if hasattr(self, "patch_run_status_var"):
            if stage == "complete":
                self.patch_run_status_var.set("Complete")
            elif failed:
                self.patch_run_status_var.set("Needs attention")
            else:
                self.patch_run_status_var.set("Running")
        if hasattr(self, "patch_run_detail_var"):
            count = f" ({completed}/{total})" if total else ""
            detail = f"{stage}{count}"
            if message:
                detail += f" - {message}"
            self.patch_run_detail_var.set(detail)

    def _patch_progress_callback(self, event: dict[str, Any]) -> None:
        def apply(payload: dict[str, Any]) -> None:
            stage = str(payload.get("stage") or "")
            mapped = "models"
            if stage == "complete":
                mapped = "materialize"
            message = str(payload.get("message") or "")
            if stage and stage != mapped:
                message = f"{stage}: {message}" if message else stage
            self._update_patch_run_progress(
                {
                    "stage": mapped,
                    "status": payload.get("status") or "running",
                    "completed": payload.get("completed") or 0,
                    "total": payload.get("total") or 0,
                    "message": message,
                }
            )

        self.after(0, lambda payload=dict(event): apply(payload))

    def _update_patch_apply_state(self) -> None:
        if not hasattr(self, "patch_apply_button") or not hasattr(self, "patch_approved_var"):
            return
        if not str(getattr(self, "patch_task_plan_path", "") or ""):
            self._try_bind_attached_task_plan()
        busy = bool(getattr(self, "patch_review_running", False))
        task_plan_active = bool(str(getattr(self, "patch_task_plan_path", "") or ""))
        if hasattr(self, "patch_review_button"):
            self.patch_review_button.configure(
                text="Manual Plan" if not task_plan_active else "Manual Plan (disabled)",
                state=tk.DISABLED if busy or task_plan_active else tk.NORMAL,
            )
        if hasattr(self, "patch_start_button"):
            plan_ready = bool(str(getattr(self, "patch_generated_plan", "")).strip())
            self.patch_start_button.configure(state=tk.NORMAL if plan_ready and not busy else tk.DISABLED)
        diff_ready = self._patch_diff_ready()
        diff_checked = bool(getattr(self, "patch_diff_check_ok", False))
        if hasattr(self, "patch_approve_checkbutton"):
            if not diff_ready or not diff_checked or busy:
                self.patch_approved_var.set(False)
                self.patch_approve_checkbutton.configure(state=tk.DISABLED)
            else:
                self.patch_approve_checkbutton.configure(state=tk.NORMAL)
        ready = diff_ready and diff_checked and bool(self.patch_approved_var.get()) and not busy
        self.patch_apply_button.configure(state=tk.NORMAL if ready else tk.DISABLED)
        if hasattr(self, "patch_repair_button"):
            repair_ready = patch_repair_current_diff_enabled(diff_ready, diff_checked, busy)
            self.patch_repair_button.configure(state=tk.NORMAL if repair_ready else tk.DISABLED)

    # ------------------------------------------------------------------
    # Plan attachments
    # ------------------------------------------------------------------

    def _refresh_patch_plan_attachments(self) -> None:
        if not hasattr(self, "patch_plan_attachment_list"):
            return
        self.patch_plan_attachment_list.delete(0, tk.END)
        for index, path in enumerate(self.patch_plan_attachments):
            self.patch_plan_attachment_list.insert(tk.END, self._attachment_display(index, path))

    def _add_patch_plan_attachments(self, paths: Iterable[str]) -> int:
        seen = {self._normalize_attachment_path(path).lower() for path in self.patch_plan_attachments}
        added = 0
        for path in paths:
            normalized = self._normalize_attachment_path(path)
            key = normalized.lower()
            if key in seen:
                continue
            self.patch_plan_attachments.append(normalized)
            seen.add(key)
            added += 1
        self._refresh_patch_plan_attachments()
        if added:
            self._patch_clear_generated_plan()
            self._try_bind_attached_task_plan()
        return added

    def _patch_attach_plan_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Attach plan or evidence files")
        if not paths:
            return
        added = self._add_patch_plan_attachments(paths)
        self._patch_set_status(f"Attached {added} plan/evidence file(s).")

    def _patch_attach_plan_folder(self) -> None:
        folder = filedialog.askdirectory(title="Attach a folder of plans or evidence")
        if not folder:
            return
        paths, notes = collect_context_paths([folder], max_files=self._max_context_files())
        added = self._add_patch_plan_attachments(paths)
        lines = [f"Attached {added} plan/evidence file(s) from folder: {folder}"]
        lines.extend(notes)
        self._patch_set_status("\n".join(lines))

    def _patch_clear_plan_attachments(self) -> None:
        self.patch_plan_attachments.clear()
        self._refresh_patch_plan_attachments()
        self._patch_clear_generated_plan()
        self.patch_task_plan_path = ""
        self.patch_task_plan_stage_id = ""
        self._refresh_patch_task_plan_status()
        self._patch_set_status("Cleared plan/evidence attachments.")

    def _enable_patch_plan_drag_drop(self, *widgets: tk.Widget) -> None:
        if not DND_FILES:
            if hasattr(self, "patch_plan_drop_zone"):
                self.patch_plan_drop_zone.configure(
                    text="Install tkinterdnd2 to enable drag/drop; Attach Plans works now."
                )
            return
        for widget in widgets:
            if not hasattr(widget, "drop_target_register"):
                continue
            try:
                widget.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                widget.dnd_bind("<<Drop>>", self._patch_drop_plan_attachments)  # type: ignore[attr-defined]
            except tk.TclError as exc:
                self._log(f"Patch plan drag/drop unavailable on {widget}: {exc}")

    def _patch_drop_plan_attachments(self, event: tk.Event) -> str:
        raw_paths = self._parse_dropped_paths(str(getattr(event, "data", "")))
        paths: list[str] = []
        notes: list[str] = []
        for raw in raw_paths:
            item = Path(raw)
            if item.is_dir():
                collected, folder_notes = collect_context_paths([str(item)], max_files=self._max_context_files())
                paths.extend(collected)
                notes.extend(folder_notes)
            elif item.exists():
                paths.append(str(item))
            else:
                notes.append(f"Skipped dropped missing path: {raw}")
        added = self._add_patch_plan_attachments(paths)
        lines = [f"[Drop] Attached {added} plan/evidence file(s)."]
        lines.extend(notes)
        self._patch_set_status("\n".join(lines))
        return "break"

    def _patch_plan_context_files(self) -> tuple[list[str], list[str]]:
        if not self.patch_plan_attachments:
            return [], []
        return collect_context_paths(self.patch_plan_attachments, max_files=self._max_context_files())

    # ------------------------------------------------------------------
    # Work orders
    # ------------------------------------------------------------------

    def _patch_input_check_report(
        self,
        *,
        requirement: str,
        target_files: list[str],
        target_context_files: list[str],
        plan_context_files: list[str],
        context_notes: list[str],
        models: list[str],
        errors: list[str],
        next_step: str = "generating a diff, then Phoenix will check the diff and start proposal review.",
    ) -> str:
        lines = [
            "# Build Input Check",
            "",
            f"Status: {'BLOCKED' if errors else 'OK'}",
            f"Requirement chars: {len(requirement)}",
            f"Editable targets selected: {len(target_files)}",
            f"Editable context files found: {len(target_context_files)}",
            f"Plan/evidence files found: {len(plan_context_files)}",
            f"Patch models: {', '.join(models) or '(none)'}",
            "",
            "Editable context:",
        ]
        lines.extend(f"- {path}" for path in target_context_files[:20])
        if len(target_context_files) > 20:
            lines.append(f"- ... {len(target_context_files) - 20} more")
        if not target_context_files:
            lines.append("- (none)")
        lines.extend(["", "Plan/evidence context:"])
        lines.extend(f"- {path}" for path in plan_context_files[:20])
        if len(plan_context_files) > 20:
            lines.append(f"- ... {len(plan_context_files) - 20} more")
        if not plan_context_files:
            lines.append("- (none; using Requirement text only)")
        if context_notes:
            lines.extend(["", "Input notes:"])
            lines.extend(f"- {note}" for note in context_notes)
        if errors:
            lines.extend(["", "Errors to fix:"])
            lines.extend(f"- {error}" for error in errors)
        else:
            lines.extend(["", f"Next: {next_step}"])
        return "\n".join(lines)

    def _patch_clear_work_order_context(self) -> None:
        self.patch_active_work_order = {}
        self.patch_active_work_order_inputs = {}
        self.patch_task_plan_path = ""
        self.patch_task_plan_stage_id = ""
        self._refresh_patch_task_plan_status()
        self._patch_clear_generated_plan()

    def _patch_apply_work_order_inputs(self, work_order: dict[str, Any]) -> dict[str, Any]:
        inputs = self._patch_plan_store().patch_lab_inputs(work_order)
        self.patch_root_var.set(str(inputs["allowed_root"]))
        self.patch_files_var.set(";".join(str(path) for path in inputs["target_files"]))
        self._replace_text(self.patch_requirement_text, str(inputs["requirement"]))
        self._replace_text(self.patch_diff_text, "")
        self.patch_diff_check_ok = False
        self.patch_last_diff_check_result = {}
        self.patch_plan_attachments.clear()
        self._refresh_patch_plan_attachments()
        self.patch_task_plan_path = ""
        self.patch_task_plan_stage_id = ""
        self._refresh_patch_task_plan_status()
        self.patch_approved_var.set(False)
        self.patch_backup_dir_var.set("")
        self.patch_last_touched_files = []
        self.patch_last_apply_result = {}
        self.patch_last_verify_result = {}
        self.patch_last_failure_sample = {}
        self.patch_last_repair_work_order = {}
        self.patch_allowed_relative_paths = list(inputs.get("editable_paths") or [])
        self.patch_generated_plan = ""
        self.patch_last_plan_report_path = ""
        self.patch_auto_repair_attempts = 0
        self.patch_active_work_order = dict(work_order)
        self.patch_active_work_order_inputs = dict(inputs)
        self.patch_session_id = ""
        self.patch_session_id_var.set("Session: none")
        self._update_patch_apply_state()
        return inputs

    def _format_patch_work_order_loaded(self, work_order: dict[str, Any], inputs: dict[str, Any]) -> str:
        lines = [
            "# Patch Work Order Loaded",
            "",
            f"ID: {inputs.get('work_order_id')}",
            f"Target: {inputs.get('target_version')} / Stage: {inputs.get('active_stage')}",
            f"Status: {work_order.get('status', '')}",
            f"Editable files: {len(inputs.get('editable_paths') or [])}",
            "",
            "Editable paths:",
        ]
        lines.extend([f"- {path}" for path in inputs.get("editable_paths") or []])
        rejected = inputs.get("rejected_paths") or []
        if rejected:
            lines.extend(["", "Rejected paths:"])
            lines.extend([f"- {item.get('path')}: {item.get('reason')}" for item in rejected])
        lines.extend(
            [
                "",
                "Patch Lab has been filled from the latest Work Order.",
                "Use `Generate From Work Order` to call the patch models and create a diff proposal.",
            ]
        )
        return "\n".join(lines)

    def _patch_load_latest_work_order(self) -> None:
        try:
            work_order = self._patch_plan_store().read_latest_work_order()
            inputs = self._patch_apply_work_order_inputs(work_order)
        except Exception as exc:
            messagebox.showerror("Patch Work Order", str(exc))
            return
        self._patch_set_status(self._format_patch_work_order_loaded(work_order, inputs))

    def _patch_generate_from_work_order(self) -> None:
        try:
            work_order = self._patch_plan_store().read_latest_work_order()
            inputs = self._patch_apply_work_order_inputs(work_order)
        except Exception as exc:
            messagebox.showerror("Patch Work Order", str(exc))
            return
        self._patch_set_status(
            self._format_patch_work_order_loaded(work_order, inputs)
            + "\n\nGenerating a patch proposal from this Work Order..."
        )
        self._patch_generate_proposal()

    # ------------------------------------------------------------------
    # Target management
    # ------------------------------------------------------------------

    def _patch_relative_target_files(self, files: Iterable[str]) -> list[str]:
        return self._patch_workflow().relative_paths(files)

    def _patch_context_files(self, files: Iterable[str]) -> tuple[list[str], list[str]]:
        root = self.patch_root_var.get().strip() or Path.cwd()
        expanded, notes = collect_context_paths(
            resolve_patch_target_inputs(root, files),
            max_files=self._max_context_files(),
        )
        return expanded, notes

    def _patch_allowed_target_list(self) -> list[str]:
        return list(getattr(self, "patch_allowed_relative_paths", []) or [])

    # ------------------------------------------------------------------
    # Task plan integration
    # ------------------------------------------------------------------

    def _refresh_patch_task_plan_status(self) -> None:
        if not hasattr(self, "patch_task_plan_status_var"):
            return
        path = str(getattr(self, "patch_task_plan_path", "") or "")
        stage_id = str(getattr(self, "patch_task_plan_stage_id", "") or "")
        if not path:
            self.patch_task_plan_status_var.set("Task Plan: none")
            return
        self.patch_task_plan_status_var.set(f"Task Plan: {Path(path).name} / {stage_id or 'no stage'}")

    def _try_bind_attached_task_plan(self) -> bool:
        if str(getattr(self, "patch_task_plan_path", "") or ""):
            return True
        attachments = list(getattr(self, "patch_plan_attachments", []) or [])
        for raw_path in attachments:
            path = Path(raw_path)
            if path.suffix.lower() != ".json" or not path.exists():
                continue
            try:
                plan = load_task_plan(path)
                inputs = task_plan_patch_lab_inputs(plan)
            except Exception as exc:
                self._log(f"Attached JSON is not a task plan or could not be loaded: {exc}")
                continue
            if not plan.get("task_id") or not plan.get("workflow") or not plan.get("source_assets"):
                continue
            self.patch_task_plan_path = str(path)
            self.patch_task_plan_stage_id = str(inputs.get("stage_id") or "")
            if hasattr(self, "patch_root_var"):
                self.patch_root_var.set(str(inputs.get("allowed_root") or Path.cwd()))
            if hasattr(self, "patch_files_var"):
                self.patch_files_var.set(";".join(str(item) for item in inputs.get("target_files") or []))
            if hasattr(self, "patch_requirement_text"):
                self._replace_text(self.patch_requirement_text, str(inputs.get("requirement") or ""))
            self.patch_generated_plan = summarize_task_plan(plan)
            self.patch_last_plan_report_path = str(path)
            self._refresh_patch_task_plan_status()
            return True
        self._refresh_patch_task_plan_status()
        return False

    def _patch_provider_health_for_models(self, models: Iterable[str]) -> dict[str, dict[str, Any]] | None:
        health_results = list(getattr(self, "last_health_results", []) or [])
        if not health_results:
            return None
        model_config = self.config_data.get("models", {}) if isinstance(self.config_data, dict) else {}
        selected_providers = {
            str(model_config.get(alias, {}).get("provider") or "")
            for alias in models
            if isinstance(model_config.get(alias), dict)
        }
        selected_providers = {item for item in selected_providers if item}
        provider_health: dict[str, dict[str, Any]] = {}
        for item in health_results:
            if not isinstance(item, dict):
                continue
            provider = str(item.get("provider") or "")
            if provider and provider in selected_providers:
                provider_health[provider] = {"ok": bool(item.get("ok")), "required": True}
        return provider_health or None

    def _prepare_task_plan_patch_stage(self, models: list[str]) -> bool:
        path = str(getattr(self, "patch_task_plan_path", "") or "")
        if not path:
            return True
        self._update_patch_run_progress(
            {"stage": "gate", "status": "running", "message": "Checking task plan and repository state."}
        )
        try:
            plan = load_task_plan(path)
        except Exception as exc:
            self._patch_set_status(f"# Task Plan Gate Blocked\n\nCould not load task plan: {exc}")
            self._update_patch_run_progress(
                {"stage": "gate", "status": "blocked", "message": f"Could not load task plan: {exc}"}
            )
            return False
        stage_id = str(getattr(self, "patch_task_plan_stage_id", "") or "") or first_executable_stage_id(plan)
        self.patch_task_plan_stage_id = stage_id
        gate = run_execution_gate_file(
            path,
            stage_id=stage_id,
            provider_health=self._patch_provider_health_for_models(models),
            require_clean_repo=True,
            require_tracked_targets=True,
        )
        if not gate.ok:
            lines = ["# Task Plan Gate Blocked", "", f"Stage: {stage_id or '(none)'}", "", "Blockers:"]
            lines.extend(f"- {item}" for item in gate.blockers or ["Unknown blocker."])
            if gate.warnings:
                lines.extend(["", "Warnings:"])
                lines.extend(f"- {item}" for item in gate.warnings)
            if gate.decision_prompts:
                lines.extend(["", "Required decisions:"])
                for prompt in gate.decision_prompts:
                    data = prompt.to_dict()
                    labels = ", ".join(str(item.get("label") or item.get("option")) for item in data.get("options", []))
                    lines.append(f"- {data.get('prompt_id')}: {data.get('summary')} ({labels})")
            self._patch_set_status("\n".join(lines))
            self._refresh_patch_task_plan_status()
            self._update_patch_run_progress(
                {"stage": "gate", "status": "blocked", "message": "; ".join(gate.blockers[:2])}
            )
            return False
        claim = claim_stage_file(
            path,
            stage_id=stage_id,
            role="patch_lab",
            model_alias=", ".join(models),
            notes="Patch Lab claimed the confirmed task plan stage.",
            write=True,
        )
        if not claim.ok:
            self._patch_set_status("# Task Plan Claim Blocked\n\n" + claim.message)
            self._update_patch_run_progress({"stage": "gate", "status": "blocked", "message": claim.message})
            return False
        saved = self._task_plan_store().save_plan(claim.task_plan)
        if saved.ok:
            self.patch_task_plan_path = saved.task_plan_path
            self.current_task_plan_path = saved.task_plan_path
            self.current_task_plan = dict(saved.task_plan)
            self._refresh_chat_task_plan_panel()
        self._refresh_patch_task_plan_status()
        self._update_patch_run_progress(
            {"stage": "gate", "status": "ok", "message": "Execution gate passed and stage claimed."}
        )
        return True

    def _record_task_plan_patch_result(self, patch_result: dict[str, Any]) -> None:
        path = str(getattr(self, "patch_task_plan_path", "") or "")
        if not path:
            return
        result = record_patch_result_file(
            path,
            patch_result,
            stage_id=str(getattr(self, "patch_task_plan_stage_id", "") or ""),
            role="patch_lab",
            write=True,
        )
        if result.task_plan:
            saved = self._task_plan_store().save_plan(result.task_plan)
            if saved.ok:
                self.patch_task_plan_path = saved.task_plan_path
                self.current_task_plan_path = saved.task_plan_path
                self.current_task_plan = dict(saved.task_plan)
                self._refresh_chat_task_plan_panel()
        self._refresh_patch_task_plan_status()
        self._log(f"Task plan patch result recorded: {result.status} - {result.reason}")

    # ------------------------------------------------------------------
    # Session + manifest
    # ------------------------------------------------------------------

    def _patch_allowed_target_set(self) -> set[str]:
        return set(self._patch_allowed_target_list())

    def _patch_prepare_allowed_targets(self) -> list[str]:
        allowed = self._patch_allowed_target_list()
        if allowed:
            return allowed
        files = self._patch_target_files()
        if not files:
            raise ValueError("Select target files or folders before checking, reviewing, or applying a patch.")
        context_files, context_notes = self._patch_context_files(files)
        for note in context_notes:
            self._log(note)
        if context_files:
            allowed = self._patch_relative_target_files(context_files)
        else:
            root = self.patch_root_var.get().strip() or Path.cwd()
            folder_targets = [
                path for path in resolve_patch_target_inputs(root, files) if Path(path).expanduser().is_dir()
            ]
            if folder_targets:
                raise ValueError("No supported text/code files were found in the selected folder target.")
            allowed = self._patch_relative_target_files(files)
        self.patch_allowed_relative_paths = list(allowed)
        return allowed

    def _patch_ensure_session(self, requirement: str = "", selected_paths: Iterable[str] | None = None) -> str:
        current = str(getattr(self, "patch_session_id", "") or "")
        if current:
            return current
        allowed = list(selected_paths or self._patch_allowed_target_list())
        if not requirement:
            requirement = self._patch_requirement_value() or "Manual patch session"
        session_id = self._patch_workflow().start_session(
            requirement=requirement,
            selected_paths=allowed,
            metadata={"source": "phoenix_gui"},
        )
        self.patch_session_id = session_id
        if hasattr(self, "patch_session_id_var"):
            self.patch_session_id_var.set(f"Session: {session_id}")
        return session_id

    def _patch_record_event(self, event: str, payload: dict[str, Any] | None = None) -> None:
        session_id = str(getattr(self, "patch_session_id", "") or "")
        if not session_id:
            return
        try:
            session_dir = self._patch_workflow().record_event(session_id, event, payload or {})
            if hasattr(self, "patch_session_id_var"):
                self.patch_session_id_var.set(f"Session: {session_id}")
            if session_dir:
                self._log(f"Patch session event `{event}` recorded: {session_dir}")
        except Exception as exc:
            self._log(f"Patch session event failed: {exc}")

    def _patch_build_and_write_manifest(
        self,
        diff_text: str,
        allowed: Iterable[str],
        approved: bool = False,
    ) -> dict[str, Any]:
        requirement = self._patch_requirement_value()
        session_id = self._patch_ensure_session(requirement=requirement, selected_paths=allowed)
        workflow = self._patch_workflow()
        manifest = workflow.build_patch_manifest(
            diff_text,
            requirement=requirement,
            allowed_paths=allowed,
            approved=approved,
            verification_command=self.patch_verify_command_var.get().strip(),
        )
        paths = workflow.write_patch_manifest(session_id, manifest)
        manifest["manifest_files"] = paths
        self.patch_last_manifest = manifest
        return manifest

    def _patch_manifest_status(self, manifest: dict[str, Any]) -> str:
        check = manifest.get("check") or {}
        paths = manifest.get("manifest_files") or {}
        lines = [
            "# Patch Manifest",
            "",
            f"Risk: {manifest.get('risk_level')}",
            f"Approved: {manifest.get('approved')}",
            f"Can apply: {manifest.get('can_apply')}",
            f"Check: {check.get('message')}",
            f"Manifest: {paths.get('manifest_path', '')}",
            "",
            "Touched files:",
        ]
        lines.extend([f"- {path}" for path in manifest.get("touched_files") or []] or ["- none"])
        lines.extend(["", "Risk reasons:"])
        lines.extend([f"- {reason}" for reason in manifest.get("risk_reasons") or []] or ["- none"])
        lines.extend(["", "Verification plan:"])
        for step in manifest.get("verification_plan") or []:
            lines.append(f"- {step.get('name')}: {step.get('command') or '(manual)'}")
        lines.extend(["", "---", json.dumps(manifest, ensure_ascii=False, indent=2)])
        return "\n".join(lines)

    def _active_patch_work_order_summary(self) -> dict[str, str]:
        work_order = getattr(self, "patch_active_work_order", {}) or {}
        if not work_order:
            return {}
        return {
            "work_order_id": str(work_order.get("work_order_id") or ""),
            "target_version": str(work_order.get("target_version") or ""),
            "active_stage": str(work_order.get("active_stage") or ""),
            "source": str(work_order.get("source") or ""),
        }

    def _patch_write_pipeline_plan(
        self,
        manifest: dict[str, Any],
        *,
        review_status: str = "not_requested",
        apply_result: dict[str, Any] | None = None,
        verify_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        session_id = self._patch_ensure_session(
            requirement=self._patch_requirement_value(),
            selected_paths=manifest.get("touched_files") or self._patch_allowed_target_list(),
        )
        workflow = self._patch_workflow()
        pipeline = workflow.build_patch_pipeline_plan(
            manifest,
            review_status=review_status,
            work_order=self._active_patch_work_order_summary(),
            apply_result=apply_result,
            verify_result=verify_result,
        )
        paths = workflow.write_patch_pipeline_plan(session_id, pipeline)
        pipeline["pipeline_files"] = paths
        self.patch_last_pipeline = pipeline
        return pipeline

    def _patch_pipeline_status(self, pipeline: dict[str, Any]) -> str:
        lines = [
            "# Patch Pipeline",
            "",
            f"Review status: {pipeline.get('review_status')}",
            f"Next action: {pipeline.get('next_action')}",
            f"Pipeline: {(pipeline.get('pipeline_files') or {}).get('pipeline_path', '')}",
            "",
            "Stages:",
        ]
        for stage in pipeline.get("stages") or []:
            lines.append(f"- {stage.get('name')}: {stage.get('status')} - {stage.get('summary')}")
        return "\n".join(lines)

    def _patch_write_manifest(self) -> None:
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            messagebox.showerror("Missing patch", "Paste or generate a unified diff first.")
            return
        try:
            allowed = self._patch_prepare_allowed_targets()
        except ValueError as exc:
            messagebox.showerror("Missing editable scope", str(exc))
            return
        try:
            manifest = self._patch_build_and_write_manifest(
                diff_text,
                allowed,
                approved=False,
            )
            pipeline = self._patch_write_pipeline_plan(manifest, review_status="not_requested")
        except Exception as exc:
            messagebox.showerror("Patch manifest failed", str(exc))
            return
        check = manifest.get("check", {}) if isinstance(manifest.get("check"), dict) else {}
        self.patch_diff_check_ok = bool(check.get("ok"))
        self._remember_patch_diff_check(check)
        if check.get("ok"):
            self.patch_last_touched_files = list(manifest.get("touched_files") or [])
        else:
            self.patch_approved_var.set(False)
            self.patch_last_touched_files = []
        self._update_patch_apply_state()
        status = self._patch_manifest_status(manifest) + "\n\n---\n" + self._patch_pipeline_status(pipeline)
        if not check.get("ok"):
            status += patch_diff_check_failure_guidance()
        self._patch_set_status(status)

    # ------------------------------------------------------------------
    # Models + config
    # ------------------------------------------------------------------

    def _patch_enforce_allowed_targets(self, result: PatchApplyResult) -> PatchApplyResult:
        allowed = self._patch_allowed_target_set()
        if not result.ok or not allowed:
            return result
        touched = set(result.touched_files or [])
        outside = sorted(touched - allowed)
        if outside:
            result.ok = False
            result.message = "Patch touches files outside the selected review scope:\n" + "\n".join(
                f"- {path}" for path in outside
            )
        return result

    def _patch_model_default_aliases(self) -> list[str]:
        remote_first = ["deepseek_flash_remote"]
        local_fallback = ["gemma4_latest_reviewer", "gpt_oss_20b_code_logic"]
        models = self.config_data.get("models", {})
        remote = [alias for alias in remote_first if alias in models]
        if remote:
            return remote
        return [alias for alias in local_fallback if alias in models]

    def _populate_patch_models(self) -> None:
        if not hasattr(self, "patch_models_list"):
            return
        self.patch_models_list.delete(0, tk.END)
        for alias in sorted(self.config_data.get("models", {})):
            self.patch_models_list.insert(tk.END, alias)
        self._select_default_patch_models()

    def _select_default_patch_models(self) -> None:
        if not hasattr(self, "patch_models_list"):
            return
        defaults = set(self._patch_model_default_aliases())
        self.patch_models_list.selection_clear(0, tk.END)
        for idx in range(self.patch_models_list.size()):
            if self.patch_models_list.get(idx) in defaults:
                self.patch_models_list.selection_set(idx)

    def _select_patch_models_by_aliases(self, aliases: Iterable[str]) -> None:
        if not hasattr(self, "patch_models_list"):
            return
        requested = {str(alias) for alias in aliases if str(alias).strip()}
        if not requested:
            return
        matched = False
        self.patch_models_list.selection_clear(0, tk.END)
        for idx in range(self.patch_models_list.size()):
            if self.patch_models_list.get(idx) in requested:
                self.patch_models_list.selection_set(idx)
                matched = True
        if not matched:
            self._select_default_patch_models()

    def _selected_patch_model_aliases(self) -> list[str]:
        if not hasattr(self, "patch_models_list"):
            return []
        return [self.patch_models_list.get(i) for i in self.patch_models_list.curselection()]

    def _patch_models(self) -> list[str]:
        selected = self._selected_patch_model_aliases()
        if selected:
            return selected
        return self._patch_model_default_aliases()

    def _patch_runner_config(self, models: list[str]) -> dict[str, Any]:
        config = self._config_with_runtime_keys()
        if models:
            settings = dict(config.get("settings", {}))
            settings["orchestrator_model"] = models[0]
            config["settings"] = settings
        return config

    # ------------------------------------------------------------------
    # Browse + generate
    # ------------------------------------------------------------------

    def _toggle_patch_advanced(self) -> None:
        if not hasattr(self, "patch_advanced_frame"):
            return
        visible = not bool(self.patch_advanced_visible.get())
        self.patch_advanced_visible.set(visible)
        if visible:
            self.patch_advanced_frame.pack(fill=tk.X, pady=(2, 0))
            self.patch_advanced_toggle_var.set("Hide Work Orders / Repair")
        else:
            self.patch_advanced_frame.pack_forget()
            self.patch_advanced_toggle_var.set("Show Work Orders / Repair")

    def _patch_browse_root(self) -> None:
        path = filedialog.askdirectory(title="Select allowed patch root")
        if path:
            self._patch_clear_work_order_context()
            self.patch_root_var.set(path)

    def _patch_browse_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Select target files for rewrite")
        if paths:
            self._patch_clear_work_order_context()
            existing = self._patch_target_files()
            merged = existing + [path for path in paths if path not in existing]
            self.patch_files_var.set(";".join(merged))

    def _patch_browse_folder(self) -> None:
        folder = filedialog.askdirectory(title="Select a folder of scripts for rewrite")
        if not folder:
            return
        self._patch_clear_work_order_context()
        existing = self._patch_target_files()
        merged = existing + [folder] if folder not in existing else existing
        self.patch_files_var.set(";".join(merged))

    def _patch_use_root(self) -> None:
        self._patch_clear_work_order_context()
        root = self.patch_root_var.get().strip() or str(Path.cwd())
        self.patch_files_var.set(root)

    def _patch_build_review_patch(self) -> None:
        self._patch_start_from_plan()

    def _patch_generate_controller_plan(self) -> None:
        requirement = self._patch_requirement_value()
        files = self._patch_target_files()
        errors: list[str] = []
        if not requirement:
            errors.append(
                "Requirement is empty. Replace the placeholder with the actual goal or the exact plan section to execute."
            )
        if not files:
            errors.append("Target files/folders is empty. Select the code files Phoenix is allowed to edit.")
        try:
            context_files, context_notes = self._patch_context_files(files)
            relative_files = self._patch_relative_target_files(context_files)
        except ValueError as exc:
            context_files = []
            context_notes = []
            relative_files = []
            errors.append(f"Target outside allowed root: {exc}")
        plan_context_files, plan_notes = self._patch_plan_context_files()
        context_notes = list(context_notes) + list(plan_notes)
        if not context_files:
            errors.append("No supported editable code/text files were found from Target files/folders.")
        models = self._patch_models()
        if not models:
            errors.append("No patch-capable model is selected or configured.")
        lead_model = models[0] if models else ""
        input_report = self._patch_input_check_report(
            requirement=requirement,
            target_files=files,
            target_context_files=context_files,
            plan_context_files=plan_context_files,
            context_notes=context_notes,
            models=models,
            errors=errors,
            next_step="the lead model will generate a controller plan. No files will be changed.",
        )
        if errors:
            self._patch_set_status(input_report)
            self._patch_clear_generated_plan()
            return
        self.patch_approved_var.set(False)
        self.patch_backup_dir_var.set("")
        self.patch_last_touched_files = []
        self.patch_last_apply_result = {}
        self.patch_last_verify_result = {}
        self.patch_last_failure_sample = {}
        self.patch_last_repair_work_order = {}
        self.patch_allowed_relative_paths = list(relative_files)
        self.patch_generated_plan = ""
        self.patch_last_plan_report_path = ""
        self.patch_auto_repair_attempts = 0
        self._replace_text(self.patch_diff_text, "")
        self.patch_diff_check_ok = False
        self.patch_last_diff_check_result = {}
        self._set_patch_review_busy(True)
        selected_models = "\n".join(f"- {alias}" for alias in models)
        task = (
            "You are the lead controller model for a Phoenix multi-model code rewrite.\n"
            "Do not write a patch and do not output a diff yet. First understand the user's goal, inspect the editable files, "
            "decompose the work, and assign review responsibilities to the selected models.\n\n"
            f"Allowed root: {self.patch_root_var.get().strip()}\n"
            f"Lead controller model: {lead_model}\n"
            "Selected patch/review models:\n"
            f"{selected_models}\n\n"
            "Editable files relative to allowed root:\n" + "".join(f"- {path}\n" for path in relative_files) + "\n"
            "Attached plan/evidence files are context only and must not be modified:\n"
            + (
                "".join(f"- {path}\n" for path in plan_context_files)
                if plan_context_files
                else "- (none; use Requirement only)\n"
            )
            + "\n"
            f"User goal / requirement:\n{requirement}\n\n"
            "Return sections:\n"
            "1. Interpreted objective\n"
            "2. Relevant code areas and why\n"
            "3. Proposed implementation plan\n"
            "4. Model role assignment for the next patch/review step\n"
            "5. Non-negotiable behavior constraints\n"
            "6. Verification strategy\n"
            "7. User confirmation checklist\n"
        )

        def work() -> dict[str, str]:
            runner = CommitteeRunner(self._patch_runner_config(models), self.config_path)
            payload = runner.run(
                task=task,
                mode="plan",
                model_aliases=[lead_model],
                files=context_files + plan_context_files,
                dry_run=False,
            )
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8", errors="replace")
            return {
                "text": f"{input_report}\n\n---\nReport: {report_path}\n\n{report}",
                "report_path": str(report_path),
                "report": report,
                "lead_model": lead_model,
            }

        self._patch_set_status(input_report + f"\n\nLead model planning: {lead_model}")
        self._run_background(
            "Patch controller plan",
            work,
            target_text=self.patch_status_text,
            on_finish=self._after_patch_controller_plan,
        )

    def _after_patch_controller_plan(self, result: Any) -> None:
        result_text = self._format_background_result(result)
        ok = not (isinstance(result, str) and result.startswith("ERROR:"))
        if ok:
            self.patch_generated_plan = result.get("report", result_text) if isinstance(result, dict) else result_text
            self.patch_last_plan_report_path = result.get("report_path", "") if isinstance(result, dict) else ""
            self._patch_set_status(
                result_text
                + "\n\n---\nController plan is ready. Review it, then click Start to generate and review the patch."
            )
        else:
            self.patch_generated_plan = ""
            self.patch_last_plan_report_path = ""
            self._patch_set_status(result_text)
        self._set_patch_review_busy(False)

    def _patch_start_from_plan(self) -> None:
        if not str(getattr(self, "patch_generated_plan", "")).strip():
            messagebox.showerror(
                "Missing plan", "Click Plan first, review the generated controller plan, then click Start."
            )
            return
        self._patch_generate_proposal(auto_review=True)

    def _patch_generate_proposal(self, auto_review: bool = False) -> None:
        self._reset_patch_run_progress("Checking Patch Lab inputs.")
        requirement = self._patch_requirement_value()
        files = self._patch_target_files()
        errors: list[str] = []
        if not requirement:
            errors.append(
                "Requirement is empty. Replace the placeholder with a short instruction, even when a plan file is attached."
            )
        if not files:
            errors.append("Target files/folders is empty. Select the code files Phoenix is allowed to edit.")
        try:
            context_files, context_notes = self._patch_context_files(files)
            relative_files = self._patch_relative_target_files(context_files)
        except ValueError as exc:
            context_files = []
            context_notes = []
            relative_files = []
            errors.append(f"Target outside allowed root: {exc}")
        plan_context_files, plan_notes = self._patch_plan_context_files()
        context_notes = list(context_notes) + list(plan_notes)
        if not context_files:
            errors.append("No supported editable code/text files were found from Target files/folders.")
        models = self._patch_models()
        if not models:
            errors.append("No patch-capable model is selected or configured.")
        input_report = self._patch_input_check_report(
            requirement=requirement,
            target_files=files,
            target_context_files=context_files,
            plan_context_files=plan_context_files,
            context_notes=context_notes,
            models=models,
            errors=errors,
            next_step=(
                "generating structured Patch Engine JSON when possible, materializing a local diff, "
                "checking it, then starting proposal review."
            ),
        )
        if errors:
            self._patch_set_status(input_report)
            self._update_patch_run_progress({"stage": "inputs", "status": "blocked", "message": "; ".join(errors[:2])})
            self._update_patch_apply_state()
            return
        self._update_patch_run_progress({"stage": "inputs", "status": "ok", "message": "Inputs ready."})
        if not self._prepare_task_plan_patch_stage(models):
            self._update_patch_apply_state()
            return
        self.patch_approved_var.set(False)
        self.patch_backup_dir_var.set("")
        self.patch_last_touched_files = []
        self.patch_last_apply_result = {}
        self.patch_last_verify_result = {}
        self.patch_last_failure_sample = {}
        self.patch_last_repair_work_order = {}
        self.patch_allowed_relative_paths = list(relative_files)
        self.patch_auto_repair_attempts = 0
        self._replace_text(self.patch_diff_text, "")
        self.patch_last_diff_check_result = {}
        self._set_patch_review_busy(True)
        active_work_order = dict(getattr(self, "patch_active_work_order", {}) or {})
        metadata: dict[str, Any] = {"models": models, "source": "work_order" if active_work_order else "proposal"}
        if active_work_order:
            metadata.update(
                {
                    "work_order_id": active_work_order.get("work_order_id", ""),
                    "target_version": active_work_order.get("target_version", ""),
                    "active_stage": active_work_order.get("active_stage", ""),
                }
            )
        self.patch_session_id = self._patch_workflow().start_session(
            requirement=requirement,
            selected_paths=relative_files,
            metadata=metadata,
        )
        self.patch_session_id_var.set(f"Session: {self.patch_session_id}")
        self._patch_record_event(
            "proposal_requested",
            {
                "models": models,
                "allowed_root": self.patch_root_var.get().strip(),
                "editable_files": relative_files,
                "plan_context_files": plan_context_files,
                "work_order_id": active_work_order.get("work_order_id", ""),
            },
        )
        for note in context_notes:
            self._log(note)
        work_order_note = ""
        if active_work_order:
            work_order_note = (
                f"Patch Work Order ID: {active_work_order.get('work_order_id', '')}\n"
                f"Target version: {active_work_order.get('target_version', '')}\n"
                f"Active stage: {active_work_order.get('active_stage', '')}\n"
                "This proposal must satisfy the Work Order and stay within the editable files.\n\n"
            )
        confirmed_plan = str(getattr(self, "patch_generated_plan", "") or "").strip()
        confirmed_plan_note = f"Controller plan confirmed by the user:\n{confirmed_plan}\n\n" if confirmed_plan else ""
        all_python_targets = bool(relative_files) and all(path.lower().endswith(".py") for path in relative_files)
        function_patch_note = (
            "For Python function-level replacement, return `phoenix_function_patch_v1`:\n"
            "{\n"
            '  "schema": "phoenix_function_patch_v1",\n'
            '  "edits": [\n'
            "    {\n"
            '      "file": "relative/path.py",\n'
            '      "symbol": "function_name_or_Class.method",\n'
            '      "kind": "function_replace",\n'
            '      "replacement": "def function_name(...):\\n    ...\\n"\n'
            "    }\n"
            "  ],\n"
            '  "constraints": ["preserve behavior and output format"],\n'
            '  "verification": ["python -m py_compile <target>"]\n'
            "}\n"
            "The `replacement` must be the complete replacement function body. For class methods, include the method body; "
            "Phoenix can add the target class indentation if the replacement starts at column 0.\n\n"
            if all_python_targets
            else ""
        )
        structured_edit_note = (
            "Phoenix 2.9.8 Patch Engine preferred routes:\n"
            "Return one fenced ```json block instead of a unified diff when the change fits a structured strategy. "
            "Phoenix will materialize the JSON locally, validate touched Python, config parser, or text block structure, and generate "
            "the final unified diff before the normal check, review, apply, and verify gates.\n\n"
            f"{function_patch_note}"
            "For single-line or small exact text/block edits, return `phoenix_structured_edit_v1`:\n"
            "{\n"
            '  "schema": "phoenix_structured_edit_v1",\n'
            '  "edits": [\n'
            "    {\n"
            '      "file": "relative/path.py",\n'
            '      "kind": "structured_edit_json",\n'
            '      "operation": "replace",\n'
            '      "target": "exact old text\\n",\n'
            '      "replacement": "new text\\n"\n'
            "    }\n"
            "  ],\n"
            '  "constraints": ["preserve behavior and output format"]\n'
            "}\n"
            "Supported structured edit operations are `replace`, `delete`, `insert_before`, and `insert_after`. "
            "Use exact `target` text for replace/delete, exact `anchor` text plus `replacement` or `insert` for inserts, "
            "and set 1-based `occurrence` when the target or anchor appears more than once.\n\n"
            "For `.json`, `.yaml`, or `.yml` configuration edits, return `phoenix_config_edit_v1`:\n"
            "{\n"
            '  "schema": "phoenix_config_edit_v1",\n'
            '  "edits": [\n'
            "    {\n"
            '      "file": "relative/settings.json",\n'
            '      "kind": "config_parser_edit",\n'
            '      "operation": "set",\n'
            '      "path": ["models", "deepseek", "timeout"],\n'
            '      "expected": 30,\n'
            '      "value": 45\n'
            "    }\n"
            "  ],\n"
            '  "constraints": ["preserve unrelated config keys"]\n'
            "}\n"
            "Supported config operations are `set`, `delete`, and `append`. Prefer array paths; use `create_missing: true` "
            "only when intentionally adding a missing object path. Include `expected` when replacing or deleting known values. "
            "\n\nFor `.md`, `.markdown`, `.txt`, `.rst`, `.adoc`, or `.text` document section/block edits, return `phoenix_text_block_edit_v1`:\n"
            "{\n"
            '  "schema": "phoenix_text_block_edit_v1",\n'
            '  "edits": [\n'
            "    {\n"
            '      "file": "relative/README.md",\n'
            '      "kind": "text_block_edit",\n'
            '      "operation": "replace_section",\n'
            '      "heading": "## Usage",\n'
            '      "replacement": "## Usage\\n\\nUpdated section text.\\n"\n'
            "    }\n"
            "  ],\n"
            '  "constraints": ["preserve unrelated sections"]\n'
            "}\n"
            "Supported text block operations are `replace_section`, `replace_between_markers`, and `replace_block`. "
            "For repeated headings or marker blocks, set 1-based `occurrence`. Section replacements should include the heading line. "
            "\n\nFor generated large files or complete file rewrites, return `phoenix_whole_file_replace_v1`:\n"
            "{\n"
            '  "schema": "phoenix_whole_file_replace_v1",\n'
            '  "edits": [\n'
            "    {\n"
            '      "file": "relative/path.py",\n'
            '      "kind": "whole_file_replace",\n'
            '      "expected_sha256": "optional-current-file-sha256",\n'
            '      "content": "complete new file contents\\n"\n'
            "    }\n"
            "  ],\n"
            '  "constraints": ["preserve public behavior"]\n'
            "}\n"
            "Use whole-file replacement only when smaller structured strategies would be less reliable. "
            "For new files, set `allow_create: true`; otherwise the target file must already exist. "
            "Generated `.py`, `.json`, `.yaml`, and `.yml` files are locally parser-checked before diff generation. "
            "\n\nFor multi-file refactors, return `phoenix_patch_task_queue_v1` with ordered stages. Each stage payload must use one of the structured schemas above:\n"
            "{\n"
            '  "schema": "phoenix_patch_task_queue_v1",\n'
            '  "stages": [\n'
            "    {\n"
            '      "stage_id": "config-first",\n'
            '      "description": "Update config before code.",\n'
            '      "payload": {\n'
            '        "schema": "phoenix_config_edit_v1",\n'
            '        "edits": [{"file": "relative/settings.json", "operation": "set", "path": ["enabled"], "value": true}]\n'
            "      }\n"
            "    },\n"
            "    {\n"
            '      "stage_id": "code-second",\n'
            '      "description": "Then update dependent code.",\n'
            '      "payload": {\n'
            '        "schema": "phoenix_structured_edit_v1",\n'
            '        "edits": [{"file": "relative/app.py", "operation": "replace", "target": "OLD\\n", "replacement": "NEW\\n"}]\n'
            "      }\n"
            "    }\n"
            "  ],\n"
            '  "constraints": ["each stage must be independently materializable"]\n'
            "}\n"
            "Phoenix will materialize and git-apply each stage in a temporary workspace, then emit one final local diff for the normal gates. "
            "If no structured JSON strategy fits, fall back to one fenced ```diff block.\n\n"
        )
        task = (
            "You are preparing a controlled local code rewrite from an already supplied plan and requirement.\n"
            "Do not re-plan the whole project. Convert the plan and requirement into the smallest safe edit payload.\n"
            "Do not apply changes. Prefer Patch Engine structured JSON for multi-file staged refactors, function-level, config parser, document block, whole-file, or small exact text edits; otherwise return a unified diff. "
            "Any diff fallback must be compatible with `git apply`, must use paths relative to the allowed root, "
            "and must only touch the editable files listed below. Treat the files as a small codebase and look for cross-file issues.\n\n"
            f"{work_order_note}"
            f"{confirmed_plan_note}"
            f"{structured_edit_note}"
            f"Allowed root: {self.patch_root_var.get().strip()}\n"
            "Editable files relative to allowed root:\n" + "".join(f"- {path}\n" for path in relative_files) + "\n"
            "Attached plan/evidence files are context only and must not be modified:\n"
            + (
                "".join(f"- {path}\n" for path in plan_context_files)
                if plan_context_files
                else "- (none; use Requirement only)\n"
            )
            + "\n"
            f"Requirement:\n{requirement}\n\n"
            "Return sections:\n"
            "1. Plan source recognized\n"
            "2. Minimal implementation notes\n"
            "3. Patch Payload as one fenced ```json block with `phoenix_patch_task_queue_v1` for staged multi-file refactors, `phoenix_function_patch_v1` for Python function replacement, `phoenix_config_edit_v1` for JSON/YAML parser edits, `phoenix_text_block_edit_v1` for document section/block edits, `phoenix_whole_file_replace_v1` for generated large files or complete file rewrites, `phoenix_structured_edit_v1` for single-line or small exact block edits, otherwise one fenced ```diff block. Diff fallback must start with `diff --git`, include `--- a/...` and `+++ b/...` file headers, and contain complete hunks, not hunk fragments.\n"
            "4. Risks and behavior that must stay unchanged\n"
            "5. Verification command\n"
        )

        def work() -> dict[str, str]:
            runner = CommitteeRunner(self._patch_runner_config(models), self.config_path)
            payload = runner.run(
                task=task,
                mode="debug",
                model_aliases=models,
                files=context_files + plan_context_files,
                dry_run=False,
                progress_callback=self._patch_progress_callback,
            )
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8", errors="replace")
            return {
                "text": f"{input_report}\n\n---\nReport: {report_path}\n\n{report}",
                "report_path": str(report_path),
                "report": report,
                "input_report": input_report,
            }

        self.patch_auto_review_after_build = bool(auto_review)
        self._patch_set_status(input_report + f"\n\nGenerating patch payload with models: {', '.join(models)}")
        self._update_patch_run_progress(
            {"stage": "models", "status": "running", "message": f"Calling patch models: {', '.join(models)}"}
        )
        self._run_background(
            "Patch proposal", work, target_text=self.patch_status_text, on_finish=self._after_patch_proposal
        )

    def _after_patch_proposal(self, result: Any) -> None:
        if isinstance(result, str) and result.startswith("ERROR:"):
            self._update_patch_run_progress({"stage": "models", "status": "error", "message": result[:240]})
            self._set_patch_review_busy(False)
            return
        self._update_patch_run_progress(
            {"stage": "materialize", "status": "running", "message": "Materializing structured payload or diff."}
        )
        result_text = self._format_background_result(result)
        diff_text = ""
        check_result = None
        source_kind = "direct_diff"
        source_note = "Patch diff was extracted into the editable proposal box."
        engine_result = self._patch_engine().materialize_from_text(
            result_text,
            allowed_paths=self._patch_allowed_target_list(),
        )
        engine_summary = engine_result.to_dict()
        if engine_summary.get("diff"):
            engine_summary["diff"] = f"<{len(engine_result.diff)} chars local diff>"
        if engine_result.ok:
            diff_text = engine_result.diff
            check_result = self._patch_workflow().check_patch(
                diff_text,
                allowed_paths=self._patch_allowed_target_list(),
            )
            source_kind = engine_result.strategy or "structured_patch"
            source_note = "Structured Patch Engine payload was materialized locally into the editable Patch Diff box."

        diff_candidates: list[str] = []
        if not diff_text:
            diff_candidates = self._extract_patch_diff_candidates(result_text)
            for candidate in diff_candidates:
                candidate_check = self._patch_workflow().check_patch(
                    candidate,
                    allowed_paths=self._patch_allowed_target_list(),
                )
                if check_result is None:
                    check_result = candidate_check
                    diff_text = candidate
                if candidate_check.ok:
                    check_result = candidate_check
                    diff_text = candidate
                    break
        auto_review = bool(getattr(self, "patch_auto_review_after_build", False))
        self.patch_auto_review_after_build = False
        engine_evidence_paths: dict[str, str] = {}
        try:
            report_path = result.get("report_path", "") if isinstance(result, dict) else ""
            record = self._patch_engine_evidence_store().build_materialization_record(
                engine_result,
                allowed_paths=self._patch_allowed_target_list(),
                report_path=report_path,
                direct_diff_used=bool(source_kind == "direct_diff" and diff_text),
                direct_diff_candidates=len(diff_candidates),
                check_result=check_result,
            )
            engine_evidence_paths = self._patch_engine_evidence_store().write_materialization_record(
                str(getattr(self, "patch_session_id", "") or ""),
                record,
            )
            engine_summary["evidence_files"] = engine_evidence_paths
            self._patch_record_event("patch_engine_materialization_written", engine_evidence_paths)
        except Exception as exc:
            self._log(f"Patch Engine materialization evidence could not be written: {exc}")
        if diff_text:
            self._update_patch_run_progress({"stage": "materialize", "status": "ok", "message": "Patch diff is ready."})
            self._replace_text(self.patch_diff_text, diff_text)
            self.patch_approved_var.set(False)
            self.patch_diff_check_ok = bool(check_result.ok)
            self._remember_patch_diff_check(check_result)
            if check_result.ok:
                self.patch_last_touched_files = list(check_result.touched_files or [])
                check_note = "\n\n---\nDiff check: PASS. Review it before approval."
            else:
                self.patch_last_touched_files = []
                check_note = (
                    "\n\n---\nDiff check: BLOCKED.\n"
                    + json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
                    + patch_diff_check_failure_guidance()
                )
            analysis_note = "\n\n---\nPatch safety analysis:\n" + json.dumps(
                check_result.analysis or {}, ensure_ascii=False, indent=2
            )
            self._patch_set_status(
                result_text
                + "\n\n---\n"
                + source_note
                + check_note
                + analysis_note
                + (
                    "\n\n---\nPatch Engine materialization:\n"
                    + json.dumps(engine_summary, ensure_ascii=False, indent=2)
                    if engine_result.candidate_count or engine_result.attempts
                    else ""
                )
            )
            self._patch_record_event(
                "proposal_received",
                {
                    "diff_found": True,
                    "source": source_kind,
                    "report_path": result.get("report_path") if isinstance(result, dict) else "",
                    "check": check_result.to_dict(),
                    "patch_engine": engine_summary,
                    "patch_engine_evidence": engine_evidence_paths,
                    "diff_candidates": len(diff_candidates),
                    "auto_review": auto_review,
                },
            )
            self._record_task_plan_patch_result(
                {
                    "diff_found": True,
                    "diff": diff_text,
                    "direct_diff_fallback_used": source_kind == "direct_diff",
                    "patch_engine": engine_summary,
                    "check": check_result.to_dict(),
                }
            )
            if auto_review:
                if check_result.ok:
                    self._update_patch_run_progress(
                        {"stage": "review", "status": "running", "message": "Starting proposal review."}
                    )
                    self._patch_set_status(
                        result_text
                        + "\n\n---\n"
                        + source_note
                        + check_note
                        + analysis_note
                        + "\n\nBuild & Review Patch: diff check passed. Starting proposal review..."
                    )
                    self._patch_review_proposal()
                else:
                    if patch_auto_repair_diff_format_allowed(source_kind) and self._patch_auto_repair_diff_format(
                        diff_text, check_result, result_text
                    ):
                        return
                    self._patch_set_status(
                        result_text
                        + "\n\n---\nBuild & Review Patch stopped because diff check failed.\n"
                        + json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
                        + patch_diff_check_failure_guidance()
                    )
            if not auto_review or not check_result.ok:
                if not check_result.ok:
                    self._update_patch_run_progress(
                        {"stage": "materialize", "status": "blocked", "message": "Diff check blocked the proposal."}
                    )
                self._set_patch_review_busy(False)
            else:
                self._update_patch_apply_state()
        else:
            self._update_patch_run_progress(
                {"stage": "materialize", "status": "blocked", "message": "No structured payload or diff was found."}
            )
            self._replace_text(self.patch_diff_text, "")
            self.patch_diff_check_ok = False
            self.patch_last_touched_files = []
            materialization_note = ""
            if engine_result.candidate_count or engine_result.attempts:
                materialization_note = "\n\n---\nPatch Engine materialization attempts:\n" + json.dumps(
                    engine_summary, ensure_ascii=False, indent=2
                )
            self._patch_set_status(
                result_text
                + "\n\n---\nNo structured patch payload could be materialized and no fenced diff block was found. "
                "Add a clearer Requirement or upload a more specific plan, then run Build & Review Patch again."
                + materialization_note
            )
            self._patch_record_event(
                "proposal_received",
                {
                    "diff_found": False,
                    "source": "none",
                    "report_path": result.get("report_path") if isinstance(result, dict) else "",
                    "patch_engine": engine_summary,
                    "patch_engine_evidence": engine_evidence_paths,
                    "auto_review": auto_review,
                },
            )
            self._record_task_plan_patch_result(
                {
                    "diff_found": False,
                    "patch_engine": engine_summary,
                }
            )
            self._set_patch_review_busy(False)

    # ------------------------------------------------------------------
    # Diff repair
    # ------------------------------------------------------------------

    def _patch_auto_repair_diff_format(self, bad_diff: str, check_result: Any, source_text: str = "") -> bool:
        max_attempts = 2
        attempts = int(getattr(self, "patch_auto_repair_attempts", 0) or 0)
        if attempts >= max_attempts:
            return False
        self.patch_auto_repair_attempts = attempts + 1
        try:
            context_files, context_notes = self._patch_context_files(self._patch_target_files())
            relative_files = self._patch_relative_target_files(context_files)
        except Exception as exc:
            self._log(f"Patch diff auto-repair could not collect context: {exc}")
            return False
        models = self._patch_models()
        if not models:
            return False
        requirement = self._patch_requirement_value()
        check_payload = check_result.to_dict() if hasattr(check_result, "to_dict") else dict(check_result or {})
        task = (
            "Repair the unified diff formatting only.\n"
            "The previous patch proposal failed deterministic `git apply --check`. Do not redesign the solution, do not expand scope, "
            "and do not change the intended behavior. Return exactly one fenced ```diff block that can be applied with git apply. "
            "The diff block must start with `diff --git`, include `--- a/...` and `+++ b/...` file headers, and contain complete hunks, not hunk fragments.\n\n"
            f"Allowed root: {self.patch_root_var.get().strip()}\n"
            "Editable files relative to allowed root:\n" + "".join(f"- {path}\n" for path in relative_files) + "\n"
            f"Requirement:\n{requirement}\n\n"
            "Check failure:\n"
            f"```json\n{json.dumps(check_payload, ensure_ascii=False, indent=2)}\n```\n\n"
            "Broken diff to repair:\n"
            f"```text\n{bad_diff}\n```\n\n"
            "If the hunk headers are wrong, recompute them from the attached source file context. "
            "Preserve the same minimal code changes."
        )

        def work() -> dict[str, str]:
            runner = CommitteeRunner(self._patch_runner_config(models), self.config_path)
            payload = runner.run(task=task, mode="debug", model_aliases=models, files=context_files, dry_run=False)
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8", errors="replace")
            repair_note = (
                f"# Auto Diff Repair\n\n"
                f"Attempt: {self.patch_auto_repair_attempts}/{max_attempts}\n"
                f"Reason: Check Diff failed, so Phoenix asked the patch models to repair only the unified diff format.\n\n"
            )
            return {
                "text": repair_note + f"Report: {report_path}\n\n{report}",
                "report_path": str(report_path),
                "report": report,
            }

        notes = "\n".join(f"- {note}" for note in context_notes)
        prefix = source_text + "\n\n---\n" if source_text else ""
        self.patch_auto_review_after_build = True
        self._patch_set_status(
            prefix
            + "# Auto Diff Repair\n\n"
            + f"Attempt: {self.patch_auto_repair_attempts}/{max_attempts}\n"
            + "Check Diff failed, so Phoenix is asking the patch models to repair the diff format automatically.\n"
            + (f"\nContext notes:\n{notes}" if notes else "")
        )
        self._run_background(
            "Patch diff auto-repair", work, target_text=self.patch_status_text, on_finish=self._after_patch_proposal
        )
        return True

    def _extract_patch_diff_candidates(self, text: str) -> list[str]:
        candidates: list[str] = []
        search_regions = []
        marker = "## Committee Outputs"
        if marker in text:
            search_regions.append(text.split(marker, 1)[1])
        search_regions.append(text)
        for pattern in (
            r"```(?:diff|patch)\s*\n(.*?)```",
            r"```(?:udiff|unified diff)\s*\n(.*?)```",
        ):
            for region in search_regions:
                for match in re.finditer(pattern, region, flags=re.IGNORECASE | re.DOTALL):
                    candidate = match.group(1).strip()
                    if candidate and candidate not in candidates:
                        candidates.append(candidate)
        for region in search_regions:
            for match in re.finditer(r"(?ms)^(diff --git .+?)(?=^### |\Z)", region):
                candidate = match.group(1).strip()
                if candidate and candidate not in candidates:
                    candidates.append(candidate)
        return candidates

    def _extract_patch_diff(self, text: str) -> str:
        candidates = self._extract_patch_diff_candidates(text)
        return candidates[0] if candidates else ""

    def _patch_check_diff(self) -> None:
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            messagebox.showerror("Missing patch", "Paste or generate a unified diff first.")
            return
        try:
            allowed = self._patch_prepare_allowed_targets()
        except ValueError as exc:
            messagebox.showerror("Missing editable scope", str(exc))
            return
        self._patch_ensure_session(selected_paths=allowed)
        result = self._patch_workflow().check_patch(diff_text, allowed_paths=allowed)
        self.patch_diff_check_ok = bool(result.ok)
        self._remember_patch_diff_check(result)
        if result.ok:
            self.patch_last_touched_files = list(result.touched_files or [])
        else:
            self.patch_approved_var.set(False)
            self.patch_last_touched_files = []
        self._update_patch_apply_state()
        try:
            manifest = self._patch_build_and_write_manifest(
                diff_text,
                allowed,
                approved=self.patch_approved_var.get(),
            )
            pipeline = self._patch_write_pipeline_plan(manifest, review_status="not_requested")
        except Exception as exc:
            self._patch_set_status(
                json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
                + f"\n\nPatch manifest could not be written: {exc}"
                + (patch_diff_check_failure_guidance() if not result.ok else "")
            )
        else:
            status = self._patch_manifest_status(manifest) + "\n\n---\n" + self._patch_pipeline_status(pipeline)
            if not result.ok:
                status += patch_diff_check_failure_guidance()
            self._patch_set_status(status)
        self._patch_record_event("diff_checked", result.to_dict())

    def _patch_repair_current_diff(self) -> None:
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            self._patch_generate_repair_diff()
            return
        if bool(getattr(self, "patch_review_running", False)):
            messagebox.showinfo(
                "Patch repair", "Wait for the current Patch Lab action to finish before requesting repair."
            )
            return
        try:
            allowed = self._patch_prepare_allowed_targets()
        except ValueError as exc:
            messagebox.showerror("Missing editable scope", str(exc))
            return
        self._patch_ensure_session(selected_paths=allowed)
        check_result = self._patch_workflow().check_patch(diff_text, allowed_paths=allowed)
        self.patch_diff_check_ok = bool(check_result.ok)
        self._remember_patch_diff_check(check_result)
        if check_result.ok:
            self.patch_last_touched_files = list(check_result.touched_files or [])
            self._update_patch_apply_state()
            self._patch_set_status(
                "# Repair Current Diff\n\n"
                "Current diff already passes Check Diff. Continue with Review Current Diff, then approve deliberately."
            )
            return
        self.patch_approved_var.set(False)
        self.patch_last_touched_files = []
        self._update_patch_apply_state()
        self._patch_record_event("diff_repair_requested", check_result.to_dict())
        source_text = (
            "# Repair Current Diff\n\n"
            "Current diff check failed, so Phoenix will request a minimal diff-format repair.\n\n"
            "Check failure:\n" + json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
        )
        if self._patch_auto_repair_diff_format(diff_text, check_result, source_text):
            return
        self._patch_set_status(
            "# Repair Current Diff\n\n"
            "Automatic repair could not start. Check that at least one patch model is selected, or edit the diff manually.\n\n"
            "Check failure:\n"
            + json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
            + patch_diff_check_failure_guidance()
        )

    # ------------------------------------------------------------------
    # Review + apply + verify
    # ------------------------------------------------------------------

    def _patch_work_order_review_pipeline(self) -> None:
        if not getattr(self, "patch_active_work_order", None):
            messagebox.showerror(
                "Missing Work Order", "Load or generate from a Patch Work Order before running this pipeline."
            )
            return
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            messagebox.showerror(
                "Missing patch", "Generate or paste a patch proposal before running the review pipeline."
            )
            return
        try:
            allowed = self._patch_prepare_allowed_targets()
            manifest = self._patch_build_and_write_manifest(
                diff_text,
                allowed,
                approved=self.patch_approved_var.get(),
            )
            review_status = "requested" if manifest.get("check", {}).get("ok") else "blocked"
            pipeline = self._patch_write_pipeline_plan(manifest, review_status=review_status)
        except Exception as exc:
            messagebox.showerror("Patch pipeline failed", str(exc))
            return
        check_ok = bool(manifest.get("check", {}).get("ok"))
        status = self._patch_manifest_status(manifest) + "\n\n---\n" + self._patch_pipeline_status(pipeline)
        if check_ok:
            status += "\n\nReview pipeline is starting..."
        else:
            status += patch_diff_check_failure_guidance()
        self._patch_set_status(status)
        if not check_ok:
            self.patch_approved_var.set(False)
            self._update_patch_apply_state()
            self._patch_record_event("work_order_pipeline_blocked", pipeline)
            return
        self._patch_review_proposal()

    def _patch_review_proposal(self) -> None:
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            messagebox.showerror("Missing patch", "Paste or generate a patch proposal first.")
            return
        self._update_patch_run_progress(
            {"stage": "review", "status": "running", "message": "Checking diff before review."}
        )
        try:
            allowed = self._patch_prepare_allowed_targets()
        except ValueError as exc:
            messagebox.showerror("Missing editable scope", str(exc))
            self._update_patch_run_progress({"stage": "review", "status": "blocked", "message": str(exc)})
            return
        self._patch_ensure_session(selected_paths=allowed)
        check_result = self._patch_workflow().check_patch(diff_text, allowed_paths=allowed)
        self.patch_diff_check_ok = bool(check_result.ok)
        self._remember_patch_diff_check(check_result)
        if not check_result.ok:
            self.patch_approved_var.set(False)
            self.patch_last_touched_files = []
            self._update_patch_apply_state()
            try:
                manifest = self._patch_build_and_write_manifest(diff_text, allowed, approved=False)
                pipeline = self._patch_write_pipeline_plan(manifest, review_status="blocked")
                detail = self._patch_manifest_status(manifest)
                detail += "\n\n---\n" + self._patch_pipeline_status(pipeline)
            except Exception:
                detail = json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
            self._patch_set_status(
                "Review blocked because diff check failed:\n" + detail + patch_diff_check_failure_guidance()
            )
            self._patch_record_event("review_blocked", check_result.to_dict())
            self._update_patch_run_progress(
                {"stage": "review", "status": "blocked", "message": "Diff check failed before review."}
            )
            return
        self.patch_last_touched_files = list(check_result.touched_files or [])
        analysis = check_result.analysis or {}
        manifest = self._patch_build_and_write_manifest(diff_text, allowed, approved=False)
        pipeline = self._patch_write_pipeline_plan(manifest, review_status="requested")
        self._patch_record_event(
            "review_requested",
            {
                "touched_files": self.patch_last_touched_files,
                "analysis": analysis,
                "manifest_path": manifest.get("manifest_files", {}).get("manifest_path", ""),
                "pipeline_path": pipeline.get("pipeline_files", {}).get("pipeline_path", ""),
            },
        )
        task = (
            "Review this patch proposal for safety, path risk, regression risk, and missing verification. "
            "Do not apply it. Give a concise approve/block recommendation.\n\n"
            f"Allowed root: {self.patch_root_var.get().strip()}\n\n"
            "Touched files:\n" + "".join(f"- {path}\n" for path in self.patch_last_touched_files) + "\n"
            "Patch safety analysis:\n"
            f"```json\n{json.dumps(analysis, ensure_ascii=False, indent=2)}\n```\n\n"
            "Patch manifest:\n"
            f"```json\n{json.dumps(manifest, ensure_ascii=False, indent=2)}\n```\n\n"
            "Patch pipeline:\n"
            f"```json\n{json.dumps(pipeline, ensure_ascii=False, indent=2)}\n```\n\n"
            f"Patch proposal:\n```diff\n{diff_text}\n```"
        )

        def work() -> dict[str, str]:
            models = self._patch_models()
            runner = CommitteeRunner(self._patch_runner_config(models), self.config_path)
            payload = runner.run(task=task, mode="review", model_aliases=models or None, dry_run=False)
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8", errors="replace")
            return {"text": f"Report: {report_path}\n\n{report}", "report_path": str(report_path)}

        self._set_patch_review_busy(True)
        self._update_patch_run_progress({"stage": "review", "status": "running", "message": "Calling review models."})
        self._run_background(
            "Patch review", work, target_text=self.patch_status_text, on_finish=self._after_patch_review
        )

    def _after_patch_review(self, result: Any) -> None:
        ok = not (isinstance(result, str) and result.startswith("ERROR:"))
        self._patch_record_event(
            "review_completed",
            {
                "report_path": result.get("report_path") if isinstance(result, dict) else "",
                "ok": ok,
            },
        )
        manifest = getattr(self, "patch_last_manifest", None)
        if isinstance(manifest, dict):
            try:
                self._patch_write_pipeline_plan(manifest, review_status="completed")
            except Exception as exc:
                self._log(f"Patch pipeline update after review failed: {exc}")
        self._set_patch_review_busy(False)
        self._update_patch_run_progress(
            {
                "stage": "review",
                "status": "ok" if ok else "error",
                "message": "Review completed." if ok else self._format_background_result(result)[:240],
            }
        )

    @guard_bound_legacy_action
    def _patch_apply(self, clear_approval_on_success: bool = True) -> PatchApplyResult | None:
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            messagebox.showerror("Missing patch", "Paste a unified diff before applying.")
            return None
        if not self.patch_approved_var.get():
            messagebox.showerror("Approval required", "Check `Approve patch` before applying.")
            return None
        self._update_patch_run_progress(
            {"stage": "apply", "status": "running", "message": "Checking and applying approved patch."}
        )
        workflow = self._patch_workflow()
        try:
            allowed = self._patch_prepare_allowed_targets()
        except ValueError as exc:
            messagebox.showerror("Missing editable scope", str(exc))
            self._update_patch_run_progress({"stage": "apply", "status": "blocked", "message": str(exc)})
            return None
        self._patch_ensure_session(selected_paths=allowed)
        check_result = workflow.check_patch(diff_text, allowed_paths=allowed)
        self.patch_diff_check_ok = bool(check_result.ok)
        self._remember_patch_diff_check(check_result)
        if not check_result.ok:
            self.patch_approved_var.set(False)
            self._update_patch_apply_state()
            try:
                manifest = self._patch_build_and_write_manifest(diff_text, allowed, approved=False)
                pipeline = self._patch_write_pipeline_plan(manifest, review_status="blocked")
                detail = self._patch_manifest_status(manifest)
                detail += "\n\n---\n" + self._patch_pipeline_status(pipeline)
            except Exception:
                detail = json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
            self._patch_set_status(
                "Apply blocked because diff check failed:\n" + detail + patch_diff_check_failure_guidance()
            )
            self._patch_record_event("apply_blocked", check_result.to_dict())
            self._record_task_plan_patch_result(
                {
                    "diff_found": bool(diff_text),
                    "diff": diff_text,
                    "direct_diff_fallback_used": True,
                    "apply_ok": False,
                    "apply_message": "Diff check failed before apply.",
                    "patch_engine": {
                        "ok": False,
                        "message": check_result.to_dict().get("message", "Diff check failed."),
                        "candidate_count": 1,
                    },
                }
            )
            self._update_patch_run_progress(
                {"stage": "apply", "status": "blocked", "message": "Diff check failed before apply."}
            )
            return None
        manifest = self._patch_build_and_write_manifest(diff_text, allowed, approved=True)
        if not manifest.get("can_apply"):
            self.patch_diff_check_ok = False
            self.patch_approved_var.set(False)
            self._update_patch_apply_state()
            pipeline = self._patch_write_pipeline_plan(manifest, review_status="completed")
            self._patch_record_event("apply_blocked_by_manifest", manifest)
            self._patch_set_status(
                "Apply blocked by patch manifest:\n"
                + self._patch_manifest_status(manifest)
                + "\n\n---\n"
                + self._patch_pipeline_status(pipeline)
            )
            self._record_task_plan_patch_result(
                {
                    "diff_found": bool(diff_text),
                    "diff": diff_text,
                    "direct_diff_fallback_used": True,
                    "apply_ok": False,
                    "apply_message": "Patch manifest blocked apply.",
                    "patch_engine": {
                        "ok": True,
                        "candidate_count": 1,
                    },
                }
            )
            self._update_patch_run_progress(
                {"stage": "apply", "status": "blocked", "message": "Patch manifest blocked apply."}
            )
            return None
        self._patch_record_event(
            "apply_approved",
            {
                "touched_files": list(check_result.touched_files or []),
                "manifest_path": manifest.get("manifest_files", {}).get("manifest_path", ""),
            },
        )
        result = workflow.apply_patch(diff_text, approved=True, allowed_paths=allowed)
        self.patch_last_apply_result = result.to_dict()
        if result.ok:
            self.patch_backup_dir_var.set(result.backup_dir)
            self.patch_last_touched_files = list(result.touched_files or [])
            if clear_approval_on_success:
                self.patch_approved_var.set(False)
        self._update_patch_apply_state()
        pipeline = self._patch_write_pipeline_plan(manifest, review_status="completed", apply_result=result.to_dict())
        self._patch_set_status(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
            + "\n\n---\n"
            + self._patch_pipeline_status(pipeline)
        )
        self._patch_record_event("patch_applied", result.to_dict())
        self._record_task_plan_patch_result(
            {
                "diff_found": bool(diff_text),
                "diff": diff_text,
                "direct_diff_fallback_used": True,
                "apply_ok": bool(result.ok),
                "apply_message": result.message,
                "patch_engine": {
                    "ok": True,
                    "candidate_count": 1,
                },
            }
        )
        self._update_patch_run_progress(
            {
                "stage": "apply",
                "status": "ok" if result.ok else "failed",
                "message": result.message,
            }
        )
        self._update_dashboard_state()
        return result

    @guard_bound_legacy_action
    def _patch_verify(self) -> dict[str, Any]:
        self._update_patch_run_progress(
            {"stage": "verify", "status": "running", "message": "Running verification command."}
        )
        workflow = self._patch_workflow()
        touched = getattr(self, "patch_last_touched_files", [])
        if not touched:
            diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
            if diff_text:
                try:
                    allowed = self._patch_prepare_allowed_targets()
                except ValueError:
                    allowed = []
                check_result = workflow.check_patch(diff_text, allowed_paths=allowed or None)
                touched = list(check_result.touched_files or [])
        result = workflow.verify(touched, self.patch_verify_command_var.get().strip())
        self.patch_last_verify_result = dict(result)
        self._patch_set_status(json.dumps(result, ensure_ascii=False, indent=2))
        self._patch_record_event("verified", result)
        apply_result = (
            getattr(self, "patch_last_apply_result", {})
            if isinstance(getattr(self, "patch_last_apply_result", {}), dict)
            else {}
        )
        self._record_task_plan_patch_result(
            {
                "diff_found": bool(self.patch_diff_text.get("1.0", tk.END).strip())
                if hasattr(self, "patch_diff_text")
                else True,
                "diff": self.patch_diff_text.get("1.0", tk.END).strip() if hasattr(self, "patch_diff_text") else "",
                "direct_diff_fallback_used": True,
                "apply_ok": apply_result.get("ok") if apply_result else None,
                "validation_ok": bool(result.get("ok")),
                "validation_message": result.get("message") or result.get("stderr") or result.get("stdout") or "",
                "patch_engine": {
                    "ok": True,
                    "candidate_count": 1,
                },
            }
        )
        pipeline = None
        manifest = getattr(self, "patch_last_manifest", None)
        if isinstance(manifest, dict):
            try:
                pipeline = self._patch_write_pipeline_plan(
                    manifest,
                    review_status="completed",
                    apply_result=getattr(self, "patch_last_apply_result", {}) or None,
                    verify_result=result,
                )
                self._patch_set_status(
                    json.dumps(result, ensure_ascii=False, indent=2)
                    + "\n\n---\n"
                    + self._patch_pipeline_status(pipeline)
                )
            except Exception as exc:
                self._log(f"Patch pipeline update after verify failed: {exc}")
        if not result.get("ok"):
            failure_text = self._patch_handle_verification_failure(
                result, touched, pipeline if isinstance(pipeline, dict) else None
            )
            if failure_text:
                self._patch_set_status(json.dumps(result, ensure_ascii=False, indent=2) + "\n\n---\n" + failure_text)
        self._update_patch_run_progress(
            {
                "stage": "complete" if result.get("ok") else "verify",
                "status": "ok" if result.get("ok") else "failed",
                "message": result.get("message") or result.get("stderr") or result.get("stdout") or "",
            }
        )
        return result

    def _patch_handle_verification_failure(
        self,
        verify_result: dict[str, Any],
        touched_files: Iterable[str],
        pipeline: dict[str, Any] | None = None,
    ) -> str:
        try:
            allowed = self._patch_prepare_allowed_targets()
        except ValueError:
            allowed = list(touched_files)
        requirement = self._patch_requirement_value()
        manifest = (
            getattr(self, "patch_last_manifest", {})
            if isinstance(getattr(self, "patch_last_manifest", {}), dict)
            else {}
        )
        work_order = dict(getattr(self, "patch_active_work_order", {}) or {})
        apply_result = dict(getattr(self, "patch_last_apply_result", {}) or {})
        try:
            session_id = self._patch_ensure_session(requirement=requirement, selected_paths=allowed)
            workflow = self._patch_workflow()
            failure_sample = workflow.build_verification_failure_sample(
                verify_result,
                touched_files=touched_files,
                requirement=requirement,
                work_order=self._active_patch_work_order_summary(),
                manifest=manifest,
                pipeline=pipeline or getattr(self, "patch_last_pipeline", {}),
                apply_result=apply_result,
            )
            failure_paths = workflow.write_verification_failure_sample(session_id, failure_sample)
            failure_sample["failure_files"] = failure_paths
            repair_work_order = self._patch_plan_store().build_repair_work_order_from_failure(
                original_work_order=work_order,
                failure_sample=failure_sample,
                editable_paths=allowed,
            )
            repair_paths = self._patch_plan_store().write_work_order(repair_work_order)
        except Exception as exc:
            self._log(f"Verification failure repair work order failed: {exc}")
            return f"Verification failed, but Phoenix could not create a repair work order: {exc}"
        self.patch_last_failure_sample = failure_sample
        self.patch_last_repair_work_order = repair_work_order
        self._patch_record_event(
            "verification_failure_repair_work_order_created",
            {
                "failure_files": failure_paths,
                "repair_work_order": repair_paths,
            },
        )
        lines = [
            "# Verification Failure Captured",
            "",
            f"Failure sample: {failure_paths.get('failure_path')}",
            f"Repair Work Order: {repair_paths.get('json_path')}",
            f"Latest Work Order: {repair_paths.get('latest_json_path')}",
            "",
            "Phoenix created a repair Work Order from the failed verification.",
            "Click `Generate Repair Diff` to ask the patch models for a minimal repair diff.",
        ]
        return "\n".join(lines)

    def _patch_generate_repair_diff(self) -> None:
        repair_work_order = dict(getattr(self, "patch_last_repair_work_order", {}) or {})
        if not repair_work_order:
            try:
                latest = self._patch_plan_store().read_latest_work_order()
            except Exception as exc:
                messagebox.showerror("Repair Work Order", f"No repair work order is available: {exc}")
                return
            if str(latest.get("source") or "") != "verification_failure_repair":
                messagebox.showerror("Repair Work Order", "Latest Work Order is not a verification repair work order.")
                return
            repair_work_order = latest
        try:
            inputs = self._patch_apply_work_order_inputs(repair_work_order)
        except Exception as exc:
            messagebox.showerror("Repair Work Order", str(exc))
            return
        self._patch_set_status(
            self._format_patch_work_order_loaded(repair_work_order, inputs)
            + "\n\nGenerating a repair diff from the verification failure..."
        )
        self._patch_generate_proposal()

    def _patch_apply_and_auto_verify(self) -> None:
        self._patch_apply_and_verify_pipeline(
            require_work_order=False,
            title="# Apply & Auto Verify",
        )

    def _patch_apply_and_verify_pipeline(self, require_work_order: bool, title: str) -> None:
        if require_work_order and not getattr(self, "patch_active_work_order", None):
            messagebox.showerror(
                "Missing Work Order", "Load or generate from a Patch Work Order before running this pipeline."
            )
            return
        apply_result = self._patch_apply(clear_approval_on_success=False)
        if not apply_result or not apply_result.ok:
            return
        verify_result = self._patch_verify()
        self.patch_approved_var.set(False)
        self._update_patch_apply_state()
        manifest = getattr(self, "patch_last_manifest", None)
        repair_note = ""
        if not verify_result.get("ok"):
            repair_order = getattr(self, "patch_last_repair_work_order", {}) or {}
            failure_sample = getattr(self, "patch_last_failure_sample", {}) or {}
            repair_note = (
                "\n\nRepair loop:\n"
                + f"- Failure sample: {(failure_sample.get('failure_files') or {}).get('failure_path', '')}\n"
                + f"- Repair Work Order: {repair_order.get('work_order_id', '')}\n"
                + "- Click `Generate Repair Diff` in advanced tools to request a minimal repair patch."
            )
        status_text = (
            title
            + "\n\nApply result:\n"
            + json.dumps(apply_result.to_dict(), ensure_ascii=False, indent=2)
            + "\n\nVerify result:\n"
            + json.dumps(verify_result, ensure_ascii=False, indent=2)
            + repair_note
        )
        if isinstance(manifest, dict):
            try:
                pipeline = self._patch_write_pipeline_plan(
                    manifest,
                    review_status="completed",
                    apply_result=apply_result.to_dict(),
                    verify_result=verify_result,
                )
                status_text += "\n\n---\n" + self._patch_pipeline_status(pipeline)
            except Exception as exc:
                self._log(f"Patch pipeline final update failed: {exc}")
        self._patch_set_status(status_text)

    def _patch_apply_verify_approved(self) -> None:
        self._patch_apply_and_verify_pipeline(
            require_work_order=True,
            title="# Apply + Verify Pipeline",
        )

    @guard_bound_legacy_action
    def _patch_rollback(self) -> None:
        backup_dir = self.patch_backup_dir_var.get().strip()
        if not backup_dir:
            messagebox.showerror("Missing backup", "No backup directory recorded for rollback.")
            return
        if not messagebox.askyesno("Rollback patch", "Restore files from the last patch backup?"):
            return
        result = self._patch_workflow().rollback(backup_dir)
        self._patch_set_status(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        self._patch_record_event("rollback", result.to_dict())
