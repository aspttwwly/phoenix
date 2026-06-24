from __future__ import annotations

import datetime as _dt
import json
import re
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Any

try:
    from ..phoenix_autopilot import (
        PhoenixAutopilot,
        default_autopilot_config_path,
        load_autopilot_config,
        save_autopilot_config,
    )
    from ..phoenix_patch_plan import PhoenixPatchPlanStore
    from ..phoenix_release import PhoenixReleasePreflight, format_release_preflight
    from ..phoenix_research import PhoenixResearchStore
    from ..phoenix_stage_plan import PhoenixStagePlanStore
except ImportError:
    try:
        from phoenix_autopilot import (
            PhoenixAutopilot,
            default_autopilot_config_path,
            load_autopilot_config,
            save_autopilot_config,
        )
        from phoenix_patch_plan import PhoenixPatchPlanStore
        from phoenix_release import PhoenixReleasePreflight, format_release_preflight
        from phoenix_research import PhoenixResearchStore
        from phoenix_stage_plan import PhoenixStagePlanStore
    except ImportError:  # pragma: no cover - stubs when running standalone.
        PhoenixAutopilot = None  # type: ignore[assignment,misc]
        default_autopilot_config_path = None  # type: ignore[assignment]
        load_autopilot_config = None  # type: ignore[assignment]
        save_autopilot_config = None  # type: ignore[assignment]
        PhoenixReleasePreflight = None  # type: ignore[assignment,misc]
        format_release_preflight = None  # type: ignore[assignment]
        PhoenixPatchPlanStore = None  # type: ignore[assignment,misc]
        PhoenixStagePlanStore = None  # type: ignore[assignment,misc]
        PhoenixResearchStore = None  # type: ignore[assignment,misc]

try:
    from .shared import format_semantic_gate_summary, semantic_gate_summary_from_patch_loop
except ImportError:
    try:
        from shared import format_semantic_gate_summary, semantic_gate_summary_from_patch_loop
    except ImportError:  # pragma: no cover

        def semantic_gate_summary_from_patch_loop(result: dict[str, Any]) -> dict[str, Any]:  # type: ignore[misc]
            return {}

        def format_semantic_gate_summary(summary: dict[str, Any]) -> str:  # type: ignore[misc]
            return str(summary)


class AutopilotMixin:
    """Mixin providing all Autopilot-tab methods for CommitteeApp."""

    # ------------------------------------------------------------------
    # Tab navigation
    # ------------------------------------------------------------------

    def _show_autopilot_tab(self) -> None:
        try:
            for idx in range(self.tabs.index("end")):
                if self.tabs.tab(idx, "text") == "Autopilot":
                    self.tabs.select(idx)
                    return
        except tk.TclError:
            return

    # ------------------------------------------------------------------
    # Build + config
    # ------------------------------------------------------------------

    def _build_autopilot_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Autopilot")
        self._remember_tab(
            tab,
            "Autopilot",
            "Run staged verification, provider checks, committee review, and DeepSeek acceptance records.",
        )

        shell = ttk.Frame(tab, style="Surface.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(shell, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        right = ttk.Frame(shell, padding=16, style="Panel.TFrame")
        right.pack(side=tk.LEFT, fill=tk.Y, padx=(14, 0))

        ttk.Label(left, text="Stage Plan Status", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(
            left,
            text="Phoenix reads this local plan layer to know the current objective, progress, blockers, and next action.",
            style="Muted.TLabel",
            wraplength=760,
        ).pack(anchor=tk.W, pady=(2, 8))
        self.stage_plan_status_text = tk.Text(left, height=9, wrap=tk.WORD)
        self.stage_plan_status_text.pack(fill=tk.X, pady=(0, 14))
        self._style_text(self.stage_plan_status_text)

        ttk.Label(left, text="Autopilot Controller", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(
            left,
            text="One cycle: provider health -> local verification -> committee review -> DeepSeek gate -> records.",
            style="Muted.TLabel",
        ).pack(anchor=tk.W, pady=(2, 12))

        self.autopilot_stage_var = tk.StringVar()
        self.autopilot_target_var = tk.StringVar()
        self.autopilot_max_cycles_var = tk.StringVar()
        self.autopilot_deepseek_key_file_var = tk.StringVar()
        self.autopilot_allow_remote_var = tk.BooleanVar()
        self.autopilot_require_deepseek_var = tk.BooleanVar()
        self.autopilot_allow_git_commit_var = tk.BooleanVar()
        self.autopilot_allow_git_tag_var = tk.BooleanVar()
        self.autopilot_git_paths_var = tk.StringVar()
        self.autopilot_git_commit_message_var = tk.StringVar()
        self.autopilot_git_tag_name_var = tk.StringVar()
        self.autopilot_patch_loop_enabled_var = tk.BooleanVar()
        self.autopilot_patch_loop_max_var = tk.StringVar()
        self.autopilot_patch_loop_allow_apply_var = tk.BooleanVar()
        self.autopilot_patch_loop_require_approval_var = tk.BooleanVar()
        self.autopilot_patch_loop_auto_repair_var = tk.BooleanVar()
        self.autopilot_patch_loop_repair_max_var = tk.StringVar()
        self.autopilot_patch_loop_semantic_review_var = tk.BooleanVar()
        self.autopilot_patch_loop_verify_var = tk.StringVar()
        self.autopilot_semantic_gate_verdict_var = tk.StringVar(value="NO REVIEW")
        self.autopilot_semantic_gate_apply_var = tk.StringVar(value="Apply blocked: Not evaluated")
        self.autopilot_semantic_gate_meta_var = tk.StringVar(value="Loop: none | Models: none")

        grid = ttk.Frame(left, style="Panel.TFrame")
        grid.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(grid, text="Active stage").grid(row=0, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_stage_var).grid(row=0, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Target version").grid(row=1, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_target_var).grid(row=1, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Max cycles per start").grid(row=2, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_max_cycles_var).grid(
            row=2, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        ttk.Label(grid, text="DeepSeek key file").grid(row=3, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_deepseek_key_file_var).grid(
            row=3, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        ttk.Label(grid, text="Git checkpoint paths").grid(row=4, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_git_paths_var).grid(
            row=4, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        ttk.Label(grid, text="Git commit message").grid(row=5, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_git_commit_message_var).grid(
            row=5, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        ttk.Label(grid, text="Git tag name").grid(row=6, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_git_tag_name_var).grid(
            row=6, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        ttk.Label(grid, text="Patch loop max").grid(row=7, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_patch_loop_max_var).grid(
            row=7, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        ttk.Label(grid, text="Patch verify command").grid(row=8, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_patch_loop_verify_var).grid(
            row=8, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        ttk.Label(grid, text="Repair attempts").grid(row=9, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_patch_loop_repair_max_var).grid(
            row=9, column=1, sticky=tk.EW, pady=4, padx=(8, 0)
        )
        grid.columnconfigure(1, weight=1)

        checks = ttk.Frame(left, style="Panel.TFrame")
        checks.pack(fill=tk.X, pady=(0, 12))
        ttk.Checkbutton(checks, text="Allow remote model calls", variable=self.autopilot_allow_remote_var).pack(
            side=tk.LEFT, padx=(0, 16)
        )
        ttk.Checkbutton(checks, text="Require DeepSeek gate", variable=self.autopilot_require_deepseek_var).pack(
            side=tk.LEFT, padx=(0, 16)
        )
        ttk.Checkbutton(checks, text="Allow git commit", variable=self.autopilot_allow_git_commit_var).pack(
            side=tk.LEFT, padx=(0, 16)
        )
        ttk.Checkbutton(checks, text="Allow git tag", variable=self.autopilot_allow_git_tag_var).pack(side=tk.LEFT)
        patch_checks = ttk.Frame(left, style="Panel.TFrame")
        patch_checks.pack(fill=tk.X, pady=(0, 12))
        ttk.Checkbutton(patch_checks, text="Patch loop enabled", variable=self.autopilot_patch_loop_enabled_var).pack(
            side=tk.LEFT, padx=(0, 16)
        )
        ttk.Checkbutton(
            patch_checks, text="Allow controlled apply", variable=self.autopilot_patch_loop_allow_apply_var
        ).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(
            patch_checks, text="Require patch approval", variable=self.autopilot_patch_loop_require_approval_var
        ).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(
            patch_checks, text="Auto repair after verify fail", variable=self.autopilot_patch_loop_auto_repair_var
        ).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(
            patch_checks, text="Require semantic review", variable=self.autopilot_patch_loop_semantic_review_var
        ).pack(side=tk.LEFT)

        semantic_panel = tk.Frame(
            left,
            bg=self.colors["panel_2"],
            highlightthickness=1,
            highlightbackground=self.colors["line"],
        )
        semantic_panel.pack(fill=tk.X, pady=(0, 12))
        semantic_header = tk.Frame(semantic_panel, bg=self.colors["panel_2"])
        semantic_header.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(
            semantic_header,
            text="Semantic Gate",
            bg=self.colors["panel_2"],
            fg=self.colors["text"],
            font=("Segoe UI Semibold", 12),
        ).pack(side=tk.LEFT)
        ttk.Button(semantic_header, text="Open Evidence", command=self._open_latest_semantic_gate_evidence).pack(
            side=tk.RIGHT
        )

        semantic_metrics = tk.Frame(semantic_panel, bg=self.colors["panel_2"])
        semantic_metrics.pack(fill=tk.X, padx=12, pady=(0, 6))
        self.autopilot_semantic_gate_verdict_label = tk.Label(
            semantic_metrics,
            textvariable=self.autopilot_semantic_gate_verdict_var,
            bg=self.colors["panel_2"],
            fg=self.colors["muted"],
            font=("Segoe UI Semibold", 18),
            width=16,
            anchor=tk.W,
        )
        self.autopilot_semantic_gate_verdict_label.pack(side=tk.LEFT)
        self.autopilot_semantic_gate_apply_label = tk.Label(
            semantic_metrics,
            textvariable=self.autopilot_semantic_gate_apply_var,
            bg=self.colors["panel_2"],
            fg=self.colors["muted"],
            font=("Segoe UI Semibold", 10),
            anchor=tk.W,
        )
        self.autopilot_semantic_gate_apply_label.pack(side=tk.LEFT, padx=(10, 0))
        tk.Label(
            semantic_panel,
            textvariable=self.autopilot_semantic_gate_meta_var,
            bg=self.colors["panel_2"],
            fg=self.colors["muted"],
            anchor=tk.W,
            justify=tk.LEFT,
        ).pack(fill=tk.X, padx=12, pady=(0, 6))
        self.autopilot_semantic_gate_text = tk.Text(semantic_panel, height=6, wrap=tk.WORD)
        self.autopilot_semantic_gate_text.pack(fill=tk.X, padx=12, pady=(0, 12))
        self._style_text(self.autopilot_semantic_gate_text)

        ttk.Label(left, text="Autopilot Status").pack(anchor=tk.W)
        self.autopilot_status_text = tk.Text(left, height=14, wrap=tk.WORD)
        self.autopilot_status_text.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self._style_text(self.autopilot_status_text)

        ttk.Label(right, text="Committee Models", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(
            right,
            text="Leave empty for auto: DeepSeek first, then local reviewers.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor=tk.W, pady=(2, 8))
        self.autopilot_models_list = tk.Listbox(
            right, width=38, height=12, selectmode=tk.MULTIPLE, exportselection=False
        )
        self.autopilot_models_list.pack(fill=tk.X)
        self._style_listbox(self.autopilot_models_list)

        ttk.Label(right, text="Controls", style="Section.TLabel").pack(anchor=tk.W, pady=(18, 4))
        ttk.Button(
            right, text="Run One Autopilot Cycle", command=self._run_autopilot_cycle, style="Accent.TButton"
        ).pack(fill=tk.X, pady=(6, 0))
        ttk.Button(right, text="Create Patch Work Order", command=self._create_patch_work_order).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Create Work Order Queue", command=self._create_work_order_queue).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Run Work Order Queue", command=self._run_work_order_queue).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Resume Work Order Queue", command=self._resume_work_order_queue).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Retry Blocked Queue Task", command=self._retry_work_order_queue_task).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Skip Blocked Queue Task", command=self._skip_work_order_queue_task).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Generate Queue Dossier", command=self._generate_work_order_queue_dossier).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Run Patch/Repair Loop", command=self._run_autopilot_patch_loop).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Start Loop", command=lambda: self._run_autopilot_loop(resume=False)).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Stop Loop", command=self._stop_autopilot_loop).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Resume Loop", command=lambda: self._run_autopilot_loop(resume=True)).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Set DeepSeek Runtime Key", command=self._set_deepseek_runtime_key).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Test DeepSeek Gate", command=self._test_deepseek_gate).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Release Preflight", command=self._preview_release_preflight).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Generate Acceptance Dossier", command=self._generate_autonomy_acceptance_dossier).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Commit Candidate", command=self._commit_release_candidate).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Run Release Gate", command=self._run_release_gate, style="Accent.TButton").pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Preview Git Checkpoint", command=self._preview_autopilot_checkpoint).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Save Autopilot Settings", command=self._save_autopilot_settings).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Reload Autopilot Settings", command=self._load_autopilot_fields).pack(
            fill=tk.X, pady=(8, 0)
        )
        ttk.Button(right, text="Open Latest Records", command=self._open_latest_autopilot_records).pack(
            fill=tk.X, pady=(8, 0)
        )

        self.autopilot_record_var = tk.StringVar(value=f"Config: {self.autopilot_config_path}")
        ttk.Label(right, textvariable=self.autopilot_record_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W, pady=(14, 0)
        )
        self._load_autopilot_fields()
        self._refresh_semantic_gate_panel()
        self._replace_text(
            self.autopilot_status_text,
            "Ready.\n\nAutopilot will run one controlled cycle and write records under docs/autopilot, docs/verification, and docs/committee_reviews.",
        )

    def _load_autopilot_fields(self) -> None:
        if not hasattr(self, "autopilot_stage_var"):
            return
        self.autopilot_config = load_autopilot_config(self.autopilot_config_path)
        self.autopilot_stage_var.set(str(self.autopilot_config.get("active_stage") or "v0.4"))
        self.autopilot_target_var.set(str(self.autopilot_config.get("target_version") or "v1.0"))
        self.autopilot_max_cycles_var.set(str(self.autopilot_config.get("max_cycles_per_start") or 1))
        self.autopilot_deepseek_key_file_var.set(
            str(self.autopilot_config.get("deepseek_key_file") or "deepseek_api_key.txt")
        )
        self.autopilot_allow_remote_var.set(bool(self.autopilot_config.get("allow_remote_calls", True)))
        self.autopilot_require_deepseek_var.set(bool(self.autopilot_config.get("require_deepseek", True)))
        self.autopilot_allow_git_commit_var.set(bool(self.autopilot_config.get("allow_git_commit", False)))
        self.autopilot_allow_git_tag_var.set(bool(self.autopilot_config.get("allow_git_tag", False)))
        self.autopilot_patch_loop_enabled_var.set(bool(self.autopilot_config.get("patch_loop_enabled", False)))
        self.autopilot_patch_loop_max_var.set(str(self.autopilot_config.get("patch_loop_max_iterations") or 1))
        self.autopilot_patch_loop_allow_apply_var.set(bool(self.autopilot_config.get("patch_loop_allow_apply", False)))
        self.autopilot_patch_loop_require_approval_var.set(
            bool(self.autopilot_config.get("patch_loop_require_approval", True))
        )
        self.autopilot_patch_loop_auto_repair_var.set(bool(self.autopilot_config.get("patch_loop_auto_repair", True)))
        self.autopilot_patch_loop_repair_max_var.set(
            str(self.autopilot_config.get("patch_loop_max_repair_attempts") or 1)
        )
        self.autopilot_patch_loop_semantic_review_var.set(
            bool(self.autopilot_config.get("patch_loop_semantic_review_required", True))
        )
        self.autopilot_patch_loop_verify_var.set(str(self.autopilot_config.get("patch_loop_verify_command") or ""))
        checkpoint_paths = self.autopilot_config.get("git_checkpoint_paths") or []
        if isinstance(checkpoint_paths, str):
            self.autopilot_git_paths_var.set(checkpoint_paths)
        else:
            self.autopilot_git_paths_var.set(", ".join(str(item) for item in checkpoint_paths))
        self.autopilot_git_commit_message_var.set(
            str(self.autopilot_config.get("git_commit_message") or "chore: phoenix autopilot checkpoint")
        )
        self.autopilot_git_tag_name_var.set(str(self.autopilot_config.get("git_tag_name") or ""))
        self._refresh_autopilot_models()
        if hasattr(self, "autopilot_record_var"):
            self.autopilot_record_var.set(f"Config: {self.autopilot_config_path}")
        self._refresh_stage_plan_ui()
        if hasattr(self, "autopilot_status_text"):
            stamp = _dt.datetime.now().strftime("%H:%M:%S")
            self._replace_text(self.autopilot_status_text, f"Autopilot settings reloaded at {stamp}.")
        if hasattr(self, "autopilot_semantic_gate_text"):
            self._refresh_semantic_gate_panel()

    def _save_autopilot_settings(self) -> bool:
        try:
            max_cycles = self._positive_int_from_setting(self.autopilot_max_cycles_var, "Max cycles per start")
            patch_loop_max = self._positive_int_from_setting(self.autopilot_patch_loop_max_var, "Patch loop max")
            repair_attempts = self._positive_int_from_setting(
                self.autopilot_patch_loop_repair_max_var, "Repair attempts"
            )
        except ValueError as exc:
            messagebox.showerror("Invalid autopilot settings", str(exc))
            return False
        config = dict(self.autopilot_config)
        config["active_stage"] = self.autopilot_stage_var.get().strip() or "v0.4"
        config["target_version"] = self.autopilot_target_var.get().strip() or "v1.0"
        config["max_cycles_per_start"] = max_cycles
        config["deepseek_key_file"] = self.autopilot_deepseek_key_file_var.get().strip() or "deepseek_api_key.txt"
        config["allow_remote_calls"] = bool(self.autopilot_allow_remote_var.get())
        config["require_deepseek"] = bool(self.autopilot_require_deepseek_var.get())
        config["allow_git_commit"] = bool(self.autopilot_allow_git_commit_var.get())
        config["allow_git_tag"] = bool(self.autopilot_allow_git_tag_var.get())
        config["patch_loop_enabled"] = bool(self.autopilot_patch_loop_enabled_var.get())
        config["patch_loop_max_iterations"] = min(max(patch_loop_max, 1), 5)
        config["patch_loop_allow_apply"] = bool(self.autopilot_patch_loop_allow_apply_var.get())
        config["patch_loop_require_approval"] = bool(self.autopilot_patch_loop_require_approval_var.get())
        config["patch_loop_auto_repair"] = bool(self.autopilot_patch_loop_auto_repair_var.get())
        config["patch_loop_max_repair_attempts"] = min(max(repair_attempts, 1), 4)
        config["patch_loop_semantic_review_required"] = bool(self.autopilot_patch_loop_semantic_review_var.get())
        config["patch_loop_verify_command"] = self.autopilot_patch_loop_verify_var.get().strip()
        config["git_checkpoint_paths"] = self._split_setting_list(self.autopilot_git_paths_var.get())
        config["git_commit_message"] = (
            self.autopilot_git_commit_message_var.get().strip() or "chore: phoenix autopilot checkpoint"
        )
        config["git_tag_name"] = self.autopilot_git_tag_name_var.get().strip()
        if config["git_tag_name"]:
            config["git_tag_message"] = f"Phoenix {config['git_tag_name']} acceptance checkpoint"
        config["models"] = self._autopilot_selected_models()
        save_autopilot_config(config, self.autopilot_config_path)
        self.autopilot_config = load_autopilot_config(self.autopilot_config_path)
        self._refresh_stage_plan_ui()
        stamp = _dt.datetime.now().strftime("%H:%M:%S")
        self._replace_text(
            self.autopilot_status_text,
            f"Autopilot settings saved at {stamp}.\n\n"
            f"Stage: {config['active_stage']}\n"
            f"Target: {config['target_version']}\n"
            f"DeepSeek key file: {config['deepseek_key_file']}\n"
            f"Require DeepSeek: {config['require_deepseek']}\n"
            f"Allow remote calls: {config['allow_remote_calls']}\n"
            f"Allow git commit: {config['allow_git_commit']} ({', '.join(config['git_checkpoint_paths']) or 'no paths'})\n"
            f"Allow git tag: {config['allow_git_tag']} ({config['git_tag_name'] or 'no tag'})\n"
            f"Patch loop: enabled={config['patch_loop_enabled']}; max={config['patch_loop_max_iterations']}; "
            f"allow_apply={config['patch_loop_allow_apply']}; require_approval={config['patch_loop_require_approval']}; "
            f"auto_repair={config['patch_loop_auto_repair']}; repair_attempts={config['patch_loop_max_repair_attempts']}; "
            f"semantic_review={config['patch_loop_semantic_review_required']}\n"
            f"Models: {', '.join(config['models']) or 'auto'}",
        )
        self._log(f"Saved autopilot settings: {self.autopilot_config_path}")
        return True

    def _autopilot_selected_models(self) -> list[str]:
        if not hasattr(self, "autopilot_models_list"):
            return []
        return [self.autopilot_models_list.get(idx) for idx in self.autopilot_models_list.curselection()]

    # ------------------------------------------------------------------
    # Stage plans
    # ------------------------------------------------------------------

    def _stage_plan_id_from_config(self) -> str:
        configured = str(self.autopilot_config.get("stage_plan_id") or "").strip()
        if configured:
            return configured
        target = str(self.autopilot_config.get("target_version") or "v1.0").strip() or "v1.0"
        return f"{target}-autonomous-rd-loop"

    def _load_stage_plan_snapshot(self) -> dict[str, Any]:
        plan_id = self._stage_plan_id_from_config()
        try:
            state = self.stage_plan_store.current_state(plan_id)
            plan = self.stage_plan_store.load_plan(plan_id)
            progress = self.stage_plan_store.read_records(plan_id, "progress")
            blockers = self.stage_plan_store.read_records(plan_id, "blockers")
            return {
                "ok": True,
                "plan_id": plan_id,
                "state": state,
                "plan": plan,
                "progress": progress,
                "blockers": blockers,
                "error": "",
            }
        except FileNotFoundError:
            return {
                "ok": False,
                "plan_id": plan_id,
                "state": {},
                "plan": {},
                "progress": [],
                "blockers": [],
                "error": "No stage plan yet.",
            }
        except Exception as exc:
            return {
                "ok": False,
                "plan_id": plan_id,
                "state": {},
                "plan": {},
                "progress": [],
                "blockers": [],
                "error": f"Stage plan could not be read: {exc}",
            }

    def _latest_stage_plan_gate(self, progress: list[dict[str, Any]]) -> dict[str, Any] | None:
        for record in reversed(progress):
            if record.get("event_type") == "autopilot_cycle":
                return record
        return None

    def _latest_stage_plan_work_order(self, progress: list[dict[str, Any]]) -> dict[str, Any] | None:
        for record in reversed(progress):
            if record.get("event_type") == "patch_work_order_created":
                return record
        return None

    def _stage_plan_readiness(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        progress = snapshot.get("progress") or []
        state = snapshot.get("state") or {}
        active_stage = state.get("active_stage") or {}
        latest_gate = self._latest_stage_plan_gate(progress)
        latest_work_order = self._latest_stage_plan_work_order(progress)
        latest_details = latest_gate.get("details") if isinstance(latest_gate, dict) else {}
        latest_details = latest_details if isinstance(latest_details, dict) else {}
        verification_passed = latest_details.get("verification_passed")
        verification_total = latest_details.get("verification_total")
        verification_ok = verification_total not in (None, 0, "0") and verification_passed == verification_total
        deepseek_gate_ok = bool(
            latest_details.get("deepseek_ok") and latest_details.get("committee_ok") and verification_ok
        )
        ui_visible = hasattr(self, "stage_plan_status_text") and hasattr(self, "home_stage_plan_value_var")
        loop_controls = hasattr(PhoenixAutopilot, "run_loop") and hasattr(PhoenixAutopilot, "request_stop")
        git_checkpoint_controls = hasattr(PhoenixAutopilot, "_git_checkpoint") and hasattr(
            PhoenixAutopilot, "_safe_git_checkpoint_path"
        )
        git_checkpoint_preview = hasattr(PhoenixAutopilot, "preview_git_checkpoint")
        items = [
            {
                "name": "Stage-plan records",
                "status": "Done" if snapshot.get("ok") and active_stage else "Missing",
                "note": "Local objective, active stage, and blocker state are readable."
                if snapshot.get("ok")
                else snapshot.get("error", ""),
            },
            {
                "name": "Autopilot evidence",
                "status": "Partial" if progress else "Missing",
                "note": "One-cycle gate evidence exists; full implementation loop is still pending."
                if progress
                else "No Autopilot progress event has been recorded.",
            },
            {
                "name": "DeepSeek gate",
                "status": "Done"
                if deepseek_gate_ok
                else ("Partial" if latest_details.get("deepseek_ok") else "Missing"),
                "note": "Latest gate passed with DeepSeek and local verification."
                if deepseek_gate_ok
                else "No passing DeepSeek acceptance gate found in the stage plan.",
            },
            {
                "name": "UI visibility",
                "status": "Done" if ui_visible else "Missing",
                "note": "Home and Autopilot show objective, progress, next action, and blockers."
                if ui_visible
                else "Stage-plan state is not visible in the UI.",
            },
            {
                "name": "Rollback/git checkpoint",
                "status": "Done"
                if git_checkpoint_controls and git_checkpoint_preview
                else ("Partial" if git_checkpoint_controls else "Missing"),
                "note": "Commit/tag controls and a no-write preview are available."
                if git_checkpoint_preview
                else (
                    "Phoenix-controlled commit/tag controls exist; preview UX is still pending."
                    if git_checkpoint_controls
                    else "Final tag and Phoenix-controlled checkpoint flow are not implemented in the UI yet."
                ),
            },
            {
                "name": "Stop/resume loop",
                "status": "Done"
                if loop_controls and hasattr(PhoenixAutopilot, "load_loop_state")
                else ("Partial" if loop_controls else "Missing"),
                "note": "Loop state plus Start/Stop/Resume controls are implemented; pressure testing remains a release practice."
                if loop_controls
                else "Autopilot is still a single-cycle controller; scheduled stop/resume is pending.",
            },
            {
                "name": "Patch work order",
                "status": "Done"
                if latest_work_order
                else ("Partial" if hasattr(PhoenixAutopilot, "create_patch_work_order") else "Missing"),
                "note": "Latest stage-plan work order is recorded."
                if latest_work_order
                else "Phoenix can create a local Patch Lab work order; click Create Patch Work Order to record one.",
            },
        ]
        score_map = {"Done": 1.0, "Partial": 0.5, "Missing": 0.0}
        score = sum(score_map.get(item["status"], 0.0) for item in items)
        total = len(items)
        percent = int(round((score / total) * 100)) if total else 0
        return {
            "items": items,
            "score": score,
            "total": total,
            "percent": percent,
            "latest_gate": latest_gate,
            "latest_work_order": latest_work_order,
        }

    def _format_stage_plan_status(self, snapshot: dict[str, Any], readiness: dict[str, Any]) -> str:
        if not snapshot.get("ok"):
            return (
                f"Plan: {snapshot.get('plan_id')}\n"
                f"Status: {snapshot.get('error') or 'Unavailable'}\n\n"
                "Phoenix will not create or modify a stage plan during UI refresh."
            )
        state = snapshot.get("state") or {}
        plan = snapshot.get("plan") or {}
        active_stage = state.get("active_stage") or {}
        open_blockers = state.get("open_blockers") or []
        latest_gate = readiness.get("latest_gate") or {}
        latest_details = latest_gate.get("details") if isinstance(latest_gate, dict) else {}
        latest_details = latest_details if isinstance(latest_details, dict) else {}
        latest_gate_line = "Latest gate: no Autopilot gate recorded."
        if latest_gate:
            latest_gate_line = (
                f"Latest gate: {latest_details.get('cycle_id') or latest_gate.get('summary', '(unknown)')} | "
                f"verification {latest_details.get('verification_passed', '?')}/{latest_details.get('verification_total', '?')} | "
                f"DeepSeek OK: {latest_details.get('deepseek_ok')} | committee OK: {latest_details.get('committee_ok')}"
            )
        latest_work_order = readiness.get("latest_work_order") or {}
        latest_work_order_line = "Latest patch work order: none recorded."
        if latest_work_order:
            details = latest_work_order.get("details") if isinstance(latest_work_order, dict) else {}
            details = details if isinstance(details, dict) else {}
            latest_work_order_line = (
                f"Latest patch work order: {details.get('work_order_id') or latest_work_order.get('summary')} | "
                f"editable paths {details.get('editable_path_count', '?')}"
            )
        lines = [
            f"Plan: {state.get('title')} ({state.get('plan_id')})",
            f"Objective: {plan.get('objective') or '(no objective recorded)'}",
            f"Current stage: {active_stage.get('title', '(none)')} [{active_stage.get('status', 'unknown')}]",
            f"Readiness: {readiness.get('percent')}% ({readiness.get('score')}/{readiness.get('total')})",
            f"Progress records: {state.get('progress_count', 0)} | Open blockers: {len(open_blockers)}",
            f"Next action: {state.get('next_action')}",
            latest_gate_line,
            latest_work_order_line,
            "",
            "Readiness checklist:",
        ]
        for item in readiness.get("items") or []:
            lines.append(f"- [{item.get('status')}] {item.get('name')}: {item.get('note')}")
        return "\n".join(lines)

    def _refresh_stage_plan_ui(self) -> None:
        snapshot = self._load_stage_plan_snapshot()
        readiness = self._stage_plan_readiness(snapshot)
        if hasattr(self, "stage_plan_status_text"):
            self._replace_text(self.stage_plan_status_text, self._format_stage_plan_status(snapshot, readiness))
        if not hasattr(self, "home_stage_plan_value_var"):
            return
        if not snapshot.get("ok"):
            self.home_stage_plan_value_var.set("No stage plan yet")
            self.home_stage_plan_detail_var.set(f"{snapshot.get('plan_id')}: {snapshot.get('error')}")
            return
        state = snapshot.get("state") or {}
        active_stage = state.get("active_stage") or {}
        open_blockers = state.get("open_blockers") or []
        target = str(
            (snapshot.get("plan") or {}).get("target_version") or self.autopilot_config.get("target_version") or "v1.0"
        )
        self.home_stage_plan_value_var.set(f"{target} readiness {readiness.get('percent')}%")
        self.home_stage_plan_detail_var.set(
            f"{active_stage.get('title', 'No active stage')} is {active_stage.get('status', 'unknown')}; "
            f"blockers {len(open_blockers)}; next: {state.get('next_action')}"
        )

    # ------------------------------------------------------------------
    # Semantic gate
    # ------------------------------------------------------------------

    def _latest_patch_loop_result(self) -> dict[str, Any]:
        path = Path(__file__).resolve().parent / "patch_sessions" / "autopilot_loops" / "latest.json"
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            return {
                "schema": "phoenix_autopilot_patch_loop_v1",
                "status": "unreadable",
                "next_action": f"Latest patch-loop record could not be read: {exc}",
                "iterations": [],
            }
        return data if isinstance(data, dict) else {}

    def _refresh_semantic_gate_panel(self, result: dict[str, Any] | None = None) -> None:
        if not hasattr(self, "autopilot_semantic_gate_text"):
            return
        loop_result: dict[str, Any]
        if isinstance(result, dict) and result.get("schema") == "phoenix_autopilot_patch_loop_v1":
            loop_result = result
        else:
            loop_result = self._latest_patch_loop_result()
        summary = semantic_gate_summary_from_patch_loop(loop_result)
        self.autopilot_semantic_gate_summary = summary

        verdict = str(summary.get("verdict") or "NO REVIEW")
        apply_text = str(summary.get("apply_blocked_text") or "Not evaluated")
        models = ", ".join(summary.get("models") or []) or "none"
        loop_id = str(summary.get("loop_id") or "none")
        iteration = str(summary.get("iteration") or "none")

        self.autopilot_semantic_gate_verdict_var.set(verdict)
        self.autopilot_semantic_gate_apply_var.set(f"Apply blocked: {apply_text}")
        self.autopilot_semantic_gate_meta_var.set(f"Loop: {loop_id} | Iteration: {iteration} | Models: {models}")
        self._replace_text(self.autopilot_semantic_gate_text, format_semantic_gate_summary(summary))

        verdict_color = self.colors["muted"]
        apply_color = self.colors["muted"]
        if summary.get("apply_blocked") is True:
            verdict_color = self.colors["danger"]
            apply_color = self.colors["danger"]
        elif verdict == "APPROVE" and summary.get("apply_blocked") is False:
            verdict_color = self.colors["ok"]
            apply_color = self.colors["ok"]
        elif verdict in {"BLOCK", "NEEDS_CHANGES", "NO_VERDICT"}:
            verdict_color = self.colors["warn"]
            apply_color = self.colors["warn"]
        self.autopilot_semantic_gate_verdict_label.configure(fg=verdict_color)
        self.autopilot_semantic_gate_apply_label.configure(fg=apply_color)

    def _open_latest_semantic_gate_evidence(self) -> None:
        if not hasattr(self, "autopilot_semantic_gate_summary"):
            self._refresh_semantic_gate_panel()
        summary = getattr(self, "autopilot_semantic_gate_summary", {})
        evidence = summary.get("evidence_files") or []
        preferred = ""
        for item in evidence:
            if item.get("label") == "summary_path":
                preferred = str(item.get("path") or "")
                break
        if not preferred and evidence:
            preferred = str(evidence[0].get("path") or "")
        if not preferred:
            if hasattr(self, "autopilot_status_text"):
                self._replace_text(self.autopilot_status_text, format_semantic_gate_summary(summary))
            return
        path = Path(preferred)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            messagebox.showerror("Open semantic evidence failed", str(exc))
            return
        if hasattr(self, "autopilot_status_text"):
            self._replace_text(self.autopilot_status_text, f"Semantic Gate evidence: {path}\n\n{text}")
        self._log(f"Loaded Semantic Gate evidence: {path}")

    # ------------------------------------------------------------------
    # Release engineering
    # ------------------------------------------------------------------

    def _preview_autopilot_checkpoint(self) -> None:
        if not self._save_autopilot_settings():
            return
        try:
            preview = self._autopilot_runner().preview_git_checkpoint()
        except Exception as exc:
            messagebox.showerror("Git checkpoint preview failed", str(exc))
            return
        self._replace_text(self.autopilot_status_text, self._format_git_checkpoint_preview(preview))

    def _format_git_checkpoint_preview(self, preview: dict[str, Any]) -> str:
        lines = [
            "# Git Checkpoint Preview",
            "",
            f"Status: {preview.get('status')}",
            f"Commit requested: {preview.get('commit_requested')}",
            f"Tag requested: {preview.get('tag_requested')}",
            f"Decision assumed: {preview.get('decision_status')}",
            "",
            "Safe paths:",
        ]
        paths = preview.get("paths") or []
        if paths:
            lines.extend(f"- {item}" for item in paths)
        else:
            lines.append("- (none)")
        lines.append("")
        lines.append("Changed paths under safe paths:")
        changed = preview.get("changed_paths") or []
        if changed:
            lines.extend(f"- {item}" for item in changed)
        else:
            lines.append("- (none)")
        rejected = preview.get("rejected_paths") or []
        if rejected:
            lines.extend(["", "Rejected paths:"])
            for item in rejected:
                lines.append(f"- {item.get('path')}: {item.get('error')}")
        if preview.get("tag"):
            lines.extend(["", f"Tag: {preview.get('tag')}"])
        if preview.get("details"):
            lines.extend(["", "Details:"])
            lines.extend(f"- {item}" for item in preview.get("details") or [])
        if preview.get("error"):
            lines.extend(["", f"Error: {preview.get('error')}"])
        return "\n".join(lines).rstrip()

    def _release_preflight_result(self, version: str) -> dict[str, Any]:
        root = Path(__file__).resolve().parent
        return PhoenixReleasePreflight(root).evaluate(version)

    def _preview_release_preflight(self) -> None:
        if not self._save_autopilot_settings():
            return
        version = self.autopilot_target_var.get().strip() or str(self.autopilot_config.get("target_version") or "")
        if not version.startswith("v"):
            messagebox.showerror("Invalid target version", "Target version must look like v1.x.")
            return
        try:
            result = self._release_preflight_result(version)
        except Exception as exc:
            messagebox.showerror("Release preflight failed", str(exc))
            return
        self._replace_text(self.autopilot_status_text, format_release_preflight(result))

    def _previous_minor_version(self, version: str) -> str:
        match = re.match(r"^v(\d+)\.(\d+)$", str(version or "").strip())
        if not match:
            return ""
        major = int(match.group(1))
        minor = int(match.group(2))
        if minor <= 0:
            return ""
        return f"v{major}.{minor - 1}"

    def _generate_autonomy_acceptance_dossier(self) -> None:
        if not self._save_autopilot_settings():
            return
        version = self.autopilot_target_var.get().strip() or str(self.autopilot_config.get("target_version") or "")
        if not version.startswith("v"):
            messagebox.showerror("Invalid target version", "Target version must look like v1.x.")
            return
        baseline = self._previous_minor_version(version)

        def work() -> dict[str, Any]:
            return self._autopilot_runner().generate_autonomy_acceptance_dossier(baseline_version=baseline)

        self._replace_text(
            self.autopilot_status_text,
            f"Generating autonomy acceptance dossier for {version}...\n\n"
            "Phoenix will summarize the scoped closure capabilities, release evidence, tag state, and remaining blockers.",
        )
        self._run_background(
            "Autonomy acceptance dossier",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_acceptance_dossier,
        )

    def _commit_release_candidate(self) -> None:
        if not self._save_autopilot_settings():
            return
        version = self.autopilot_target_var.get().strip() or str(self.autopilot_config.get("target_version") or "")
        if not version.startswith("v"):
            messagebox.showerror("Invalid target version", "Target version must look like v1.x.")
            return
        root = Path(__file__).resolve().parent
        script = root / "candidate_commit.py"
        if not script.exists():
            messagebox.showerror("Candidate commit missing", f"Candidate commit runner was not found:\n{script}")
            return

        def work() -> dict[str, Any]:
            completed = subprocess.run(
                [sys.executable, str(script), version],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=1800,
                check=False,
            )
            return {
                "text": self._format_candidate_commit_result(version, completed),
                "returncode": completed.returncode,
                "stdout": completed.stdout,
                "stderr": completed.stderr,
                "version": version,
            }

        self._replace_text(
            self.autopilot_status_text,
            f"Candidate commit for {version} is running...\n\n"
            "Phoenix will run local verification and commit only release-relevant candidate files.",
        )
        self._run_background(
            "Candidate commit",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_candidate_commit,
        )

    def _format_candidate_commit_result(self, version: str, completed: subprocess.CompletedProcess[str]) -> str:
        lines = [
            "# Phoenix Candidate Commit",
            "",
            f"Version: {version}",
            f"Command: {sys.executable} candidate_commit.py {version}",
            f"Return code: {completed.returncode}",
            "",
            "STDOUT:",
            completed.stdout.strip() or "(empty)",
        ]
        if completed.stderr.strip():
            lines.extend(["", "STDERR:", completed.stderr.strip()])
        if completed.returncode == 0:
            lines.extend(["", "Result: candidate implementation committed. Run Release Preflight next."])
        else:
            lines.extend(["", "Result: candidate commit failed or was blocked. Resolve the listed blockers."])
        return "\n".join(lines).rstrip()

    def _after_candidate_commit(self, result: Any) -> None:
        self._refresh_report_index()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_stage_plan_ui()
        if isinstance(result, dict):
            version = str(result.get("version") or "")
            if result.get("returncode") == 0 and version:
                self._log(f"Candidate commit completed for {version}.")

    def _run_release_gate(self) -> None:
        if not self._save_autopilot_settings():
            return
        version = self.autopilot_target_var.get().strip() or str(self.autopilot_config.get("target_version") or "")
        if not version.startswith("v"):
            messagebox.showerror("Invalid target version", "Target version must look like v1.x.")
            return
        try:
            preflight = self._release_preflight_result(version)
        except Exception as exc:
            messagebox.showerror("Release preflight failed", str(exc))
            return
        if not preflight.get("ok"):
            self._replace_text(self.autopilot_status_text, format_release_preflight(preflight))
            messagebox.showerror("Release gate blocked", "Release preflight found blockers. See Autopilot Status.")
            return
        root = Path(__file__).resolve().parent
        script = root / "release_gate.py"
        if not script.exists():
            messagebox.showerror("Release gate missing", f"Release gate runner was not found:\n{script}")
            return

        def work() -> dict[str, Any]:
            completed = subprocess.run(
                [sys.executable, str(script), version],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=1800,
                check=False,
            )
            return {
                "text": self._format_release_gate_result(version, completed),
                "returncode": completed.returncode,
                "stdout": completed.stdout,
                "stderr": completed.stderr,
                "version": version,
            }

        self._replace_text(
            self.autopilot_status_text,
            f"Release gate for {version} is running...\n\n"
            "This makes a live DeepSeek call. If it passes, Phoenix will promote release docs, commit, and tag the version.",
        )
        self._run_background(
            "Release gate",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_release_gate,
        )

    def _format_release_gate_result(self, version: str, completed: subprocess.CompletedProcess[str]) -> str:
        lines = [
            "# Phoenix Release Gate",
            "",
            f"Version: {version}",
            f"Command: {sys.executable} release_gate.py {version}",
            f"Return code: {completed.returncode}",
            "",
            "STDOUT:",
            completed.stdout.strip() or "(empty)",
        ]
        if completed.stderr.strip():
            lines.extend(["", "STDERR:", completed.stderr.strip()])
        if completed.returncode == 0:
            lines.extend(["", "Result: release gate passed. Commit and tag should now exist."])
        else:
            lines.extend(
                ["", "Result: release gate failed. No official release tag should have been created by this run."]
            )
        return "\n".join(lines).rstrip()

    def _after_release_gate(self, result: Any) -> None:
        self._refresh_report_index()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_stage_plan_ui()
        if isinstance(result, dict):
            version = str(result.get("version") or "")
            if result.get("returncode") == 0 and version:
                self._log(f"Release gate passed for {version}.")

    def _after_acceptance_dossier(self, result: Any) -> None:
        self._refresh_report_index()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_stage_plan_ui()
        if isinstance(result, dict):
            paths = result.get("paths") or {}
            if paths.get("summary_path"):
                self._log(f"Acceptance dossier generated: {paths.get('summary_path')}")

    # ------------------------------------------------------------------
    # DeepSeek integration
    # ------------------------------------------------------------------

    def _autopilot_runner(self) -> PhoenixAutopilot:
        self._with_runtime_keys()
        return PhoenixAutopilot(
            root=Path(__file__).resolve().parent,
            committee_config=self._config_with_runtime_keys(),
            committee_config_path=self.config_path,
            autopilot_config=dict(self.autopilot_config),
        )

    def _deepseek_provider_ids(self) -> list[str]:
        providers = self.config_data.get("providers", {})
        ids: list[str] = []
        for name, provider in providers.items():
            marker = f"{name} {provider.get('base_url', '')}".lower()
            if "deepseek" in marker:
                ids.append(name)
        return ids

    def _deepseek_model_aliases(self) -> list[str]:
        aliases: list[str] = []
        providers = self.config_data.get("providers", {})
        for alias, model in self.config_data.get("models", {}).items():
            provider_id = str(model.get("provider") or "")
            marker = f"{alias} {provider_id} {model.get('model', '')} {providers.get(provider_id, {}).get('base_url', '')}".lower()
            if "deepseek" in marker:
                aliases.append(alias)
        return aliases

    def _set_deepseek_runtime_key(self) -> None:
        key = simpledialog.askstring(
            "DeepSeek runtime key",
            "Paste a temporary DeepSeek API key for this Phoenix session.\nIt will stay in memory only and will not be saved to config.",
            show="*",
            parent=self,
        )
        if not key:
            return
        provider_ids = self._deepseek_provider_ids()
        if not provider_ids:
            messagebox.showerror("DeepSeek provider missing", "No DeepSeek provider is configured.")
            return
        for provider_id in provider_ids:
            self.runtime_api_keys[provider_id] = key.strip()
        self._replace_text(
            self.autopilot_status_text,
            "DeepSeek runtime key loaded for this GUI session.\n\nIt was not saved to config and will not be committed.",
        )
        self._log(f"Loaded DeepSeek runtime key for provider(s): {', '.join(provider_ids)}")

    def _test_deepseek_gate(self) -> None:
        if not self._save_autopilot_settings():
            return
        aliases = self._deepseek_model_aliases()
        if not aliases:
            messagebox.showerror("DeepSeek model missing", "No DeepSeek model alias is configured.")
            return
        config = dict(self.autopilot_config)
        config["allow_remote_calls"] = True
        config["require_deepseek"] = True
        config["models"] = aliases[:1]

        def work() -> dict[str, Any]:
            self._with_runtime_keys()
            runner = PhoenixAutopilot(
                root=Path(__file__).resolve().parent,
                committee_config=self._config_with_runtime_keys(),
                committee_config_path=self.config_path,
                autopilot_config=config,
            )
            return runner.run_cycle()

        self._replace_text(
            self.autopilot_status_text,
            f"Testing DeepSeek gate with {aliases[0]}...\n\nThis will make a real DeepSeek API call.",
        )
        self._run_background(
            "DeepSeek gate test",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_autopilot_cycle,
        )

    # ------------------------------------------------------------------
    # Work order queue
    # ------------------------------------------------------------------

    def _create_patch_work_order(self) -> None:
        if not self._save_autopilot_settings():
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().create_patch_work_order()

        self._replace_text(
            self.autopilot_status_text,
            "Creating Patch Work Order...\n\n"
            "Phoenix will read the current stage plan and write a local patch work order. "
            "No model call or file patch is applied in this step.",
        )
        self._run_background(
            "Patch work order",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_patch_work_order,
        )

    def _after_patch_work_order(self, result: Any) -> None:
        self._refresh_stage_plan_ui()
        if isinstance(result, dict):
            paths = result.get("paths") or {}
            summary = paths.get("summary_path")
            if summary:
                self._log(f"Patch work order created: {summary}")
        self._refresh_action_queue()

    def _create_work_order_queue(self) -> None:
        if not self._save_autopilot_settings():
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().create_work_order_queue()

        self._replace_text(
            self.autopilot_status_text,
            "Creating Work Order Queue...\n\n"
            "Phoenix will queue the latest Patch Work Order with task status, blockers, and evidence chain fields.",
        )
        self._run_background(
            "Work Order queue",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_work_order_queue,
        )

    def _run_work_order_queue(self) -> None:
        if not self._save_autopilot_settings():
            return
        if not self.autopilot_patch_loop_enabled_var.get():
            messagebox.showwarning(
                "Patch loop disabled",
                "Enable `Patch loop enabled` before running the Work Order queue.",
            )
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().run_work_order_queue()

        self._replace_text(
            self.autopilot_status_text,
            "Running Work Order Queue...\n\n"
            "Each queued Work Order will run through the existing patch loop and write status, blockers, and evidence links.",
        )
        self._run_background(
            "Work Order queue run",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_work_order_queue,
        )

    def _resume_work_order_queue(self) -> None:
        if not self._save_autopilot_settings():
            return
        if not self.autopilot_patch_loop_enabled_var.get():
            messagebox.showwarning(
                "Patch loop disabled",
                "Enable `Patch loop enabled` before resuming the Work Order queue.",
            )
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().resume_work_order_queue()

        self._replace_text(
            self.autopilot_status_text,
            "Resuming Work Order Queue...\n\n"
            "Phoenix will continue queued or retry-ready tasks and preserve recovery evidence.",
        )
        self._run_background(
            "Work Order queue resume",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_work_order_queue,
        )

    def _retry_work_order_queue_task(self) -> None:
        if not self._save_autopilot_settings():
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().retry_work_order_queue_task(reason="Retry requested from Phoenix GUI.")

        self._replace_text(
            self.autopilot_status_text,
            "Marking blocked Work Order task for retry...\n\n"
            "The queue will keep prior evidence and set the blocked task to retry_ready.",
        )
        self._run_background(
            "Work Order queue retry",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_work_order_queue,
        )

    def _skip_work_order_queue_task(self) -> None:
        if not self._save_autopilot_settings():
            return
        reason = simpledialog.askstring(
            "Skip queue task",
            "Reason for skipping the blocked Work Order task:",
            parent=self,
        )
        if reason is None:
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().skip_work_order_queue_task(
                reason=reason.strip() or "Skipped from Phoenix GUI."
            )

        self._replace_text(
            self.autopilot_status_text,
            "Skipping blocked Work Order task...\n\n"
            "Phoenix will keep the task evidence, mark it skipped, and recalculate the queue.",
        )
        self._run_background(
            "Work Order queue skip",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_work_order_queue,
        )

    def _generate_work_order_queue_dossier(self) -> None:
        if not self._save_autopilot_settings():
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().generate_work_order_queue_dossier()

        self._replace_text(
            self.autopilot_status_text,
            "Generating Work Order Queue dossier...\n\n"
            "Phoenix will summarize completion, blockers, recovery actions, Research Memory, eval regression, and evidence links.",
        )
        self._run_background(
            "Work Order queue dossier",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_work_order_queue,
        )

    def _after_work_order_queue(self, result: Any) -> None:
        if isinstance(result, dict):
            queue = result.get("queue") or {}
            paths = result.get("paths") or {}
            if paths.get("summary_path"):
                self._log(f"Work Order queue {queue.get('status')}: {paths.get('summary_path')}")
            self._refresh_semantic_gate_panel()
        self._refresh_stage_plan_ui()
        self._refresh_action_queue()

    # ------------------------------------------------------------------
    # Autopilot loop
    # ------------------------------------------------------------------

    def _run_autopilot_patch_loop(self) -> None:
        if not self._save_autopilot_settings():
            return
        if not self.autopilot_patch_loop_enabled_var.get():
            messagebox.showwarning(
                "Patch loop disabled",
                "Enable `Patch loop enabled` before running the Autopilot patch/repair loop.",
            )
            return
        if self.autopilot_patch_loop_allow_apply_var.get() and self.autopilot_patch_loop_require_approval_var.get():
            self._replace_text(
                self.autopilot_status_text,
                "Patch/repair loop starting in proposal mode.\n\n"
                "Controlled apply is enabled, but patch approval is still required, so Phoenix will stop after writing "
                "proposal, manifest, and pipeline evidence.",
            )
        else:
            repair_note = (
                f"Verification failure can trigger up to {self.autopilot_patch_loop_repair_max_var.get().strip() or '1'} automatic repair attempt(s)."
                if self.autopilot_patch_loop_auto_repair_var.get()
                else "Verification failure will stop after writing a repair Work Order."
            )
            self._replace_text(
                self.autopilot_status_text,
                "Patch/repair loop starting...\n\n"
                "Phoenix will use the latest Patch Work Order, generate a diff, write review evidence, and only apply "
                "if the saved controls explicitly allow it.\n\n" + repair_note,
            )
        self._refresh_semantic_gate_panel(
            {
                "schema": "phoenix_autopilot_patch_loop_v1",
                "status": "running",
                "semantic_review_required": bool(self.autopilot_patch_loop_semantic_review_var.get()),
                "next_action": "Patch/repair loop is running. Semantic Gate will update after the second-model review completes.",
                "iterations": [],
            }
        )

        def work() -> dict[str, Any]:
            return self._autopilot_runner().run_patch_repair_loop()

        self._run_background(
            "Autopilot patch loop",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_autopilot_cycle,
        )

    def _run_autopilot_cycle(self) -> None:
        if not self._save_autopilot_settings():
            return
        if not self.autopilot_allow_remote_var.get() and self.autopilot_require_deepseek_var.get():
            messagebox.showwarning(
                "Autopilot gate conflict",
                "DeepSeek is required, but remote model calls are disabled. Enable remote calls or disable the DeepSeek gate.",
            )
            return

        def work() -> dict[str, Any]:
            return self._autopilot_runner().run_cycle()

        self._replace_text(
            self.autopilot_status_text,
            "Autopilot cycle running...\n\nDeepSeek may be called if selected and remote calls are enabled.",
        )
        self._run_background(
            "Autopilot cycle",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_autopilot_cycle,
        )

    def _run_autopilot_loop(self, resume: bool = False) -> None:
        if not self._save_autopilot_settings():
            return
        if not self.autopilot_allow_remote_var.get() and self.autopilot_require_deepseek_var.get():
            messagebox.showwarning(
                "Autopilot gate conflict",
                "DeepSeek is required, but remote model calls are disabled. Enable remote calls or disable the DeepSeek gate.",
            )
            return

        def work() -> dict[str, Any]:
            runner = self._autopilot_runner()
            return runner.run_loop(resume=resume)

        action = "resuming" if resume else "starting"
        self._replace_text(
            self.autopilot_status_text,
            f"Autopilot loop {action}...\n\nStop Loop will request a safe stop after the current cycle finishes.",
        )
        self._run_background(
            "Autopilot loop",
            work,
            target_text=self.autopilot_status_text,
            on_finish=self._after_autopilot_cycle,
        )

    def _stop_autopilot_loop(self) -> None:
        try:
            state = self._autopilot_runner().request_stop("Stop requested from Phoenix GUI.")
        except Exception as exc:
            messagebox.showerror("Stop Autopilot loop failed", str(exc))
            return
        self._replace_text(
            self.autopilot_status_text,
            "Stop requested.\n\n"
            f"Status: {state.get('status')}\n"
            f"State file: {state.get('state_path')}\n\n"
            "If a model call is already running, Phoenix will stop before the next cycle.",
        )

    def _after_autopilot_cycle(self, result: Any) -> None:
        if isinstance(result, dict):
            self._refresh_semantic_gate_panel(result)
            records = result.get("records") or {}
            if not records and result.get("cycles"):
                cycles = result.get("cycles") or []
                for item in reversed(cycles):
                    if item.get("records"):
                        records = item.get("records") or {}
                        break
            report_path = records.get("report_path") or result.get("committee", {}).get("report_path")
            if report_path:
                self._show_report(Path(report_path))
            self._refresh_report_index()
            self._update_dashboard_state()
            self._refresh_action_queue()
            self._refresh_stage_plan_ui()
            if result.get("research_memory"):
                self._refresh_research_projects()

    def _open_latest_autopilot_records(self) -> None:
        latest = Path(__file__).resolve().parent / "docs" / "autopilot" / "latest.md"
        if not latest.exists():
            messagebox.showinfo("Autopilot records", "No Autopilot record has been written yet.")
            return
        try:
            text = latest.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            messagebox.showerror("Open Autopilot record failed", str(exc))
            return
        if hasattr(self, "autopilot_status_text"):
            self._replace_text(self.autopilot_status_text, f"Record: {latest}\n\n{text}")
        self._log(f"Loaded Autopilot record: {latest}")
