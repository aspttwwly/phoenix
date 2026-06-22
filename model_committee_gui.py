from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable, Dict, Iterable, List, Optional

try:
    from PIL import Image, ImageDraw, ImageTk
except Exception:  # pragma: no cover - optional visual enhancement.
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]

try:  # pragma: no cover - optional native file drag/drop support.
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore[import-not-found]

    _DND_ROOT = TkinterDnD.Tk
except Exception:  # pragma: no cover - tkinter still works without tkdnd.
    DND_FILES = ""
    _DND_ROOT = tk.Tk

try:
    from .model_committee import (
        CommitteeRunner,
        AUDIO_CONTEXT_EXTENSIONS,
        IMAGE_CONTEXT_EXTENSIONS,
        MODES,
        TEXT_CONTEXT_EXTENSIONS,
        classify_attachment,
        collect_context_paths,
        default_config_path,
        explain_provider_error,
        load_config,
        save_config,
    )
    from .model_committee_patch import ControlledPatchWorkflow, PatchApplyResult
    from .model_committee_patch_engine import PatchEngineRouter
    from .model_committee_patch_engine_evidence import PatchEngineEvidenceStore
    from .execution_gatekeeper import run_execution_gate_file
    from .patch_result_recorder import record_patch_result_file
    from .phoenix_autopilot import (
        PhoenixAutopilot,
        default_autopilot_config_path,
        load_autopilot_config,
        save_autopilot_config,
    )
    from .phoenix_patch_plan import PhoenixPatchPlanStore
    from .phoenix_research import PhoenixResearchStore
    from .phoenix_release import PhoenixReleasePreflight, format_release_preflight
    from .phoenix_routing import (
        build_model_profile,
        explain_model_selection,
        format_routing_markdown,
        profile_summary,
        recommend_model_aliases,
    )
    from .phoenix_stage_plan import PhoenixStagePlanStore
    from .task_handoff_manager import claim_stage_file
    from .task_plan_generator import (
        build_patch_lab_requirement,
        first_executable_stage_id,
        generate_task_plan,
        summarize_task_plan,
        task_plan_decision_prompts,
    )
    from .task_plan_schema import load_task_plan
    from .task_plan_store import TaskPlanStore
except ImportError:  # pragma: no cover - supports running this file directly.
    from model_committee import (
        CommitteeRunner,
        AUDIO_CONTEXT_EXTENSIONS,
        IMAGE_CONTEXT_EXTENSIONS,
        MODES,
        TEXT_CONTEXT_EXTENSIONS,
        classify_attachment,
        collect_context_paths,
        default_config_path,
        explain_provider_error,
        load_config,
        save_config,
    )
    from model_committee_patch import ControlledPatchWorkflow, PatchApplyResult
    from model_committee_patch_engine import PatchEngineRouter
    from model_committee_patch_engine_evidence import PatchEngineEvidenceStore
    from execution_gatekeeper import run_execution_gate_file
    from patch_result_recorder import record_patch_result_file
    from phoenix_autopilot import (
        PhoenixAutopilot,
        default_autopilot_config_path,
        load_autopilot_config,
        save_autopilot_config,
    )
    from phoenix_patch_plan import PhoenixPatchPlanStore
    from phoenix_research import PhoenixResearchStore
    from phoenix_release import PhoenixReleasePreflight, format_release_preflight
    from phoenix_routing import (
        build_model_profile,
        explain_model_selection,
        format_routing_markdown,
        profile_summary,
        recommend_model_aliases,
    )
    from phoenix_stage_plan import PhoenixStagePlanStore
    from task_handoff_manager import claim_stage_file
    from task_plan_generator import (
        build_patch_lab_requirement,
        first_executable_stage_id,
        generate_task_plan,
        summarize_task_plan,
        task_plan_decision_prompts,
    )
    from task_plan_schema import load_task_plan
    from task_plan_store import TaskPlanStore


def semantic_gate_summary_from_patch_loop(result: Dict[str, Any]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "status": "not_evaluated",
        "loop_id": "",
        "iteration": "",
        "session_id": "",
        "required": bool(result.get("semantic_review_required", True)) if isinstance(result, dict) else True,
        "ok": None,
        "verdict": "NO REVIEW",
        "reason": "No Autopilot patch-loop semantic review has run yet.",
        "models": [],
        "dry_run": False,
        "apply_blocked": None,
        "apply_blocked_text": "Not evaluated",
        "evidence_files": [],
    }
    if not isinstance(result, dict):
        return summary

    summary["loop_id"] = str(result.get("loop_id") or "")
    summary["status"] = str(result.get("status") or summary["status"])
    summary["required"] = bool(result.get("semantic_review_required", summary["required"]))
    iterations = [item for item in result.get("iterations") or [] if isinstance(item, dict)]
    latest: Dict[str, Any] = {}
    for item in reversed(iterations):
        if item.get("semantic_review"):
            latest = item
            break
    if not latest:
        if iterations:
            last = iterations[-1]
            summary["iteration"] = str(last.get("iteration") or "")
            summary["session_id"] = str(last.get("session_id") or "")
        next_action = str(result.get("next_action") or "").strip()
        if next_action:
            summary["reason"] = next_action
        return summary

    semantic = latest.get("semantic_review") or {}
    artifacts = (latest.get("artifacts") or {}).get("semantic_review") or {}
    summary["iteration"] = str(latest.get("iteration") or "")
    summary["session_id"] = str(latest.get("session_id") or "")
    summary["required"] = bool(semantic.get("required", summary["required"]))
    summary["ok"] = bool(semantic.get("ok"))
    summary["verdict"] = str(semantic.get("verdict") or "NO_VERDICT").strip().upper()
    summary["reason"] = str(semantic.get("reason") or semantic.get("error") or "(none)").strip()
    summary["models"] = [str(item) for item in semantic.get("models") or [] if str(item).strip()]
    summary["dry_run"] = bool(semantic.get("dry_run"))

    apply_blocked = semantic.get("apply_blocked")
    if apply_blocked is None:
        apply_blocked = bool(summary["required"] and not semantic.get("ok"))
    if str(latest.get("status") or "") == "semantic_review_blocked":
        apply_blocked = True
    summary["apply_blocked"] = bool(apply_blocked)
    summary["apply_blocked_text"] = "Yes" if apply_blocked else "No"

    evidence_files: List[Dict[str, str]] = []
    seen: set[str] = set()

    def add_evidence(label: str, value: Any) -> None:
        path = str(value or "").strip()
        if not path or path in seen:
            return
        seen.add(path)
        evidence_files.append({"label": label, "path": path})

    embedded = semantic.get("evidence_files") or {}
    if isinstance(embedded, dict):
        for key, value in embedded.items():
            add_evidence(str(key), value)
    elif isinstance(embedded, list):
        for idx, value in enumerate(embedded, start=1):
            add_evidence(f"evidence_{idx}", value)
    if isinstance(artifacts, dict):
        for key, value in artifacts.items():
            add_evidence(str(key), value)
    add_evidence("report_path", semantic.get("report_path"))
    summary["evidence_files"] = evidence_files
    return summary


def task_plan_patch_lab_inputs(task_plan: Dict[str, Any], stage_id: str = "") -> Dict[str, Any]:
    assets = task_plan.get("source_assets") if isinstance(task_plan, dict) else {}
    workflow = task_plan.get("workflow") if isinstance(task_plan, dict) else []
    selected_stage_id = stage_id or first_executable_stage_id(task_plan)
    selected_stage: Dict[str, Any] = {}
    if isinstance(workflow, list):
        for stage in workflow:
            if isinstance(stage, dict) and str(stage.get("stage_id") or "") == selected_stage_id:
                selected_stage = dict(stage)
                break
    target_files = assets.get("target_files") if isinstance(assets, dict) else []
    if not isinstance(target_files, list):
        target_files = []
    return {
        "allowed_root": str(assets.get("project_root") or Path.cwd()) if isinstance(assets, dict) else str(Path.cwd()),
        "target_files": [str(item) for item in target_files if str(item).strip()],
        "stage_id": selected_stage_id,
        "owner_role": str(selected_stage.get("owner_role") or ""),
        "requirement": build_patch_lab_requirement(task_plan, stage_id=selected_stage_id),
        "status": str(task_plan.get("status") or ""),
        "confirmed": str(task_plan.get("status") or "") == "ready_for_execution" and bool(task_plan.get("locked")),
    }


def format_semantic_gate_summary(summary: Dict[str, Any]) -> str:
    models = ", ".join(summary.get("models") or []) or "none"
    evidence = summary.get("evidence_files") or []
    lines = [
        "# Semantic Gate",
        "",
        f"Loop: {summary.get('loop_id') or '(none)'}",
        f"Iteration: {summary.get('iteration') or '(none)'}",
        f"Session: {summary.get('session_id') or '(none)'}",
        f"Verdict: {summary.get('verdict')}",
        f"Required: {summary.get('required')}",
        f"Review OK: {summary.get('ok') if summary.get('ok') is not None else 'not evaluated'}",
        f"Dry run: {summary.get('dry_run')}",
        f"Apply blocked by gate: {summary.get('apply_blocked_text')}",
        f"Models: {models}",
        "",
        "Reason:",
        str(summary.get("reason") or "(none)"),
        "",
        "Evidence files:",
    ]
    if evidence:
        lines.extend(f"- {item.get('label')}: {item.get('path')}" for item in evidence)
    else:
        lines.append("- (none)")
    return "\n".join(lines).rstrip()


def patch_repair_current_diff_enabled(diff_ready: bool, diff_checked: bool, busy: bool) -> bool:
    return bool(diff_ready and not diff_checked and not busy)


def patch_diff_check_failure_guidance(action_label: str = "Repair Current Diff") -> str:
    return (
        "\n\nNext action:\n"
        f"- Click `{action_label}` to ask the patch models for a minimal diff-format repair.\n"
        "- Or edit the diff manually, then click `Check Current Diff` again.\n"
        "- Do not approve or apply until Check passes."
    )


class CommitteeApp(_DND_ROOT):
    def __init__(self) -> None:
        super().__init__()
        self.title("Phoenix Command Center")
        self.geometry("1280x820")
        self.minsize(1120, 720)

        self.config_path = default_config_path()
        self.config_data = load_config(self.config_path)
        self.config_mtime = self._config_file_mtime(self.config_path)
        self.autopilot_config_path = default_autopilot_config_path(self.config_path.parent)
        self.autopilot_config = load_autopilot_config(self.autopilot_config_path)
        self.research_store = PhoenixResearchStore(self.config_path.parent)
        self.stage_plan_store = PhoenixStagePlanStore(self.config_path.parent)
        self.current_research_project_id = ""
        self.runtime_api_keys: Dict[str, str] = {}
        self.provider_model_cache: Dict[str, List[str]] = {}
        self.latest_report_path: Optional[Path] = None
        self.chat_attachments: List[str] = []
        self.patch_plan_attachments: List[str] = []
        self.chat_last_models: List[str] = []
        self.current_task_plan: Dict[str, Any] = {}
        self.current_task_plan_path = ""
        self.current_task_plan_details_visible = False
        self.patch_task_plan_path = ""
        self.patch_task_plan_stage_id = ""
        self.chat_session_id = _dt.datetime.now().strftime("chat_%Y%m%d_%H%M%S")
        self.chat_session_path: Optional[Path] = None
        self.last_health_results: List[Dict[str, Any]] = []
        self._ambient_tick = 0
        self._tab_animation_token = 0
        self._tab_meta: Dict[str, Dict[str, str]] = {}
        self.nav_items: List[tuple[str, int]] = []
        self.sidebar_active_index = 0
        self._image_cache: Dict[str, Any] = {}
        self.insight_range = "Last 7 days"
        self.insight_tab_widgets: Dict[str, tk.Label] = {}
        self.insight_chart_canvases: List[tk.Canvas] = []
        self.patch_active_work_order: Dict[str, Any] = {}
        self.patch_active_work_order_inputs: Dict[str, Any] = {}
        self.patch_auto_review_after_build = False
        self.patch_generated_plan = ""
        self.patch_last_plan_report_path = ""
        self.patch_review_running = False
        self.patch_diff_check_ok = False
        self.patch_last_diff_check_result: Dict[str, Any] = {}
        self.patch_auto_repair_attempts = 0
        self.patch_requirement_placeholder = "补充说明：写清楚本次要执行计划中的哪一部分、必须保护的行为、验证要求。大幅调整请重新上传改造计划。"

        self.colors = {
            "bg": "#F4F7FE",
            "surface": "#F7FAFF",
            "surface_2": "#EEF3FB",
            "panel": "#FFFFFF",
            "panel_2": "#F1F5FC",
            "line": "#E3EAF5",
            "text": "#2C3342",
            "muted": "#8A94A8",
            "accent": "#2563EB",
            "accent_2": "#16C7B7",
            "nav": "#050A34",
            "nav_2": "#08145D",
            "nav_active": "#102B8C",
            "nav_muted": "#8D98BF",
            "warn": "#FFD166",
            "danger": "#FF5C7A",
            "ok": "#16C784",
        }
        self._configure_theme()

        self._build_layout()
        self._refresh_all()
        self._log(f"Config: {self.config_path}")

    def _configure_theme(self) -> None:
        self.configure(bg=self.colors["bg"])
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(".", font=("Segoe UI", 10))
        style.configure("TFrame", background=self.colors["surface"])
        style.configure("Root.TFrame", background=self.colors["bg"])
        style.configure("Surface.TFrame", background=self.colors["surface"])
        style.configure("Panel.TFrame", background=self.colors["panel"])
        style.configure("Panel2.TFrame", background=self.colors["panel_2"])
        style.configure("TLabel", background=self.colors["panel"], foreground=self.colors["text"])
        style.configure("Title.TLabel", background=self.colors["bg"], foreground=self.colors["text"], font=("Segoe UI Semibold", 24))
        style.configure("Kicker.TLabel", background=self.colors["bg"], foreground=self.colors["accent"], font=("Segoe UI Semibold", 9))
        style.configure("Subtitle.TLabel", background=self.colors["bg"], foreground=self.colors["muted"], font=("Segoe UI", 10))
        style.configure("SurfaceTitle.TLabel", background=self.colors["surface"], foreground=self.colors["text"], font=("Segoe UI Semibold", 20))
        style.configure("SurfaceMuted.TLabel", background=self.colors["surface"], foreground=self.colors["muted"], font=("Segoe UI", 10))
        style.configure("Section.TLabel", background=self.colors["panel"], foreground=self.colors["text"], font=("Segoe UI Semibold", 14))
        style.configure("CardTitle.TLabel", background=self.colors["panel"], foreground=self.colors["muted"], font=("Segoe UI Semibold", 9))
        style.configure("CardValue.TLabel", background=self.colors["panel"], foreground=self.colors["text"], font=("Segoe UI Semibold", 18))
        style.configure("CardDetail.TLabel", background=self.colors["panel"], foreground=self.colors["muted"], font=("Segoe UI", 9))
        style.configure("Ok.TLabel", background=self.colors["panel"], foreground=self.colors["ok"], font=("Segoe UI Semibold", 18))
        style.configure("Warn.TLabel", background=self.colors["panel"], foreground=self.colors["warn"], font=("Segoe UI Semibold", 18))
        style.configure("Danger.TLabel", background=self.colors["panel"], foreground=self.colors["danger"], font=("Segoe UI Semibold", 18))
        style.configure("Muted.TLabel", background=self.colors["panel"], foreground=self.colors["muted"])
        style.configure("HeaderDetail.TLabel", background=self.colors["bg"], foreground=self.colors["muted"], font=("Segoe UI", 9))
        style.configure("Success.TLabel", background=self.colors["panel"], foreground=self.colors["ok"], font=("Segoe UI Semibold", 10))
        style.configure("TButton", background=self.colors["panel_2"], foreground=self.colors["text"], borderwidth=0, focusthickness=0, padding=(12, 7))
        style.map("TButton", background=[("active", self.colors["line"])], foreground=[("active", self.colors["text"])])
        style.configure("Accent.TButton", background=self.colors["accent"], foreground="#FFFFFF", font=("Segoe UI Semibold", 10))
        style.map("Accent.TButton", background=[("active", "#3B82F6")], foreground=[("active", "#FFFFFF")])
        style.configure("TCheckbutton", background=self.colors["panel"], foreground=self.colors["text"])
        style.map("TCheckbutton", background=[("active", self.colors["panel"])], foreground=[("active", self.colors["text"])])
        style.configure("TEntry", fieldbackground=self.colors["panel"], foreground=self.colors["text"], bordercolor=self.colors["line"], lightcolor=self.colors["line"], darkcolor=self.colors["line"])
        style.configure("TCombobox", fieldbackground=self.colors["panel"], foreground=self.colors["text"], bordercolor=self.colors["line"], arrowcolor=self.colors["accent"])
        style.map("TCombobox", fieldbackground=[("readonly", self.colors["panel"])], foreground=[("readonly", self.colors["text"])])
        style.configure("TNotebook", background=self.colors["bg"], borderwidth=0)
        style.configure("Hidden.TNotebook", background=self.colors["bg"], borderwidth=0)
        try:
            style.layout("Hidden.TNotebook.Tab", [])
        except tk.TclError:
            pass
        style.configure("TNotebook.Tab", background=self.colors["surface"], foreground=self.colors["muted"], padding=(14, 9), borderwidth=0, font=("Segoe UI Semibold", 10))
        style.map(
            "TNotebook.Tab",
            background=[("selected", self.colors["panel"])],
            foreground=[("selected", self.colors["text"])],
            padding=[("selected", (22, 12))],
        )

    def _asset_path(self, name: str) -> Path:
        return Path(__file__).resolve().parent / "assets" / name

    def _image_resample(self) -> Any:
        if Image is None:
            return None
        return getattr(getattr(Image, "Resampling", Image), "LANCZOS")

    def _phoenix_sidebar_image(self, width: int, height: int, eye_y_target: Optional[int] = None) -> Optional[Any]:
        if Image is None or ImageTk is None:
            return None
        target_y = eye_y_target if eye_y_target is not None else int(height * 0.24)
        key = f"phoenix_sidebar_full_{width}_{height}_{target_y}"
        if key in self._image_cache:
            return self._image_cache[key]
        path = self._asset_path("phoenix_glow.png")
        if not path.exists():
            return None
        base = Image.open(path).convert("RGBA")
        pixel_access = base.load()
        for y in range(base.height):
            for x in range(base.width):
                red, green, blue, alpha = pixel_access[x, y]
                intensity = max(red, green, blue)
                if intensity < 70:
                    pixel_access[x, y] = (red, green, blue, 0)
                else:
                    glow_alpha = min(230, max(0, int((intensity - 70) * 2.4)))
                    pixel_access[x, y] = (red, green, blue, min(alpha, glow_alpha))
        scale = 2.35
        resized = base.resize((int(base.width * scale), int(base.height * scale)), self._image_resample())
        eye_x = int(0.41 * resized.width)
        eye_y = int(0.34 * resized.height)
        offset = ((width // 2) - eye_x, target_y - eye_y)
        canvas = Image.new("RGBA", (width, height), (5, 10, 52, 255))
        canvas.paste(resized, offset, resized)
        photo = ImageTk.PhotoImage(canvas)
        self._image_cache[key] = photo
        return photo

    def _phoenix_line_logo(self, size: int) -> Optional[Any]:
        if Image is None or ImageTk is None:
            return None
        key = f"phoenix_line_{size}"
        if key in self._image_cache:
            return self._image_cache[key]
        path = self._asset_path("phoenix_line.png")
        if not path.exists():
            return None
        base = Image.open(path).convert("RGBA")
        pixel_access = base.load()
        for y in range(base.height):
            for x in range(base.width):
                red, green, blue, alpha = pixel_access[x, y]
                if red > 232 and green > 228 and blue > 214:
                    pixel_access[x, y] = (red, green, blue, 0)
                else:
                    ink = min(red, green, blue)
                    pixel_access[x, y] = (ink, ink, ink, alpha)
        bbox = base.getbbox()
        if bbox is None:
            return None
        crop = base.crop(bbox)
        scale = min(size / crop.width, size / crop.height)
        resized = crop.resize((max(1, int(crop.width * scale)), max(1, int(crop.height * scale))), self._image_resample())
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.paste(resized, ((size - resized.width) // 2, (size - resized.height) // 2), resized)
        photo = ImageTk.PhotoImage(canvas)
        self._image_cache[key] = photo
        return photo

    def _build_layout(self) -> None:
        root = ttk.Frame(self, padding=0, style="Root.TFrame")
        root.pack(fill=tk.BOTH, expand=True)

        shell = ttk.Frame(root, style="Root.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        self.sidebar = tk.Frame(shell, bg=self.colors["nav"], width=230)
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self.sidebar.pack_propagate(False)
        self._build_sidebar_shell()

        main = ttk.Frame(shell, padding=(24, 20, 24, 20), style="Root.TFrame")
        main.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        top = ttk.Frame(main, style="Root.TFrame")
        top.pack(fill=tk.X)
        brand = ttk.Frame(top, style="Root.TFrame")
        brand.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(brand, text="Phoenix", style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(brand, text="Multi-model operations, safety, and feedback in one surface.", style="Subtitle.TLabel").pack(anchor=tk.W, pady=(3, 0))

        ops = ttk.Frame(top, style="Root.TFrame")
        ops.pack(side=tk.RIGHT, fill=tk.X)
        self.header_status_var = tk.StringVar(value="SAFE")
        self.header_status_label = ttk.Label(ops, textvariable=self.header_status_var, style="Ok.TLabel")
        self.header_status_label.pack(anchor=tk.E)
        self.header_status_detail_var = tk.StringVar(value="No configuration issues.")
        ttk.Label(
            ops,
            textvariable=self.header_status_detail_var,
            style="HeaderDetail.TLabel",
            wraplength=380,
            justify=tk.RIGHT,
        ).pack(anchor=tk.E, pady=(2, 0))
        self.header_time_var = tk.StringVar(value="")
        ttk.Label(ops, textvariable=self.header_time_var, style="Subtitle.TLabel").pack(anchor=tk.E, pady=(2, 8))

        config_bar = ttk.Frame(main, style="Surface.TFrame", padding=(12, 10))
        config_bar.pack(fill=tk.X, pady=(14, 0))
        ttk.Label(config_bar, text="Config", style="Muted.TLabel").pack(side=tk.LEFT)
        self.config_path_var = tk.StringVar(value=str(self.config_path))
        ttk.Entry(config_bar, textvariable=self.config_path_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
        ttk.Button(config_bar, text="Open", command=self._open_config).pack(side=tk.LEFT)
        ttk.Button(config_bar, text="Reload", command=self._reload_config).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(config_bar, text="Save", command=self._save_config).pack(side=tk.LEFT, padx=(6, 0))

        self.tab_focus_canvas = tk.Canvas(
            main,
            height=54,
            bg=self.colors["bg"],
            bd=0,
            highlightthickness=0,
        )
        self.tab_focus_canvas.pack(fill=tk.X, pady=(12, 0))

        self.tabs = ttk.Notebook(main, style="Hidden.TNotebook")
        self.tabs.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        self.tabs.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._build_command_tab()
        self._build_chat_tab()
        self._build_research_tab()
        self._build_patch_tab()
        self._build_autopilot_tab()
        self._build_actions_tab()
        self._build_trace_tab()
        self._build_lab_tab()
        self._build_providers_tab()
        self._build_models_tab()
        self._build_roles_tab()
        self._build_task_tab()
        self._build_settings_tab()
        self._build_log_tab()
        self._populate_sidebar_nav()
        self.after(80, self._on_tab_changed)
        self.after(120, self._animate_ambient)

    def _build_sidebar_shell(self) -> None:
        brand = tk.Frame(self.sidebar, bg=self.colors["nav"])
        brand.pack(fill=tk.X, padx=22, pady=(26, 18))
        tk.Label(
            brand,
            text="Phoenix",
            bg=self.colors["nav"],
            fg="#FFFFFF",
            justify=tk.LEFT,
            font=("Segoe UI Semibold", 15),
        ).pack(anchor=tk.W)
        tk.Label(
            brand,
            text="Model Command Center",
            bg=self.colors["nav"],
            fg=self.colors["nav_muted"],
            justify=tk.LEFT,
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W, pady=(2, 0))

        self.sidebar_nav_canvas = tk.Canvas(
            self.sidebar,
            bg=self.colors["nav"],
            bd=0,
            highlightthickness=0,
        )
        self.sidebar_nav_canvas.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        self.sidebar_nav_canvas.bind("<Configure>", lambda _event: self._draw_sidebar_nav())
        self.sidebar_nav_canvas.bind("<Button-1>", self._on_sidebar_nav_click)
        self.sidebar_nav_canvas.bind("<Motion>", self._on_sidebar_nav_motion)
        self.sidebar_nav_canvas.bind("<Leave>", lambda _event: self.sidebar_nav_canvas.configure(cursor=""))

        bottom = tk.Frame(self.sidebar, bg=self.colors["nav"])
        bottom.pack(fill=tk.X, padx=22, pady=(12, 22))
        tk.Label(
            bottom,
            text="Safe mode",
            bg="#17245E",
            fg="#CFD7FF",
            padx=12,
            pady=5,
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W)

    def _draw_sidebar_nav(self) -> None:
        if not hasattr(self, "sidebar_nav_canvas"):
            return
        c = self.sidebar_nav_canvas
        width = 230
        height = max(c.winfo_height(), 420)
        item_height = 38
        top = 0
        action_row = next((row for row, (label, _index) in enumerate(self.nav_items) if label == "Actions"), 3)
        eye_y = top + action_row * item_height + item_height // 2
        c.delete("all")
        image = self._phoenix_sidebar_image(width, height, eye_y)
        if image is not None:
            c.create_image(0, 0, anchor=tk.NW, image=image)
        else:
            c.create_rectangle(0, 0, width, height, fill=self.colors["nav"], outline="")

        for row, (label, index) in enumerate(self.nav_items):
            y1 = top + row * item_height
            is_active = index == self.sidebar_active_index
            text_y = y1 + item_height // 2
            if is_active:
                glow_font = ("Segoe UI Semibold", 14)
                for dx, dy, color in [
                    (-1, 0, "#A7DDF0"),
                    (1, 0, "#A7DDF0"),
                    (0, -1, "#A7DDF0"),
                    (0, 1, "#A7DDF0"),
                ]:
                    c.create_text(36 + dx, text_y + dy, anchor=tk.W, text=label, fill=color, font=glow_font)
                c.create_text(36, text_y, anchor=tk.W, text=label, fill="#FFFFFF", font=glow_font)
            else:
                c.create_text(37, text_y + 1, anchor=tk.W, text=label, fill=self.colors["nav"], font=("Segoe UI Semibold", 10))
                c.create_text(36, text_y, anchor=tk.W, text=label, fill=self.colors["nav_muted"], font=("Segoe UI Semibold", 10))

    def _sidebar_nav_index_at(self, y: int) -> Optional[int]:
        item_height = 38
        row = int(y // item_height)
        if 0 <= row < len(self.nav_items):
            return self.nav_items[row][1]
        return None

    def _on_sidebar_nav_click(self, event: tk.Event) -> None:
        index = self._sidebar_nav_index_at(int(event.y))
        if index is not None:
            self.tabs.select(index)

    def _show_autopilot_tab(self) -> None:
        try:
            for idx in range(self.tabs.index("end")):
                if self.tabs.tab(idx, "text") == "Autopilot":
                    self.tabs.select(idx)
                    return
        except tk.TclError:
            return

    def _on_sidebar_nav_motion(self, event: tk.Event) -> None:
        cursor = "hand2" if self._sidebar_nav_index_at(int(event.y)) is not None else ""
        self.sidebar_nav_canvas.configure(cursor=cursor)

    def _populate_sidebar_nav(self) -> None:
        labels = [
            ("Home", 0),
            ("Command Chat", 1),
            ("Research", 2),
            ("Patch Lab", 3),
            ("Autopilot", 4),
            ("Actions", 5),
            ("Evidence", 6),
            ("Optimize", 7),
            ("Providers", 8),
            ("Models", 9),
            ("Roles", 10),
            ("Run Task", 11),
            ("Settings", 12),
            ("Log", 13),
        ]
        self.nav_items = labels
        self._draw_sidebar_nav()

    def _set_sidebar_active(self, active_index: int) -> None:
        self.sidebar_active_index = active_index
        self._draw_sidebar_nav()

    def _remember_tab(self, widget: ttk.Frame, title: str, detail: str) -> None:
        self._tab_meta[str(widget)] = {"title": title, "detail": detail}

    def _on_tab_changed(self, _event: Optional[tk.Event] = None) -> None:
        if not hasattr(self, "tab_focus_canvas"):
            return
        selected = self.tabs.select()
        if not selected:
            return
        try:
            self._set_sidebar_active(self.tabs.index(selected))
        except tk.TclError:
            pass
        meta = self._tab_meta.get(selected)
        if meta is None:
            meta = {
                "title": self.tabs.tab(selected, "text"),
                "detail": "Focused command surface.",
            }
        self._tab_animation_token += 1
        self._animate_tab_focus(self._tab_animation_token, meta, 0)

    def _animate_tab_focus(self, token: int, meta: Dict[str, str], frame: int) -> None:
        if token != self._tab_animation_token or not hasattr(self, "tab_focus_canvas"):
            return
        frames = 12
        progress = min(frame / frames, 1.0)
        eased = 1 - (1 - progress) ** 3
        self._draw_tab_focus(meta, eased)
        if frame < frames:
            self.after(18, lambda: self._animate_tab_focus(token, meta, frame + 1))

    def _draw_tab_focus(self, meta: Dict[str, str], progress: float) -> None:
        canvas = self.tab_focus_canvas
        width = max(canvas.winfo_width(), 900)
        height = 54
        canvas.delete("all")
        canvas.create_rectangle(0, 0, width, height, fill=self.colors["bg"], outline="")
        canvas.create_rectangle(0, 4, width, height - 2, fill=self.colors["surface"], outline=self.colors["line"])
        line_width = int((width - 32) * progress)
        canvas.create_rectangle(16, height - 5, 16 + line_width, height - 2, fill=self.colors["accent"], outline="")
        canvas.create_text(
            18,
            16,
            anchor=tk.W,
            text="ACTIVE VIEW",
            fill=self.colors["accent_2"],
            font=("Segoe UI Semibold", 8),
        )
        title_size = 11 + int(5 * progress)
        canvas.create_text(
            18,
            34,
            anchor=tk.W,
            text=meta["title"],
            fill=self.colors["text"],
            font=("Segoe UI Semibold", title_size),
        )
        detail_x = 220 + int(18 * progress)
        canvas.create_text(
            detail_x,
            34,
            anchor=tk.W,
            text=meta["detail"],
            fill=self.colors["muted"],
            font=("Segoe UI", 10),
        )

    def _build_command_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="01 Safety")
        self._remember_tab(tab, "Safety", "System health, model wiring, task state, and high-risk execution gates.")

        self.provider_health_value_var = tk.StringVar()
        self.provider_health_detail_var = tk.StringVar()
        self.model_health_value_var = tk.StringVar()
        self.model_health_detail_var = tk.StringVar()
        self.task_state_value_var = tk.StringVar()
        self.task_state_detail_var = tk.StringVar()
        self.risk_state_value_var = tk.StringVar()
        self.risk_state_detail_var = tk.StringVar()

        metrics = ttk.Frame(tab, style="Surface.TFrame")
        metrics.pack(fill=tk.X, pady=(0, 14))
        cards = [
            ("PROVIDER HEALTH", self.provider_health_value_var, self.provider_health_detail_var, "#2563EB"),
            ("MODEL COVERAGE", self.model_health_value_var, self.model_health_detail_var, "#1D4ED8"),
            ("TASK STATE", self.task_state_value_var, self.task_state_detail_var, "#16C784"),
            ("RISK GUARD", self.risk_state_value_var, self.risk_state_detail_var, "#F59E0B"),
        ]
        for idx, (title, value, detail, accent) in enumerate(cards):
            card = self._metric_card(metrics, title, value, detail, accent)
            card.grid(row=0, column=idx, sticky=tk.NSEW, padx=(0 if idx == 0 else 12, 0))
            metrics.columnconfigure(idx, weight=1)

        self.ambient_canvas = tk.Canvas(
            tab,
            height=180,
            bg=self.colors["surface"],
            bd=0,
            highlightthickness=0,
        )
        self.ambient_canvas.pack(fill=tk.X, pady=(0, 14))

        ttk.Label(tab, text="Quick insights", style="SurfaceTitle.TLabel").pack(anchor=tk.W, pady=(0, 2))
        ttk.Label(tab, text="Track committee activity and model reliability over time.", style="SurfaceMuted.TLabel").pack(anchor=tk.W, pady=(0, 8))
        insight_tabs = ttk.Frame(tab, style="Surface.TFrame")
        insight_tabs.pack(fill=tk.X)
        self._build_insight_tabs(insight_tabs)

        charts = ttk.Frame(tab, style="Surface.TFrame")
        charts.pack(fill=tk.BOTH, expand=True, pady=(10, 14))
        self.insight_chart_canvases = []
        self._chart_card(charts, "calls", "bar").grid(row=0, column=0, sticky=tk.NSEW, padx=(0, 12))
        self._chart_card(charts, "success", "line").grid(row=0, column=1, sticky=tk.NSEW)
        charts.columnconfigure(0, weight=1)
        charts.columnconfigure(1, weight=1)
        charts.rowconfigure(0, weight=1)

        hero = ttk.Frame(tab, padding=18, style="Panel.TFrame")
        hero.pack(fill=tk.X)
        left = ttk.Frame(hero, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(left, text="COMMAND STATUS", style="CardTitle.TLabel").pack(anchor=tk.W)
        self.safety_value_var = tk.StringVar(value="SAFE")
        self.safety_detail_var = tk.StringVar(value="No high-risk action is armed.")
        self.safety_value_label = ttk.Label(left, textvariable=self.safety_value_var, style="Ok.TLabel")
        self.safety_value_label.pack(anchor=tk.W, pady=(8, 0))
        ttk.Label(left, textvariable=self.safety_detail_var, style="CardDetail.TLabel").pack(anchor=tk.W, pady=(4, 0))
        ttk.Label(left, text="v1.0 STAGE PLAN", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(16, 0))
        self.home_stage_plan_value_var = tk.StringVar(value="No stage plan yet")
        self.home_stage_plan_detail_var = tk.StringVar(value="Open Autopilot to inspect current objective and blockers.")
        ttk.Label(left, textvariable=self.home_stage_plan_value_var, style="CardValue.TLabel").pack(anchor=tk.W, pady=(6, 0))
        ttk.Label(left, textvariable=self.home_stage_plan_detail_var, style="CardDetail.TLabel", wraplength=620).pack(anchor=tk.W, pady=(4, 0))
        ttk.Button(left, text="Open Autopilot", command=self._show_autopilot_tab).pack(anchor=tk.W, pady=(10, 0))

        right = ttk.Frame(hero, style="Panel.TFrame")
        right.pack(side=tk.RIGHT, fill=tk.Y, padx=(18, 0))
        self.flow_canvas = tk.Canvas(
            right,
            width=430,
            height=122,
            bg=self.colors["panel"],
            bd=0,
            highlightthickness=0,
        )
        self.flow_canvas.pack(fill=tk.BOTH, expand=True)
        self._draw_flow_canvas()

        self.watch_text = tk.Text(tab, height=1, wrap=tk.WORD)
        self.watch_text.pack_forget()

        quick = ttk.Frame(tab, padding=(0, 8, 0, 0), style="Surface.TFrame")
        quick.pack(fill=tk.X)
        ttk.Button(quick, text="Run Dry Review", command=self._quick_dry_review, style="Accent.TButton").pack(side=tk.LEFT)
        ttk.Button(quick, text="Load Latest Report", command=self._load_latest_report).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(quick, text="Refresh Dashboard", command=self._update_dashboard_state).pack(side=tk.LEFT, padx=(8, 0))

    def _build_chat_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Command Chat")
        self._remember_tab(tab, "Command Chat", "Type a task, attach context files, choose models, and request committee feedback.")

        shell = ttk.Frame(tab, style="Surface.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        self.chat_paned = tk.PanedWindow(
            shell,
            orient=tk.HORIZONTAL,
            sashwidth=8,
            sashrelief=tk.FLAT,
            bd=0,
            bg=self.colors["bg"],
            opaqueresize=True,
        )
        self.chat_paned.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(self.chat_paned, padding=16, style="Panel.TFrame")
        ttk.Label(left, text="Conversation", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(left, text="日常入口：输入任务，添加文件，先 dry-run，再按需真实调用模型。", style="Muted.TLabel").pack(anchor=tk.W, pady=(2, 10))

        self.chat_transcript = tk.Text(left, height=18, wrap=tk.WORD)
        self.chat_transcript.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        self._style_text(self.chat_transcript)
        self._replace_text(
            self.chat_transcript,
            "Ready.\n\nThis panel will show committee reports, dry-run prompts, and the latest feedback after you send a task.",
        )

        composer = ttk.Frame(left, padding=(0, 6, 0, 0), style="Panel.TFrame")
        composer.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Label(composer, text="Task").pack(anchor=tk.W)
        self.chat_prompt_resize_handle = tk.Frame(
            composer,
            height=8,
            bg=self.colors["line"],
            cursor="sb_v_double_arrow",
        )
        self.chat_prompt_resize_handle.pack(fill=tk.X, pady=(6, 0))
        self.chat_prompt_resize_handle.bind("<ButtonPress-1>", self._start_chat_prompt_resize)
        self.chat_prompt_resize_handle.bind("<B1-Motion>", self._drag_chat_prompt_resize)
        self.chat_prompt_resize_handle.bind("<ButtonRelease-1>", self._finish_chat_prompt_resize)
        self.chat_prompt_text = tk.Text(composer, height=7, wrap=tk.WORD)
        self.chat_prompt_text.pack(fill=tk.X, pady=(0, 8))
        self._style_text(self.chat_prompt_text)
        self.chat_prompt_text.insert("1.0", self._default_chat_template())

        attachment_panel = ttk.Frame(composer, style="Panel.TFrame")
        attachment_panel.pack(fill=tk.X, pady=(0, 8))
        self.chat_attachment_count_var = tk.StringVar(value="Attached files (0)")
        ttk.Label(attachment_panel, textvariable=self.chat_attachment_count_var).pack(anchor=tk.W)
        self.chat_attachment_inline_list = tk.Listbox(
            attachment_panel,
            height=4,
            exportselection=False,
        )
        self.chat_attachment_inline_list.pack(fill=tk.X, pady=(4, 0))
        self._style_listbox(self.chat_attachment_inline_list)
        self.chat_drop_zone = tk.Label(
            attachment_panel,
            text="Drop files or folders here, or use Attach Files",
            bg=self.colors["surface_2"],
            fg=self.colors["muted"],
            bd=1,
            relief=tk.SOLID,
            padx=8,
            pady=8,
        )
        self.chat_drop_zone.pack(fill=tk.X, pady=(6, 0))

        composer_buttons = ttk.Frame(composer, style="Panel.TFrame")
        composer_buttons.pack(fill=tk.X)
        ttk.Button(composer_buttons, text="Attach Files", command=self._chat_attach_files).pack(side=tk.LEFT)
        ttk.Button(composer_buttons, text="Attach Folder", command=self._chat_attach_folder).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(composer_buttons, text="Attach Image", command=self._chat_attach_image).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(composer_buttons, text="Capture Camera", command=self._chat_capture_camera).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(composer_buttons, text="Live Camera", command=self._open_camera_preview).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(composer_buttons, text="Record Voice", command=self._chat_record_voice).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(composer_buttons, text="Template", command=self._chat_insert_template).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(composer_buttons, text="Clear", command=self._chat_clear).pack(side=tk.LEFT, padx=(8, 0))
        self.chat_send_button = ttk.Button(
            composer_buttons,
            text="Send To Committee",
            command=self._run_chat_committee,
            style="Accent.TButton",
        )
        self.chat_send_button.pack(side=tk.RIGHT)

        self.chat_paned.add(left, minsize=620)
        right_shell = ttk.Frame(self.chat_paned, style="Panel.TFrame")
        self.chat_controls_canvas = tk.Canvas(
            right_shell,
            bg=self.colors["panel"],
            bd=0,
            highlightthickness=0,
            yscrollincrement=24,
        )
        self.chat_controls_scrollbar = ttk.Scrollbar(
            right_shell,
            orient=tk.VERTICAL,
            command=self.chat_controls_canvas.yview,
        )
        self.chat_controls_canvas.configure(yscrollcommand=self.chat_controls_scrollbar.set)
        self.chat_controls_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.chat_controls_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        right = ttk.Frame(self.chat_controls_canvas, padding=16, style="Panel.TFrame")
        self.chat_controls_window = self.chat_controls_canvas.create_window((0, 0), window=right, anchor=tk.NW)
        right.bind(
            "<Configure>",
            lambda _event: self.chat_controls_canvas.configure(scrollregion=self.chat_controls_canvas.bbox("all")),
        )
        self.chat_controls_canvas.bind(
            "<Configure>",
            lambda event: self.chat_controls_canvas.itemconfigure(self.chat_controls_window, width=event.width),
        )
        self._bind_canvas_mousewheel(self.chat_controls_canvas)
        self.chat_paned.add(right_shell, minsize=280)
        self.after(80, self._set_chat_pane_default_width)
        ttk.Label(right, text="Run Controls", style="Section.TLabel").pack(anchor=tk.W)

        progress_box = ttk.Frame(right, padding=(0, 10, 0, 8), style="Panel.TFrame")
        progress_box.pack(fill=tk.X)
        self.chat_run_status_var = tk.StringVar(value="Idle")
        self.chat_run_detail_var = tk.StringVar(value="No committee run is active.")
        ttk.Label(progress_box, textvariable=self.chat_run_status_var, style="CardTitle.TLabel").pack(anchor=tk.W)
        self.chat_run_progress = ttk.Progressbar(progress_box, mode="determinate", maximum=100)
        self.chat_run_progress.pack(fill=tk.X, pady=(6, 4))
        ttk.Label(progress_box, textvariable=self.chat_run_detail_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W)
        self.chat_run_route_var = tk.StringVar(value="○ Prepare  ○ Planner  ○ Models  ○ Report")
        ttk.Label(progress_box, textvariable=self.chat_run_route_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W, pady=(4, 0))

        self.chat_mode_var = tk.StringVar(value="review")
        self.chat_dry_run_var = tk.BooleanVar(value=True)
        ttk.Label(right, text="Mode").pack(anchor=tk.W, pady=(12, 2))
        self.chat_mode_combo = ttk.Combobox(right, textvariable=self.chat_mode_var, values=MODES, state="readonly")
        self.chat_mode_combo.pack(fill=tk.X)
        self.chat_mode_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_chat_routing_preview())
        ttk.Checkbutton(
            right,
            text="Dry run first",
            variable=self.chat_dry_run_var,
            command=self._update_dashboard_state,
        ).pack(anchor=tk.W, pady=(10, 10))

        ttk.Label(right, text="Models").pack(anchor=tk.W)
        self.chat_models_list = tk.Listbox(right, width=34, height=8, selectmode=tk.MULTIPLE, exportselection=False)
        self.chat_models_list.pack(fill=tk.X, pady=(6, 12))
        self._style_listbox(self.chat_models_list)
        self.chat_models_list.bind("<<ListboxSelect>>", lambda _event: (self._update_dashboard_state(), self._refresh_chat_routing_preview()))

        ttk.Button(right, text="Recommend Models", command=self._chat_recommend_models).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(right, text="Routing Preview").pack(anchor=tk.W)
        self.chat_routing_preview_text = tk.Text(right, width=34, height=9, wrap=tk.WORD)
        self.chat_routing_preview_text.pack(fill=tk.X, pady=(6, 12))
        self._style_text(self.chat_routing_preview_text)
        self._replace_text(self.chat_routing_preview_text, "Select or recommend models to see why they fit this task.")

        ttk.Label(right, text="Task Plan", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(2, 2))
        self.chat_task_plan_status_var = tk.StringVar(value="No task plan yet.")
        ttk.Label(right, textvariable=self.chat_task_plan_status_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W)
        self.chat_task_plan_summary_text = tk.Text(right, width=34, height=8, wrap=tk.WORD)
        self.chat_task_plan_summary_text.pack(fill=tk.X, pady=(6, 6))
        self._style_text(self.chat_task_plan_summary_text)
        self._replace_text(self.chat_task_plan_summary_text, "Run a real committee analysis to generate task_plan.json.")
        self.chat_task_plan_decision_frame = ttk.Frame(right, style="Panel.TFrame")
        self.chat_task_plan_decision_frame.pack(fill=tk.X, pady=(0, 6))
        task_plan_buttons = ttk.Frame(right, style="Panel.TFrame")
        task_plan_buttons.pack(fill=tk.X, pady=(0, 10))
        self.chat_task_plan_send_button = ttk.Button(
            task_plan_buttons,
            text="Confirm & Send To Patch Lab",
            command=self._advance_chat_task_plan_to_patch_lab,
        )
        self.chat_task_plan_send_button.pack(fill=tk.X, expand=True)
        self.chat_task_plan_details_button = ttk.Button(right, text="Show Details", command=self._toggle_chat_task_plan_details)
        self.chat_task_plan_details_button.pack(fill=tk.X, pady=(0, 12))

        self.chat_attachment_side_title_var = tk.StringVar(value="Attachments (0)")
        ttk.Label(right, textvariable=self.chat_attachment_side_title_var).pack(anchor=tk.W)
        self.chat_attachment_list = tk.Listbox(right, width=34, height=6, exportselection=False)
        self.chat_attachment_list.pack(fill=tk.X, pady=(6, 8))
        self._style_listbox(self.chat_attachment_list)
        self._enable_chat_drag_drop(
            self.chat_drop_zone,
            self.chat_attachment_inline_list,
            self.chat_attachment_list,
            self.chat_transcript,
        )
        ttk.Button(right, text="Remove Selected", command=self._chat_remove_attachment).pack(fill=tk.X)
        ttk.Label(right, text="Latest Preview").pack(anchor=tk.W, pady=(10, 2))
        self.chat_preview_name_var = tk.StringVar(value="No image captured.")
        self.chat_preview_frame = tk.Frame(right, bg=self.colors["surface_2"], height=210)
        self.chat_preview_frame.pack(fill=tk.X, pady=(0, 8))
        self.chat_preview_frame.pack_propagate(False)
        self.chat_preview_label = tk.Label(
            self.chat_preview_frame,
            text=self.chat_preview_name_var.get(),
            bg=self.colors["surface_2"],
            fg=self.colors["muted"],
            bd=0,
            relief=tk.FLAT,
            justify=tk.CENTER,
        )
        self.chat_preview_label.pack(fill=tk.BOTH, expand=True)
        ttk.Button(right, text="Save Chat", command=self._save_chat_session).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="New Chat", command=self._start_new_chat_session).pack(fill=tk.X, pady=(6, 0))
        self.chat_session_status_var = tk.StringVar(value=f"Session: {self.chat_session_id}")
        ttk.Label(right, textvariable=self.chat_session_status_var, style="Muted.TLabel").pack(anchor=tk.W, pady=(8, 0))

    def _set_chat_pane_default_width(self) -> None:
        pane = getattr(self, "chat_paned", None)
        if pane is None:
            return
        try:
            pane.update_idletasks()
            width = int(pane.winfo_width())
            if width <= 1:
                self.after(120, self._set_chat_pane_default_width)
                return
            min_left = 620
            min_right = 280
            preferred_right = 340
            if width <= min_left + min_right:
                sash_x = max(1, width - min_right)
            else:
                sash_x = width - preferred_right
                sash_x = max(min_left, min(sash_x, width - min_right))
            pane.sash_place(0, sash_x, 0)
        except tk.TclError:
            return

    def _bind_canvas_mousewheel(self, canvas: tk.Canvas) -> None:
        def on_wheel(event: tk.Event) -> None:
            delta = getattr(event, "delta", 0)
            if delta:
                canvas.yview_scroll(int(-1 * (delta / 120)), "units")

        def bind_wheel(_event: tk.Event) -> None:
            canvas.bind_all("<MouseWheel>", on_wheel)

        def unbind_wheel(_event: tk.Event) -> None:
            canvas.unbind_all("<MouseWheel>")

        canvas.bind("<Enter>", bind_wheel)
        canvas.bind("<Leave>", unbind_wheel)

    def _build_research_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Research")
        self._remember_tab(tab, "Research", "Projects, hypotheses, evidence, decisions, failed samples, and evaluation cases.")

        shell = ttk.Frame(tab, style="Surface.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(shell, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="Research Projects", style="Section.TLabel").pack(anchor=tk.W)
        self.research_project_list = tk.Listbox(left, width=38, height=15, exportselection=False)
        self.research_project_list.pack(fill=tk.BOTH, expand=True, pady=(8, 8))
        self._style_listbox(self.research_project_list)
        self.research_project_list.bind("<<ListboxSelect>>", lambda _event: self._load_selected_research_project())
        ttk.Button(left, text="Refresh Projects", command=self._refresh_research_projects).pack(fill=tk.X)

        form = ttk.Frame(shell, padding=16, style="Panel.TFrame")
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(14, 0))
        ttk.Label(form, text="Project Setup", style="Section.TLabel").pack(anchor=tk.W)
        self.research_title_var = tk.StringVar()
        self.research_question_var = tk.StringVar()
        self.research_tags_var = tk.StringVar()
        self.research_active_var = tk.StringVar(value="Active project: none")
        self.research_failure_id_var = tk.StringVar()

        setup = ttk.Frame(form, style="Panel.TFrame")
        setup.pack(fill=tk.X, pady=(8, 10))
        ttk.Label(setup, text="Title").grid(row=0, column=0, sticky=tk.W, pady=3)
        ttk.Entry(setup, textvariable=self.research_title_var).grid(row=0, column=1, sticky=tk.EW, padx=(8, 0), pady=3)
        ttk.Label(setup, text="Question").grid(row=1, column=0, sticky=tk.W, pady=3)
        ttk.Entry(setup, textvariable=self.research_question_var).grid(row=1, column=1, sticky=tk.EW, padx=(8, 0), pady=3)
        ttk.Label(setup, text="Tags").grid(row=2, column=0, sticky=tk.W, pady=3)
        ttk.Entry(setup, textvariable=self.research_tags_var).grid(row=2, column=1, sticky=tk.EW, padx=(8, 0), pady=3)
        setup.columnconfigure(1, weight=1)

        setup_buttons = ttk.Frame(form, style="Panel.TFrame")
        setup_buttons.pack(fill=tk.X)
        ttk.Button(setup_buttons, text="New Project", command=self._research_new_project, style="Accent.TButton").pack(side=tk.LEFT)
        ttk.Button(setup_buttons, text="Attach Latest Report", command=self._research_attach_latest_report).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Label(form, textvariable=self.research_active_var, style="Muted.TLabel").pack(anchor=tk.W, pady=(8, 12))

        editors = ttk.Frame(form, style="Panel.TFrame")
        editors.pack(fill=tk.BOTH, expand=True)
        left_edit = ttk.Frame(editors, style="Panel.TFrame")
        left_edit.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        right_edit = ttk.Frame(editors, style="Panel.TFrame")
        right_edit.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 0))

        ttk.Label(left_edit, text="Hypothesis").pack(anchor=tk.W)
        self.research_hypothesis_text = tk.Text(left_edit, height=5, wrap=tk.WORD)
        self.research_hypothesis_text.pack(fill=tk.X, pady=(4, 8))
        self._style_text(self.research_hypothesis_text)
        ttk.Button(left_edit, text="Add Hypothesis", command=self._research_add_hypothesis).pack(fill=tk.X)

        ttk.Label(left_edit, text="Evidence").pack(anchor=tk.W, pady=(10, 0))
        self.research_evidence_text = tk.Text(left_edit, height=5, wrap=tk.WORD)
        self.research_evidence_text.pack(fill=tk.X, pady=(4, 8))
        self._style_text(self.research_evidence_text)
        ttk.Button(left_edit, text="Add Evidence Note", command=self._research_add_evidence).pack(fill=tk.X)

        ttk.Label(right_edit, text="Decision").pack(anchor=tk.W)
        self.research_decision_text = tk.Text(right_edit, height=5, wrap=tk.WORD)
        self.research_decision_text.pack(fill=tk.X, pady=(4, 8))
        self._style_text(self.research_decision_text)
        ttk.Button(right_edit, text="Add Decision", command=self._research_add_decision).pack(fill=tk.X)

        ttk.Label(right_edit, text="Failed Sample").pack(anchor=tk.W, pady=(10, 0))
        self.research_failure_text = tk.Text(right_edit, height=5, wrap=tk.WORD)
        self.research_failure_text.pack(fill=tk.X, pady=(4, 8))
        self._style_text(self.research_failure_text)
        failure_buttons = ttk.Frame(right_edit, style="Panel.TFrame")
        failure_buttons.pack(fill=tk.X)
        ttk.Button(failure_buttons, text="Add Failure", command=self._research_add_failure).pack(side=tk.LEFT)
        ttk.Entry(failure_buttons, textvariable=self.research_failure_id_var, width=20).pack(side=tk.LEFT, padx=(8, 8), fill=tk.X, expand=True)
        ttk.Button(failure_buttons, text="Make Eval Case", command=self._research_failure_to_eval).pack(side=tk.LEFT)

        ttk.Label(form, text="Project Memory").pack(anchor=tk.W, pady=(12, 2))
        self.research_summary_text = tk.Text(form, height=10, wrap=tk.WORD)
        self.research_summary_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.research_summary_text)
        self._replace_text(self.research_summary_text, "Select or create a research project.")

    def _build_patch_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Patch Lab")
        self._remember_tab(tab, "Patch Lab", "Controlled script rewrite workflow: plan, propose, review, approve, apply, verify, rollback.")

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
        ttk.Label(left, text="Build -> Review -> Apply with automatic verification. Advanced queue and repair tools are folded on the right.", style="Muted.TLabel").pack(anchor=tk.W, pady=(2, 10))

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
        ttk.Button(plan_buttons, text="Attach Folder", command=self._patch_attach_plan_folder).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(plan_buttons, text="Clear Plans", command=self._patch_clear_plan_attachments).pack(side=tk.LEFT, padx=(8, 0))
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

        ttk.Label(right, textvariable=self.patch_session_id_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W, pady=(4, 0))
        self.patch_task_plan_status_var = tk.StringVar(value="Task Plan: none")
        ttk.Label(right, textvariable=self.patch_task_plan_status_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W, pady=(4, 0))

        progress_box = ttk.Frame(right, padding=(0, 10, 0, 8), style="Panel.TFrame")
        progress_box.pack(fill=tk.X)
        self.patch_run_status_var = tk.StringVar(value="Idle")
        self.patch_run_detail_var = tk.StringVar(value="No Patch Lab run is active.")
        ttk.Label(progress_box, textvariable=self.patch_run_status_var, style="CardTitle.TLabel").pack(anchor=tk.W)
        self.patch_run_progress = ttk.Progressbar(progress_box, mode="determinate", maximum=100)
        self.patch_run_progress.pack(fill=tk.X, pady=(6, 4))
        ttk.Label(progress_box, textvariable=self.patch_run_detail_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W)
        self.patch_run_route_var = tk.StringVar(value="○ Inputs  ○ Gate  ○ Models  ○ Materialize  ○ Review  ○ Apply  ○ Verify")
        ttk.Label(progress_box, textvariable=self.patch_run_route_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W, pady=(4, 0))

        ttk.Label(right, text="Patch models").pack(anchor=tk.W, pady=(12, 2))
        self.patch_models_list = tk.Listbox(right, width=34, height=6, selectmode=tk.MULTIPLE, exportselection=False)
        self.patch_models_list.pack(fill=tk.X, pady=(4, 6))
        self._style_listbox(self.patch_models_list)
        self._populate_patch_models()
        ttk.Button(right, text="Safe Default", command=self._select_default_patch_models).pack(fill=tk.X, pady=(0, 10))

        ttk.Label(right, text="Patch Workflow", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(4, 2))
        self.patch_review_button = ttk.Button(right, text="Plan", command=self._patch_generate_controller_plan, style="Accent.TButton")
        self.patch_review_button.pack(fill=tk.X, pady=(6, 0))
        self.patch_start_button = ttk.Button(right, text="Start", command=self._patch_start_from_plan)
        self.patch_start_button.pack(fill=tk.X, pady=(8, 0))
        self.patch_approve_checkbutton = ttk.Checkbutton(right, text="Approve patch", variable=self.patch_approved_var, command=self._update_patch_apply_state)
        self.patch_approve_checkbutton.pack(anchor=tk.W, pady=(12, 0))
        self.patch_apply_button = ttk.Button(right, text="Apply", command=self._patch_apply_and_auto_verify)
        self.patch_apply_button.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Rollback", command=self._patch_rollback).pack(fill=tk.X, pady=(8, 0))
        self.patch_repair_button = ttk.Button(right, text="Repair Current Diff", command=self._patch_repair_current_diff)
        self.patch_repair_button.pack(fill=tk.X, pady=(8, 0))

        self.patch_advanced_visible = tk.BooleanVar(value=False)
        self.patch_advanced_toggle_var = tk.StringVar(value="Show Work Orders / Repair")
        ttk.Button(right, textvariable=self.patch_advanced_toggle_var, command=self._toggle_patch_advanced).pack(fill=tk.X, pady=(12, 0))
        self.patch_advanced_frame = ttk.Frame(right, style="Panel.TFrame")
        ttk.Button(self.patch_advanced_frame, text="Check Current Diff", command=self._patch_check_diff).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(self.patch_advanced_frame, text="Review Current Diff", command=self._patch_review_proposal).pack(fill=tk.X, pady=(8, 0))
        ttk.Label(self.patch_advanced_frame, text="Verify command").pack(anchor=tk.W, pady=(12, 2))
        ttk.Entry(self.patch_advanced_frame, textvariable=self.patch_verify_command_var).pack(fill=tk.X)
        ttk.Label(
            self.patch_advanced_frame,
            text="Blank = compile touched Python files after Apply.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor=tk.W, pady=(3, 0))
        ttk.Button(self.patch_advanced_frame, text="Run Verify Only", command=self._patch_verify).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(self.patch_advanced_frame, text="Load Work Order", command=self._patch_load_latest_work_order).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(self.patch_advanced_frame, text="Generate From Work Order", command=self._patch_generate_from_work_order).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(self.patch_advanced_frame, text="Work Order Review Pipeline", command=self._patch_work_order_review_pipeline).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(self.patch_advanced_frame, text="Apply + Verify Approved", command=self._patch_apply_verify_approved).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(self.patch_advanced_frame, text="Generate Repair Diff", command=self._patch_generate_repair_diff).pack(fill=tk.X, pady=(8, 0))

        ttk.Label(right, text="Lab Feedback").pack(anchor=tk.W, pady=(16, 2))
        patch_status_frame = ttk.Frame(right, style="Panel.TFrame")
        patch_status_frame.pack(fill=tk.BOTH, expand=True)
        self.patch_status_text = tk.Text(patch_status_frame, width=42, height=18, wrap=tk.WORD)
        self.patch_status_scrollbar = ttk.Scrollbar(patch_status_frame, orient=tk.VERTICAL, command=self.patch_status_text.yview)
        self.patch_status_text.configure(yscrollcommand=self.patch_status_scrollbar.set)
        self.patch_status_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.patch_status_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._style_text(self.patch_status_text)
        self._replace_text(self.patch_status_text, self.patch_status_var.get())
        self._update_patch_apply_state()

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
        ttk.Entry(grid, textvariable=self.autopilot_max_cycles_var).grid(row=2, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="DeepSeek key file").grid(row=3, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_deepseek_key_file_var).grid(row=3, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Git checkpoint paths").grid(row=4, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_git_paths_var).grid(row=4, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Git commit message").grid(row=5, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_git_commit_message_var).grid(row=5, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Git tag name").grid(row=6, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_git_tag_name_var).grid(row=6, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Patch loop max").grid(row=7, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_patch_loop_max_var).grid(row=7, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Patch verify command").grid(row=8, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_patch_loop_verify_var).grid(row=8, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        ttk.Label(grid, text="Repair attempts").grid(row=9, column=0, sticky=tk.W, pady=4)
        ttk.Entry(grid, textvariable=self.autopilot_patch_loop_repair_max_var).grid(row=9, column=1, sticky=tk.EW, pady=4, padx=(8, 0))
        grid.columnconfigure(1, weight=1)

        checks = ttk.Frame(left, style="Panel.TFrame")
        checks.pack(fill=tk.X, pady=(0, 12))
        ttk.Checkbutton(checks, text="Allow remote model calls", variable=self.autopilot_allow_remote_var).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(checks, text="Require DeepSeek gate", variable=self.autopilot_require_deepseek_var).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(checks, text="Allow git commit", variable=self.autopilot_allow_git_commit_var).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(checks, text="Allow git tag", variable=self.autopilot_allow_git_tag_var).pack(side=tk.LEFT)
        patch_checks = ttk.Frame(left, style="Panel.TFrame")
        patch_checks.pack(fill=tk.X, pady=(0, 12))
        ttk.Checkbutton(patch_checks, text="Patch loop enabled", variable=self.autopilot_patch_loop_enabled_var).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(patch_checks, text="Allow controlled apply", variable=self.autopilot_patch_loop_allow_apply_var).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(patch_checks, text="Require patch approval", variable=self.autopilot_patch_loop_require_approval_var).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(patch_checks, text="Auto repair after verify fail", variable=self.autopilot_patch_loop_auto_repair_var).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(patch_checks, text="Require semantic review", variable=self.autopilot_patch_loop_semantic_review_var).pack(side=tk.LEFT)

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
        ttk.Button(semantic_header, text="Open Evidence", command=self._open_latest_semantic_gate_evidence).pack(side=tk.RIGHT)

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
        ttk.Label(right, text="Leave empty for auto: DeepSeek first, then local reviewers.", style="Muted.TLabel", wraplength=300).pack(anchor=tk.W, pady=(2, 8))
        self.autopilot_models_list = tk.Listbox(right, width=38, height=12, selectmode=tk.MULTIPLE, exportselection=False)
        self.autopilot_models_list.pack(fill=tk.X)
        self._style_listbox(self.autopilot_models_list)

        ttk.Label(right, text="Controls", style="Section.TLabel").pack(anchor=tk.W, pady=(18, 4))
        ttk.Button(right, text="Run One Autopilot Cycle", command=self._run_autopilot_cycle, style="Accent.TButton").pack(fill=tk.X, pady=(6, 0))
        ttk.Button(right, text="Create Patch Work Order", command=self._create_patch_work_order).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Create Work Order Queue", command=self._create_work_order_queue).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Run Work Order Queue", command=self._run_work_order_queue).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Resume Work Order Queue", command=self._resume_work_order_queue).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Retry Blocked Queue Task", command=self._retry_work_order_queue_task).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Skip Blocked Queue Task", command=self._skip_work_order_queue_task).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Generate Queue Dossier", command=self._generate_work_order_queue_dossier).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Run Patch/Repair Loop", command=self._run_autopilot_patch_loop).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Start Loop", command=lambda: self._run_autopilot_loop(resume=False)).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Stop Loop", command=self._stop_autopilot_loop).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Resume Loop", command=lambda: self._run_autopilot_loop(resume=True)).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Set DeepSeek Runtime Key", command=self._set_deepseek_runtime_key).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Test DeepSeek Gate", command=self._test_deepseek_gate).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Release Preflight", command=self._preview_release_preflight).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Generate Acceptance Dossier", command=self._generate_autonomy_acceptance_dossier).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Commit Candidate", command=self._commit_release_candidate).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Run Release Gate", command=self._run_release_gate, style="Accent.TButton").pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Preview Git Checkpoint", command=self._preview_autopilot_checkpoint).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Save Autopilot Settings", command=self._save_autopilot_settings).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Reload Autopilot Settings", command=self._load_autopilot_fields).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right, text="Open Latest Records", command=self._open_latest_autopilot_records).pack(fill=tk.X, pady=(8, 0))

        self.autopilot_record_var = tk.StringVar(value=f"Config: {self.autopilot_config_path}")
        ttk.Label(right, textvariable=self.autopilot_record_var, style="Muted.TLabel", wraplength=300).pack(anchor=tk.W, pady=(14, 0))
        self._load_autopilot_fields()
        self._refresh_semantic_gate_panel()
        self._replace_text(
            self.autopilot_status_text,
            "Ready.\n\nAutopilot will run one controlled cycle and write records under docs/autopilot, docs/verification, and docs/committee_reviews.",
        )

    def _build_actions_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="02 Actions")
        self._remember_tab(tab, "Action Queue", "Approvals, failed tasks, model conflicts, and human confirmations.")

        left = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(left, text="Action Queue", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(left, text="只显示需要你处理、批准或复核的事项。", style="Muted.TLabel").pack(anchor=tk.W, pady=(2, 10))
        self.action_list = tk.Listbox(left, height=18, exportselection=False)
        self.action_list.pack(fill=tk.BOTH, expand=True)
        self._style_listbox(self.action_list)
        self.action_list.bind("<<ListboxSelect>>", lambda _event: self._show_selected_action())

        right = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(14, 0))
        ttk.Label(right, text="Selected Item", style="Section.TLabel").pack(anchor=tk.W)
        self.action_detail_text = tk.Text(right, wrap=tk.WORD)
        self.action_detail_text.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        self._style_text(self.action_detail_text)

    def _build_trace_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="03 Evidence")
        self._remember_tab(tab, "Evidence Trace", "Model comparisons, raw prompts, outputs, reports, and source records.")

        left = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="Trace Sources", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Button(left, text="Load Latest Report", command=self._load_latest_report, style="Accent.TButton").pack(fill=tk.X, pady=(12, 6))
        ttk.Button(left, text="Browse Report", command=self._browse_report).pack(fill=tk.X, pady=6)
        ttk.Label(left, text="Report search", style="Muted.TLabel").pack(anchor=tk.W, pady=(14, 4))
        self.report_search_var = tk.StringVar()
        search_row = ttk.Frame(left, style="Panel.TFrame")
        search_row.pack(fill=tk.X)
        ttk.Entry(search_row, textvariable=self.report_search_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(search_row, text="Search", command=self._refresh_report_index).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(left, text="Refresh Report Index", command=self._refresh_report_index).pack(fill=tk.X, pady=(8, 6))
        ttk.Label(left, text="Reports", style="Muted.TLabel").pack(anchor=tk.W, pady=(8, 6))
        self.report_index_list = tk.Listbox(left, width=42, height=9, exportselection=False)
        self.report_index_list.pack(fill=tk.X)
        self._style_listbox(self.report_index_list)
        self.report_index_list.bind("<<ListboxSelect>>", lambda _event: self._load_selected_report_index())

        ttk.Label(left, text="Raw outputs", style="Muted.TLabel").pack(anchor=tk.W, pady=(16, 6))
        self.trace_raw_list = tk.Listbox(left, width=34, height=18, exportselection=False)
        self.trace_raw_list.pack(fill=tk.BOTH, expand=True)
        self._style_listbox(self.trace_raw_list)
        self.trace_raw_list.bind("<<ListboxSelect>>", lambda _event: self._load_selected_raw_trace())

        right = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(14, 0))
        ttk.Label(right, text="Evidence, Report, And Agent Trace", style="Section.TLabel").pack(anchor=tk.W)
        self.trace_text = tk.Text(right, wrap=tk.WORD)
        self.trace_text.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        self._style_text(self.trace_text)

    def _build_lab_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="04 Optimize")
        self._remember_tab(tab, "Optimization Lab", "Evaluation sets, failure samples, prompt versions, and routing strategy.")

        left = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(left, text="Optimization Lab", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(left, text="Patch Loop 会自动把失败样本、证据、假设和决策沉淀到本地 Research Memory。", style="Muted.TLabel").pack(anchor=tk.W, pady=(2, 10))
        self.lab_text = tk.Text(left, wrap=tk.WORD)
        self.lab_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.lab_text)

        right = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(14, 0))
        ttk.Label(right, text="Routing Strategy Snapshot", style="Section.TLabel").pack(anchor=tk.W)
        self.routing_text = tk.Text(right, wrap=tk.WORD)
        self.routing_text.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        self._style_text(self.routing_text)
        ttk.Button(right, text="Refresh Snapshot", command=self._refresh_lab_snapshot, style="Accent.TButton").pack(anchor=tk.E, pady=(10, 0))

    def _round_rect(self, canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, radius: int, **kwargs: Any) -> int:
        points = [
            x1 + radius,
            y1,
            x2 - radius,
            y1,
            x2,
            y1,
            x2,
            y1 + radius,
            x2,
            y2 - radius,
            x2,
            y2,
            x2 - radius,
            y2,
            x1 + radius,
            y2,
            x1,
            y2,
            x1,
            y2 - radius,
            x1,
            y1 + radius,
            x1,
            y1,
        ]
        return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)

    def _metric_card(
        self,
        parent: ttk.Frame,
        title: str,
        value_var: tk.StringVar,
        detail_var: tk.StringVar,
        accent: str,
    ) -> tk.Canvas:
        canvas = tk.Canvas(parent, height=118, bg=self.colors["surface"], bd=0, highlightthickness=0)

        def draw(*_args: Any) -> None:
            width = max(canvas.winfo_width(), 180)
            height = 118
            canvas.delete("all")
            self._round_rect(canvas, 8, 12, width - 2, height - 2, 16, fill="#E7ECF6", outline="")
            self._round_rect(canvas, 2, 4, width - 8, height - 10, 16, fill="#FFFFFF", outline="#EDF2FA")
            canvas.create_text(24, 32, anchor=tk.W, text=title, fill=self.colors["muted"], font=("Segoe UI Semibold", 9))
            canvas.create_text(24, 68, anchor=tk.W, text=value_var.get(), fill=self.colors["text"], font=("Segoe UI Semibold", 22))
            canvas.create_text(24, 96, anchor=tk.W, text=detail_var.get(), fill=self.colors["muted"], font=("Segoe UI", 9))
            dot = self._dot_image(16, accent)
            if dot is not None:
                canvas.create_image(width - 32, 35, image=dot)
            else:
                canvas.create_oval(width - 40, 27, width - 24, 43, fill=accent, outline="")

        canvas.bind("<Configure>", draw)
        value_var.trace_add("write", draw)
        detail_var.trace_add("write", draw)
        return canvas

    def _build_insight_tabs(self, parent: ttk.Frame) -> None:
        self.insight_tab_widgets.clear()
        for label in ("Last 3 days", "Last 7 days", "Last 1 month", "Last 3 months"):
            item = tk.Label(
                parent,
                text=label,
                bg=self.colors["surface"],
                fg=self.colors["text"],
                font=("Segoe UI Semibold", 10),
                padx=0,
                pady=4,
                cursor="hand2",
            )
            item.pack(side=tk.LEFT, padx=(0, 28))
            item.bind("<Button-1>", lambda _event, value=label: self._select_insight_range(value))
            self.insight_tab_widgets[label] = item
        self._sync_insight_tabs()

    def _select_insight_range(self, value: str) -> None:
        self.insight_range = value
        self._sync_insight_tabs()
        for canvas in self.insight_chart_canvases:
            self._draw_chart_canvas(canvas)

    def _sync_insight_tabs(self) -> None:
        for label, widget in self.insight_tab_widgets.items():
            active = label == self.insight_range
            widget.configure(
                fg=self.colors["accent"] if active else self.colors["text"],
                font=("Segoe UI Semibold", 10, "underline") if active else ("Segoe UI Semibold", 10),
            )

    def _insight_data(self, metric: str) -> Dict[str, Any]:
        ranges = {
            "Last 3 days": {
                "calls": ("Committee calls by count", "18,642", "+ 2.4%", [0.42, 0.62, 0.76], ("06-17", "06-19")),
                "success": ("Model success rate", "91.6%", "+ 0.8%", [0.50, 0.58, 0.70], ("06-17", "06-19")),
            },
            "Last 7 days": {
                "calls": ("Committee calls by count", "127,273", "+ 6.23%", [0.46, 0.46, 0.58, 0.40, 0.34, 0.54, 0.72], ("06-13", "06-19")),
                "success": ("Model success rate", "92.28%", "+ 2.1%", [0.47, 0.32, 0.56, 0.46, 0.62, 0.53, 0.78], ("06-13", "06-19")),
            },
            "Last 1 month": {
                "calls": ("Committee calls by count", "518,904", "+ 11.7%", [0.24, 0.36, 0.31, 0.48, 0.52, 0.46, 0.64, 0.58, 0.72, 0.69, 0.76, 0.82], ("05-20", "06-19")),
                "success": ("Model success rate", "93.04%", "+ 3.4%", [0.35, 0.42, 0.39, 0.47, 0.55, 0.52, 0.60, 0.58, 0.65, 0.69, 0.72, 0.80], ("05-20", "06-19")),
            },
            "Last 3 months": {
                "calls": ("Committee calls by count", "1.42M", "+ 18.2%", [0.20, 0.28, 0.34, 0.31, 0.42, 0.50, 0.47, 0.62, 0.58, 0.71, 0.76, 0.88], ("03-19", "06-19")),
                "success": ("Model success rate", "94.12%", "+ 4.9%", [0.30, 0.33, 0.44, 0.40, 0.51, 0.57, 0.55, 0.63, 0.67, 0.71, 0.78, 0.84], ("03-19", "06-19")),
            },
        }
        title, value, badge, series, dates = ranges.get(self.insight_range, ranges["Last 7 days"])[metric]
        return {"title": title, "value": value, "badge": badge, "series": series, "dates": dates}

    def _chart_card(self, parent: ttk.Frame, metric: str, kind: str) -> tk.Canvas:
        canvas = tk.Canvas(parent, height=235, bg=self.colors["surface"], bd=0, highlightthickness=0)
        canvas.metric = metric  # type: ignore[attr-defined]
        canvas.kind = kind  # type: ignore[attr-defined]
        self.insight_chart_canvases.append(canvas)

        canvas.bind("<Configure>", lambda _event: self._draw_chart_canvas(canvas))
        canvas.bind("<Button-1>", self._on_insight_chart_click)
        canvas.bind("<Motion>", self._on_insight_chart_motion)
        canvas.bind("<Leave>", lambda _event: canvas.configure(cursor=""))
        return canvas

    def _draw_chart_canvas(self, canvas: tk.Canvas) -> None:
        width = max(canvas.winfo_width(), 360)
        height = 235
        data = self._insight_data(canvas.metric)  # type: ignore[attr-defined]
        kind = canvas.kind  # type: ignore[attr-defined]
        canvas.delete("all")
        self._round_rect(canvas, 8, 12, width - 2, height - 2, 18, fill="#E7ECF6", outline="")
        self._round_rect(canvas, 2, 4, width - 8, height - 10, 18, fill="#FFFFFF", outline="#EDF2FA")
        canvas.create_text(28, 44, anchor=tk.W, text=data["title"], fill=self.colors["text"], font=("Segoe UI Semibold", 12))
        canvas.create_text(28, 78, anchor=tk.W, text=data["value"], fill=self.colors["text"], font=("Segoe UI Semibold", 19))
        self._round_rect(canvas, 126, 60, 184, 82, 8, fill="#E7FFF4", outline="#C6F6DF")
        canvas.create_text(155, 71, text=data["badge"], fill="#13A36B", font=("Segoe UI Semibold", 9))
        left = 28
        right = width - 34
        base = height - 54
        top = 108
        canvas.create_line(left, base, right, base, fill="#D8DEE9", width=1)
        start_label, end_label = data["dates"]
        canvas.create_text(left, base + 18, anchor=tk.W, text=start_label, fill="#B0B8C8", font=("Segoe UI", 9))
        canvas.create_text(right, base + 18, anchor=tk.E, text=end_label, fill="#B0B8C8", font=("Segoe UI", 9))
        values = data["series"]
        if kind == "bar":
            gap = (right - left) / len(values)
            bar_w = min(26, gap * 0.42)
            for idx, item in enumerate(values):
                x = left + gap * idx + gap * 0.5
                y = base - (base - top) * item
                canvas.create_rectangle(x - bar_w / 2, y, x + bar_w / 2, base, fill="#0D2FA8", outline="")
        else:
            points: List[float] = []
            for idx, item in enumerate(values):
                x = left + (right - left) * idx / max(len(values) - 1, 1)
                y = base - (base - top) * item
                points.extend([x, y])
            canvas.create_line(*points, fill="#36D28F", width=2.5, smooth=True)
        canvas.view_more_bounds = (28, height - 36, 96, height - 12)  # type: ignore[attr-defined]
        canvas.create_text(28, height - 24, anchor=tk.W, text="View more", fill=self.colors["accent"], font=("Segoe UI Semibold", 9))

    def _on_insight_chart_motion(self, event: tk.Event) -> None:
        canvas = event.widget
        bounds = getattr(canvas, "view_more_bounds", None)
        if bounds is None:
            return
        x1, y1, x2, y2 = bounds
        canvas.configure(cursor="hand2" if x1 <= event.x <= x2 and y1 <= event.y <= y2 else "")

    def _on_insight_chart_click(self, event: tk.Event) -> None:
        canvas = event.widget
        bounds = getattr(canvas, "view_more_bounds", None)
        if bounds is None:
            return
        x1, y1, x2, y2 = bounds
        if x1 <= event.x <= x2 and y1 <= event.y <= y2:
            self._show_insight_detail(str(canvas.metric))  # type: ignore[attr-defined]

    def _show_insight_detail(self, metric: str) -> None:
        data = self._insight_data(metric)
        title = str(data["title"])
        values = list(data["series"])
        dates = data["dates"]
        low = min(values) if values else 0
        high = max(values) if values else 0
        latest = values[-1] if values else 0
        first = values[0] if values else 0
        direction = "up" if latest >= first else "down"
        detail = [
            f"# {title}",
            "",
            f"- Range: `{self.insight_range}`",
            f"- Current value: `{data['value']}`",
            f"- Change badge: `{data['badge']}`",
            f"- Window: `{dates[0]}` to `{dates[1]}`",
            f"- Normalized trend: `{direction}` from {first:.2f} to {latest:.2f}",
            f"- Min / max sample: `{low:.2f}` / `{high:.2f}`",
            "",
            "## Suggested Next Actions",
        ]
        if metric == "calls":
            detail.extend(
                [
                    "- Open Evidence to inspect recent reports and raw traces.",
                    "- Compare dry-run and live-call volume before raising concurrency.",
                    "- Review failed or blocked tasks before adding more models.",
                ]
            )
        else:
            detail.extend(
                [
                    "- Open Models to check role fit and provider health.",
                    "- Review failed outputs for prompt or routing mismatches.",
                    "- Add representative failures to the Optimize backlog.",
                ]
            )
        window = tk.Toplevel(self)
        window.title(f"Phoenix Insight - {title}")
        window.configure(bg=self.colors["surface"])
        window.geometry("620x520")
        window.minsize(480, 360)
        body = tk.Text(window, wrap=tk.WORD, bg="#FFFFFF", fg=self.colors["text"], bd=0, padx=18, pady=16)
        body.pack(fill=tk.BOTH, expand=True, padx=16, pady=16)
        self._style_text(body)
        self._replace_text(body, "\n".join(detail))
        body.configure(state=tk.DISABLED)

    def _stat_card(self, parent: ttk.Frame, title: str, value_var: tk.StringVar, detail_var: tk.StringVar) -> ttk.Frame:
        frame = ttk.Frame(parent, padding=14, style="Panel.TFrame")
        ttk.Label(frame, text=title.upper(), style="CardTitle.TLabel").pack(anchor=tk.W)
        ttk.Label(frame, textvariable=value_var, style="CardValue.TLabel").pack(anchor=tk.W, pady=(8, 0))
        ttk.Label(frame, textvariable=detail_var, style="CardDetail.TLabel").pack(anchor=tk.W, pady=(6, 0))
        return frame

    def _draw_flow_canvas(self) -> None:
        c = self.flow_canvas
        c.delete("all")
        nodes = [
            (58, "Task"),
            (162, "Roles"),
            (274, "Models"),
            (386, "Report"),
        ]
        y = 62
        for idx, (x, label) in enumerate(nodes):
            if idx:
                prev_x = nodes[idx - 1][0]
                c.create_line(prev_x + 30, y, x - 30, y, fill=self.colors["accent"], width=2)
            image = self._circle_image(62)
            if image is not None:
                c.create_image(x, y, image=image)
            else:
                c.create_oval(x - 30, y - 30, x + 30, y + 30, fill="#FFFFFF", outline=self.colors["accent"], width=3)
            c.create_text(x, y, text=label, fill=self.colors["text"], font=("Segoe UI Semibold", 9))
        c.create_text(216, 20, text="controlled context -> role dispatch -> traceable synthesis", fill=self.colors["muted"], font=("Segoe UI", 9))

    def _circle_image(self, diameter: int) -> Optional[Any]:
        if Image is None or ImageDraw is None or ImageTk is None:
            return None
        key = f"circle_{diameter}_{self.colors['accent']}"
        if key in self._image_cache:
            return self._image_cache[key]
        scale = 4
        size = diameter * scale
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        inset = 4 * scale
        draw.ellipse(
            (inset, inset, size - inset, size - inset),
            fill=(255, 255, 255, 255),
            outline=self.colors["accent"],
            width=3 * scale,
        )
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        image = image.resize((diameter, diameter), resample)
        photo = ImageTk.PhotoImage(image)
        self._image_cache[key] = photo
        return photo

    def _dot_image(self, diameter: int, color: str) -> Optional[Any]:
        if Image is None or ImageDraw is None or ImageTk is None:
            return None
        key = f"dot_{diameter}_{color}"
        if key in self._image_cache:
            return self._image_cache[key]
        scale = 4
        size = diameter * scale
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        inset = 1 * scale
        draw.ellipse((inset, inset, size - inset, size - inset), fill=color, outline=color)
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        image = image.resize((diameter, diameter), resample)
        photo = ImageTk.PhotoImage(image)
        self._image_cache[key] = photo
        return photo

    def _animate_ambient(self) -> None:
        if hasattr(self, "ambient_canvas"):
            self._ambient_tick += 1
            self._draw_ambient_canvas(self._ambient_tick)
        self.after(90, self._animate_ambient)

    def _draw_ambient_canvas(self, tick: int) -> None:
        canvas = self.ambient_canvas
        width = max(canvas.winfo_width(), 900)
        height = 180
        canvas.delete("all")
        canvas.create_rectangle(0, 0, width, height, fill=self.colors["surface"], outline="")
        canvas.create_oval(-120, -90, 420, 300, fill="#EAF5FF", outline="")
        canvas.create_oval(width - 560, -140, width + 120, 330, fill="#EEF2FF", outline="")

        center_x = width - 250
        center_y = 88
        t = tick * 0.035
        points: List[tuple[float, float, float]] = []
        count = 260
        for i in range(count):
            seed = i * 2.399963
            band = math.sin(i * 0.17 + t * 1.5)
            radius = 42 + (i % 47) * 1.45 + 12 * math.sin(i * 0.07 + t)
            x = center_x + math.cos(seed + t) * radius * (1.15 + 0.12 * band)
            y = center_y + math.sin(seed * 1.37 - t * 0.8) * radius * 0.52 + 12 * math.cos(seed * 0.43 + t)
            depth = 0.5 + 0.5 * math.sin(seed + t * 1.7)
            points.append((x, y, depth))

        for i in range(0, count, 13):
            x1, y1, depth1 = points[i]
            for jump in (17, 31):
                x2, y2, depth2 = points[(i + jump) % count]
                if abs(x1 - x2) < 115 and abs(y1 - y2) < 65:
                    color = "#D7DEFF" if (depth1 + depth2) > 1.1 else "#E6EAFF"
                    canvas.create_line(x1, y1, x2, y2, fill=color, width=1)

        for x, y, depth in points:
            color = "#7C8CFF" if depth > 0.72 else "#A9B5FF" if depth > 0.42 else "#D0D7FF"
            size = 1.0 + depth * 1.7
            canvas.create_oval(x - size, y - size, x + size, y + size, fill=color, outline="")

        orbit = 76 + 4 * math.sin(tick / 8)
        canvas.create_oval(center_x - orbit * 1.35, center_y - orbit * 0.76, center_x + orbit * 1.35, center_y + orbit * 0.76, outline="#DDE5FF", width=1)
        canvas.create_oval(center_x - orbit * 0.92, center_y - orbit * 0.50, center_x + orbit * 0.92, center_y + orbit * 0.50, outline="#E6ECFF", width=1)

        canvas.create_text(28, 34, anchor=tk.W, text="MODEL OPERATIONS FIELD", fill=self.colors["accent"], font=("Segoe UI Semibold", 9))
        canvas.create_text(
            28,
            74,
            anchor=tk.W,
            text="Local providers, online APIs, roles, context packs, and reports move through one controlled surface.",
            fill=self.colors["text"],
            font=("Segoe UI Semibold", 15),
        )
        canvas.create_text(
            28,
            112,
            anchor=tk.W,
            text="Fast path: type task -> attach files -> dry-run first -> inspect evidence -> go live only when needed.",
            fill=self.colors["muted"],
            font=("Segoe UI", 10),
        )

    def _build_providers_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Providers")
        self._remember_tab(tab, "Providers", "Register model endpoints, runtime keys, connection tests, and local/remote status.")

        left = ttk.Frame(tab, padding=14, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="Provider IDs", style="Section.TLabel").pack(anchor=tk.W)
        self.provider_list = tk.Listbox(left, width=28, exportselection=False)
        self.provider_list.pack(fill=tk.Y, expand=True)
        self._style_listbox(self.provider_list)
        self.provider_list.bind("<<ListboxSelect>>", lambda _event: self._load_selected_provider())
        ttk.Button(left, text="New", command=self._new_provider).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(left, text="Delete", command=self._delete_provider).pack(fill=tk.X, pady=(4, 0))

        form = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(16, 0))

        self.provider_id_var = tk.StringVar()
        self.provider_type_var = tk.StringVar(value="openai_compatible")
        self.provider_base_url_var = tk.StringVar()
        self.provider_api_key_env_var = tk.StringVar()
        self.provider_api_key_var = tk.StringVar()
        self.provider_timeout_var = tk.StringVar(value="120")
        self.provider_local_var = tk.BooleanVar(value=True)
        self.provider_save_key_var = tk.BooleanVar(value=False)

        self._row_entry(form, "Provider ID", self.provider_id_var, 0)
        self._row_entry(form, "Type", self.provider_type_var, 1)
        self._row_entry(form, "Base URL", self.provider_base_url_var, 2)
        self._row_entry(form, "API key env var", self.provider_api_key_env_var, 3)
        self._row_entry(form, "API key", self.provider_api_key_var, 4, show="*")
        self._row_entry(form, "Timeout seconds", self.provider_timeout_var, 5)
        ttk.Checkbutton(form, text="Local provider", variable=self.provider_local_var).grid(row=6, column=1, sticky=tk.W, pady=4)
        ttk.Checkbutton(
            form,
            text="Save API key into config file",
            variable=self.provider_save_key_var,
        ).grid(row=7, column=1, sticky=tk.W, pady=4)

        buttons = ttk.Frame(form)
        buttons.grid(row=8, column=1, sticky=tk.W, pady=(10, 0))
        ttk.Button(buttons, text="Save Provider", command=self._save_provider).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Test / List Models", command=self._test_provider).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(buttons, text="Health Check All", command=self._health_check_all).pack(side=tk.LEFT, padx=(8, 0))

        ttk.Label(form, text="Provider Health").grid(row=9, column=0, sticky=tk.NW, pady=(18, 4))
        self.provider_health_text = tk.Text(form, height=11, wrap=tk.WORD)
        self.provider_health_text.grid(row=9, column=1, sticky=tk.NSEW, pady=(18, 4))
        self._style_text(self.provider_health_text)
        self._replace_text(self.provider_health_text, "Run Health Check All to test configured providers and explain failures.")

        form.columnconfigure(1, weight=1)
        form.rowconfigure(9, weight=1)

    def _build_models_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Models")
        self._remember_tab(tab, "Models", "Create aliases, discover provider models, and assign committee roles.")

        left = ttk.Frame(tab, padding=14, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="Model aliases", style="Section.TLabel").pack(anchor=tk.W)
        self.model_list = tk.Listbox(left, width=28, exportselection=False)
        self.model_list.pack(fill=tk.Y, expand=True)
        self._style_listbox(self.model_list)
        self.model_list.bind("<<ListboxSelect>>", lambda _event: self._load_selected_model())
        ttk.Button(left, text="New", command=self._new_model).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(left, text="Delete", command=self._delete_model).pack(fill=tk.X, pady=(4, 0))

        form = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(16, 0))

        self.model_alias_var = tk.StringVar()
        self.model_provider_var = tk.StringVar()
        self.model_name_var = tk.StringVar()
        self.model_temperature_var = tk.StringVar(value="0.2")
        self.model_max_tokens_var = tk.StringVar(value="2048")

        self._row_entry(form, "Model alias", self.model_alias_var, 0)
        ttk.Label(form, text="Provider").grid(row=1, column=0, sticky=tk.W, pady=4)
        self.model_provider_combo = ttk.Combobox(form, textvariable=self.model_provider_var, state="readonly")
        self.model_provider_combo.grid(row=1, column=1, sticky=tk.EW, pady=4)
        self.model_provider_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_model_name_values(self.model_provider_var.get()))
        ttk.Label(form, text="Model name").grid(row=2, column=0, sticky=tk.W, pady=4)
        self.model_name_combo = ttk.Combobox(form, textvariable=self.model_name_var, state="normal")
        self.model_name_combo.grid(row=2, column=1, sticky=tk.EW, pady=4)
        self._row_entry(form, "Temperature", self.model_temperature_var, 3)
        self._row_entry(form, "Max tokens", self.model_max_tokens_var, 4)

        ttk.Label(form, text="Assigned roles").grid(row=5, column=0, sticky=tk.NW, pady=(8, 4))
        self.model_roles_list = tk.Listbox(form, height=8, selectmode=tk.MULTIPLE, exportselection=False)
        self.model_roles_list.grid(row=5, column=1, sticky=tk.NSEW, pady=(8, 4))
        self._style_listbox(self.model_roles_list)

        ttk.Label(form, text="Focus tags").grid(row=6, column=0, sticky=tk.NW, pady=(8, 4))
        self.model_tags_list = tk.Listbox(form, height=7, selectmode=tk.MULTIPLE, exportselection=False)
        self.model_tags_list.grid(row=6, column=1, sticky=tk.NSEW, pady=(8, 4))
        self._style_listbox(self.model_tags_list)

        ttk.Label(form, text="Model guidance").grid(row=7, column=0, sticky=tk.NW, pady=(8, 4))
        self.model_instructions_text = tk.Text(form, height=5, wrap=tk.WORD)
        self.model_instructions_text.grid(row=7, column=1, sticky=tk.NSEW, pady=(8, 4))
        self._style_text(self.model_instructions_text)

        ttk.Label(form, text="Capability profile").grid(row=8, column=0, sticky=tk.NW, pady=(8, 4))
        self.model_profile_text = tk.Text(form, height=8, wrap=tk.WORD)
        self.model_profile_text.grid(row=8, column=1, sticky=tk.NSEW, pady=(8, 4))
        self._style_text(self.model_profile_text)

        buttons = ttk.Frame(form)
        buttons.grid(row=9, column=1, sticky=tk.W, pady=(10, 0))
        ttk.Button(buttons, text="Save Model", command=self._save_model).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Test Model", command=self._test_model).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(buttons, text="Discover Models", command=self._discover_models_for_model_provider).pack(side=tk.LEFT, padx=(8, 0))

        form.columnconfigure(1, weight=1)
        form.rowconfigure(5, weight=1)
        form.rowconfigure(6, weight=1)
        form.rowconfigure(7, weight=1)
        form.rowconfigure(8, weight=1)

    def _build_roles_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Roles")
        self._remember_tab(tab, "Roles", "Define the operating doctrine for planners, reviewers, debuggers, and specialists.")

        left = ttk.Frame(tab, padding=14, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="Role IDs", style="Section.TLabel").pack(anchor=tk.W)
        self.role_list = tk.Listbox(left, width=28, exportselection=False)
        self.role_list.pack(fill=tk.Y, expand=True)
        self._style_listbox(self.role_list)
        self.role_list.bind("<<ListboxSelect>>", lambda _event: self._load_selected_role())
        ttk.Button(left, text="New", command=self._new_role).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(left, text="Delete", command=self._delete_role).pack(fill=tk.X, pady=(4, 0))

        form = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(16, 0))
        self.role_id_var = tk.StringVar()
        self.role_name_var = tk.StringVar()
        self._row_entry(form, "Role ID", self.role_id_var, 0)
        self._row_entry(form, "Display name", self.role_name_var, 1)
        ttk.Label(form, text="Prompt").grid(row=2, column=0, sticky=tk.NW, pady=(8, 4))
        self.role_prompt_text = tk.Text(form, height=18, wrap=tk.WORD)
        self.role_prompt_text.grid(row=2, column=1, sticky=tk.NSEW, pady=(8, 4))
        self._style_text(self.role_prompt_text)
        ttk.Button(form, text="Save Role", command=self._save_role).grid(row=3, column=1, sticky=tk.W, pady=(10, 0))
        form.columnconfigure(1, weight=1)
        form.rowconfigure(2, weight=1)

    def _build_task_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Run Task")
        self._remember_tab(tab, "Run Task", "Launch dry-runs or live committee calls with selected models and context files.")

        left = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        right = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(16, 0))

        self.task_mode_var = tk.StringVar(value="review")
        self.task_files_var = tk.StringVar()
        self.task_out_var = tk.StringVar()
        self.task_dry_run_var = tk.BooleanVar(value=True)

        ttk.Label(left, text="Mode").pack(anchor=tk.W)
        ttk.Combobox(left, textvariable=self.task_mode_var, values=MODES, state="readonly").pack(fill=tk.X, pady=(0, 8))
        ttk.Label(left, text="Models to run").pack(anchor=tk.W)
        self.task_models_list = tk.Listbox(left, height=8, selectmode=tk.MULTIPLE, exportselection=False)
        self.task_models_list.pack(fill=tk.X, pady=(0, 8))
        self._style_listbox(self.task_models_list)
        self.task_models_list.bind("<<ListboxSelect>>", lambda _event: self._update_dashboard_state())
        ttk.Label(left, text="Context files").pack(anchor=tk.W)
        files_row = ttk.Frame(left)
        files_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Entry(files_row, textvariable=self.task_files_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(files_row, text="Browse", command=self._browse_files).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(files_row, text="Folder", command=self._browse_folder_files).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(left, text="Output directory").pack(anchor=tk.W)
        out_row = ttk.Frame(left)
        out_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Entry(out_row, textvariable=self.task_out_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(out_row, text="Browse", command=self._browse_output_dir).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Checkbutton(
            left,
            text="Dry run only",
            variable=self.task_dry_run_var,
            command=self._update_dashboard_state,
        ).pack(anchor=tk.W)
        ttk.Button(left, text="Run Committee", command=self._run_committee, style="Accent.TButton").pack(anchor=tk.W, pady=(10, 0))

        ttk.Label(right, text="Task").pack(anchor=tk.W)
        self.task_text = tk.Text(right, height=9, wrap=tk.WORD)
        self.task_text.pack(fill=tk.X, pady=(0, 8))
        self._style_text(self.task_text)
        self.task_text.insert("1.0", "审查这个策略或脚本，找出主要风险、改进建议和下一步验证方式。")
        ttk.Label(right, text="Latest report").pack(anchor=tk.W)
        self.report_text = tk.Text(right, wrap=tk.WORD)
        self.report_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.report_text)

    def _build_settings_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Settings")
        self._remember_tab(tab, "Settings", "Context budget, concurrency, timeout, and default routing controls.")

        shell = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        form = ttk.Frame(shell, style="Panel.TFrame")
        form.pack(fill=tk.X)
        ttk.Label(form, text="Context Budget", style="Section.TLabel").grid(row=0, column=0, columnspan=3, sticky=tk.W, pady=(0, 12))

        self.setting_max_file_chars_var = tk.StringVar()
        self.setting_max_total_context_chars_var = tk.StringVar()
        self.setting_max_context_files_var = tk.StringVar()
        self.setting_timeout_seconds_var = tk.StringVar()
        self.setting_max_workers_var = tk.StringVar()

        self._settings_row(form, "Single file context chars", self.setting_max_file_chars_var, "Maximum characters read from each attached file.", 1)
        self._settings_row(form, "Total task context chars", self.setting_max_total_context_chars_var, "Total character budget shared by all attached files.", 2)
        self._settings_row(form, "Folder file limit", self.setting_max_context_files_var, "Maximum text/code files collected from one folder attachment.", 3)
        self._settings_row(form, "Timeout seconds", self.setting_timeout_seconds_var, "Per-provider call timeout used by committee runs.", 4)
        self._settings_row(form, "Max workers", self.setting_max_workers_var, "Parallel model calls. Keep 1 for large local models.", 5)

        buttons = ttk.Frame(form, style="Panel.TFrame")
        buttons.grid(row=6, column=1, sticky=tk.W, pady=(14, 0))
        ttk.Button(buttons, text="Save Settings", command=self._save_settings).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Reload Values", command=lambda: self._load_settings_fields(True)).pack(side=tk.LEFT, padx=(8, 0))
        self.setting_save_status_var = tk.StringVar(value="")
        ttk.Label(buttons, textvariable=self.setting_save_status_var, style="Success.TLabel").pack(side=tk.LEFT, padx=(12, 0))
        form.columnconfigure(1, weight=1)

        note = tk.Text(shell, height=8, wrap=tk.WORD)
        note.pack(fill=tk.BOTH, expand=True, pady=(18, 0))
        self._style_text(note)
        self._replace_text(
            note,
            "Recommended starting point:\n"
            "- Single file context chars: 200000\n"
            "- Total task context chars: 300000\n"
            "- Folder file limit: 80\n\n"
            "For one large script, raise the single-file limit first. For a folder review, raise total task context gradually. "
            "Very large values can make local models slow or fail when their real context window is smaller than the requested pack.",
        )

    def _settings_row(self, parent: ttk.Frame, label: str, var: tk.StringVar, help_text: str, row: int) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=5)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky=tk.EW, pady=5, padx=(8, 8))
        ttk.Label(parent, text=help_text, style="Muted.TLabel").grid(row=row, column=2, sticky=tk.W, pady=5)

    def _build_log_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Log")
        self._remember_tab(tab, "System Log", "Background actions, connection tests, report loading, and run status.")
        self.log_text = tk.Text(tab, wrap=tk.WORD)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.log_text)

    def _row_entry(self, parent: ttk.Frame, label: str, var: tk.StringVar, row: int, show: str = "") -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
        ttk.Entry(parent, textvariable=var, show=show).grid(row=row, column=1, sticky=tk.EW, pady=4)

    def _style_listbox(self, widget: tk.Listbox) -> None:
        widget.configure(
            bg=self.colors["panel"],
            fg=self.colors["text"],
            selectbackground=self.colors["accent"],
            selectforeground="#FFFFFF",
            highlightthickness=1,
            highlightbackground=self.colors["line"],
            highlightcolor=self.colors["accent"],
            relief=tk.FLAT,
            activestyle="none",
        )

    def _style_text(self, widget: tk.Text) -> None:
        widget.configure(
            bg=self.colors["panel"],
            fg=self.colors["text"],
            insertbackground=self.colors["accent"],
            selectbackground=self.colors["accent"],
            selectforeground="#FFFFFF",
            highlightthickness=1,
            highlightbackground=self.colors["line"],
            highlightcolor=self.colors["accent"],
            relief=tk.FLAT,
            padx=10,
            pady=10,
        )

    def _refresh_all(self) -> None:
        self._refresh_providers()
        self._refresh_roles()
        self._refresh_tags()
        self._refresh_models()
        self._refresh_task_models()
        self._refresh_chat_models()
        self._populate_patch_models()
        self._refresh_autopilot_models()
        self._refresh_research_projects()
        self._load_settings_fields()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_lab_snapshot()
        self._refresh_report_index()
        self._refresh_stage_plan_ui()

    def _refresh_providers(self) -> None:
        self.provider_list.delete(0, tk.END)
        for name in sorted(self.config_data.get("providers", {})):
            self.provider_list.insert(tk.END, name)
        values = sorted(self.config_data.get("providers", {}))
        self.model_provider_combo["values"] = values
        if self.model_provider_var.get() in self.provider_model_cache:
            self._apply_model_name_values(self.model_provider_var.get())

    def _refresh_roles(self) -> None:
        self.role_list.delete(0, tk.END)
        self.model_roles_list.delete(0, tk.END)
        for name in sorted(self.config_data.get("roles", {})):
            self.role_list.insert(tk.END, name)
            self.model_roles_list.insert(tk.END, name)

    def _refresh_tags(self) -> None:
        if not hasattr(self, "model_tags_list"):
            return
        self.model_tags_list.delete(0, tk.END)
        tags = self.config_data.get("tags", {})
        for tag_id in sorted(tags):
            name = tags.get(tag_id, {}).get("name", tag_id)
            self.model_tags_list.insert(tk.END, f"{tag_id} | {name}")

    def _refresh_models(self) -> None:
        self.model_list.delete(0, tk.END)
        for name in sorted(self.config_data.get("models", {})):
            self.model_list.insert(tk.END, name)

    def _refresh_task_models(self) -> None:
        self.task_models_list.delete(0, tk.END)
        default_models = set(self.config_data.get("settings", {}).get("default_chat_models") or [])
        for name in sorted(self.config_data.get("models", {})):
            self.task_models_list.insert(tk.END, name)
        for idx in range(self.task_models_list.size()):
            if not default_models or self.task_models_list.get(idx) in default_models:
                self.task_models_list.selection_set(idx)

    def _refresh_chat_models(self) -> None:
        if not hasattr(self, "chat_models_list"):
            return
        self.chat_models_list.delete(0, tk.END)
        default_models = set(self.config_data.get("settings", {}).get("default_chat_models") or [])
        for name in sorted(self.config_data.get("models", {})):
            self.chat_models_list.insert(tk.END, name)
        for idx in range(self.chat_models_list.size()):
            if not default_models or self.chat_models_list.get(idx) in default_models:
                self.chat_models_list.selection_set(idx)

    def _refresh_autopilot_models(self) -> None:
        if not hasattr(self, "autopilot_models_list"):
            return
        selected = set(self.autopilot_config.get("models") or [])
        self.autopilot_models_list.delete(0, tk.END)
        for name in sorted(self.config_data.get("models", {})):
            self.autopilot_models_list.insert(tk.END, name)
        for idx in range(self.autopilot_models_list.size()):
            if self.autopilot_models_list.get(idx) in selected:
                self.autopilot_models_list.selection_set(idx)

    def _update_dashboard_state(self) -> None:
        if not hasattr(self, "provider_health_value_var"):
            return
        providers = self.config_data.get("providers", {})
        models = self.config_data.get("models", {})
        roles = self.config_data.get("roles", {})
        missing_provider_urls = [
            name for name, item in providers.items() if not str(item.get("base_url") or "").strip()
        ]
        broken_models = [
            name
            for name, item in models.items()
            if not item.get("provider") or item.get("provider") not in providers or not item.get("model")
        ]
        roleless_models = [name for name, item in models.items() if not item.get("roles")]
        remote_plain_keys = [
            name
            for name, item in providers.items()
            if not item.get("local") and str(item.get("api_key") or "").strip()
        ]
        health_failures = [
            str(item.get("provider") or "")
            for item in getattr(self, "last_health_results", [])
            if not item.get("ok")
        ]
        live_remote_aliases: List[str] = []
        live_local_aliases: List[str] = []
        if hasattr(self, "chat_models_list") and hasattr(self, "chat_dry_run_var") and not self.chat_dry_run_var.get():
            chat_aliases = self._selected_values(self.chat_models_list)
            live_remote_aliases.extend(self._remote_aliases(chat_aliases))
            live_local_aliases.extend(alias for alias in chat_aliases if alias not in live_remote_aliases)
        if hasattr(self, "task_models_list") and hasattr(self, "task_dry_run_var") and not self.task_dry_run_var.get():
            task_aliases = self._selected_values(self.task_models_list)
            task_remote = self._remote_aliases(task_aliases)
            live_remote_aliases.extend(task_remote)
            live_local_aliases.extend(alias for alias in task_aliases if alias not in task_remote)

        status_reasons: List[str] = []
        if missing_provider_urls:
            status_reasons.append(f"Missing provider URL: {', '.join(missing_provider_urls)}")
        if broken_models:
            status_reasons.append(f"Broken model wiring: {', '.join(broken_models)}")
        if remote_plain_keys:
            status_reasons.append(f"Plaintext API key saved in config: {', '.join(remote_plain_keys)}")
        if health_failures:
            status_reasons.append(f"Provider health failure: {', '.join(health_failures)}")
        if live_remote_aliases:
            status_reasons.append(f"Remote API live call selected: {', '.join(sorted(set(live_remote_aliases)))}")
        if live_local_aliases:
            status_reasons.append(f"Local live call selected: {', '.join(sorted(set(live_local_aliases)))}")

        issue_count = len(missing_provider_urls) + len(broken_models) + len(health_failures)
        if issue_count:
            safety = "WARNING"
            detail = "; ".join(status_reasons[:2])
            style_name = "Warn.TLabel"
        else:
            safety = "SAFE"
            detail = "No high-risk action is armed. Dry-run remains the default."
            style_name = "Ok.TLabel"
        if remote_plain_keys:
            safety = "WARNING"
            detail = f"Plaintext API key saved in config: {', '.join(remote_plain_keys)}. Prefer env var or runtime-only key."
            style_name = "Warn.TLabel"
        if live_local_aliases:
            safety = "LIVE CALLS"
            detail = "Live local model calls are enabled; no remote API cost for local providers."
            style_name = "Warn.TLabel"
        if live_remote_aliases:
            safety = "API LIVE"
            detail = f"Remote paid API calls can run: {', '.join(sorted(set(live_remote_aliases)))}."
            style_name = "Warn.TLabel"
        if status_reasons:
            detail = "; ".join(status_reasons)

        self.safety_value_var.set(safety)
        self.safety_detail_var.set(detail)
        self.header_status_var.set(safety)
        if hasattr(self, "header_status_detail_var"):
            self.header_status_detail_var.set(detail)
        self.safety_value_label.configure(style=style_name)
        self.header_status_label.configure(style=style_name)
        self.header_time_var.set(_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        self.provider_health_value_var.set(f"{len(providers)} provider(s)")
        self.provider_health_detail_var.set("URLs ready" if not missing_provider_urls else f"Missing URL: {', '.join(missing_provider_urls)}")
        self.model_health_value_var.set(f"{len(models)} model(s)")
        self.model_health_detail_var.set("All models wired" if not broken_models else f"Broken: {', '.join(broken_models)}")
        dry_label = "DRY RUN" if not (live_local_aliases or live_remote_aliases) else "LIVE CALLS"
        self.task_state_value_var.set(dry_label)
        if live_remote_aliases:
            self.task_state_detail_var.set("Remote API selected; usage may be billed")
        elif live_local_aliases:
            self.task_state_detail_var.set("Local models will be called")
        else:
            self.task_state_detail_var.set("Safe rehearsal mode")
        self.risk_state_value_var.set("LOCKED")
        self.risk_state_detail_var.set("No file writes")

        watch_lines = [
            "Layer 1 - Safety: provider reachability, model wiring, API-key exposure, and high-risk execution gates.",
            "Layer 2 - Action: failed tasks, missing configuration, role gaps, and model conflicts.",
            "Layer 3 - Evidence: committee report, raw model outputs, prompts, and trace files.",
            "Layer 4 - Optimization: failed samples, prompt versions, routing rules, and evaluation sets.",
            "",
            f"Configured roles: {len(roles)}. Roleless models: {len(roleless_models)}.",
        ]
        self._replace_text(self.watch_text, "\n".join(watch_lines))

    def _refresh_action_queue(self) -> None:
        if not hasattr(self, "action_list"):
            return
        providers = self.config_data.get("providers", {})
        models = self.config_data.get("models", {})
        roles = self.config_data.get("roles", {})
        self.action_items: List[Dict[str, str]] = []

        for name, item in providers.items():
            if not str(item.get("base_url") or "").strip():
                self.action_items.append(
                    {
                        "title": f"Provider `{name}` has no base URL",
                        "detail": "Fill the provider endpoint before assigning models to it.",
                    }
                )
            if not item.get("local") and item.get("api_key"):
                self.action_items.append(
                    {
                        "title": f"Provider `{name}` stores a plaintext API key",
                        "detail": "Recommended policy: use an environment variable or runtime-only key entry instead of saving secrets in config.",
                    }
                )
        for alias, item in models.items():
            if item.get("provider") not in providers:
                self.action_items.append(
                    {
                        "title": f"Model `{alias}` points to an unknown provider",
                        "detail": "Pick an existing provider or create the provider first.",
                    }
                )
            if not item.get("model"):
                self.action_items.append(
                    {
                        "title": f"Model `{alias}` has no model name",
                        "detail": "Use Discover Models or type the exact remote/local model identifier.",
                    }
                )
            missing_roles = [role for role in item.get("roles", []) if role not in roles]
            if missing_roles:
                self.action_items.append(
                    {
                        "title": f"Model `{alias}` references missing role(s)",
                        "detail": ", ".join(missing_roles),
                    }
                )
            if not item.get("roles"):
                self.action_items.append(
                    {
                        "title": f"Model `{alias}` has no assigned role",
                        "detail": "A committee member needs at least one role, such as planner, reviewer, debugger, or quant_reviewer.",
                    }
                )
        for item in getattr(self, "last_health_results", []):
            if item.get("ok"):
                continue
            provider = str(item.get("provider") or "unknown")
            self.action_items.append(
                {
                    "title": f"Provider `{provider}` failed health check",
                    "detail": (
                        f"Error: {item.get('error') or '(no raw error)'}\n\n"
                        f"Diagnosis: {item.get('diagnosis') or 'No diagnosis available.'}"
                    ),
                }
            )
        try:
            queue = self._patch_plan_store().read_latest_work_order_queue()
        except Exception:
            queue = {}
        if queue:
            queue_status = str(queue.get("status") or "unknown")
            dossier = self._patch_plan_store().build_work_order_queue_dossier(
                queue,
                target_version=str(self.autopilot_target_version_var.get() or ""),
                title="Phoenix queue action summary",
            )
            if queue_status not in {"completed", "empty"}:
                detail_lines = [
                    f"Queue: {queue.get('queue_id')}",
                    f"Status: {queue_status}",
                    f"Readiness: {dossier.get('readiness')}",
                    f"Completion: {dossier.get('completion_percent')}%",
                    f"Evidence items: {dossier.get('evidence_count', 0)}",
                    f"Next action: {queue.get('next_action') or '(none)'}",
                    "",
                    "Tasks:",
                ]
                for task in queue.get("items") or []:
                    blockers = "; ".join(task.get("blockers") or [])
                    suffix = f" | blocker: {blockers}" if blockers else ""
                    detail_lines.append(
                        f"- #{task.get('position')} {task.get('status')} {task.get('work_order_id')} "
                        f"attempts={task.get('attempts', 0)} retries={task.get('retry_count', 0)}{suffix}"
                    )
                    if task.get("skip_reason"):
                        detail_lines.append(f"  skip: {task.get('skip_reason')}")
                    if task.get("memory_summary"):
                        detail_lines.append(f"  memory: {task.get('memory_summary')}")
                    if task.get("eval_regression_summary"):
                        detail_lines.append(f"  eval: {task.get('eval_regression_summary')}")
                actions = dossier.get("recommended_actions") or []
                if actions:
                    detail_lines.extend(["", "Recommended actions:"])
                    detail_lines.extend(f"- {item}" for item in actions)
                self.action_items.append(
                    {
                        "title": f"Work Order Queue is {queue_status}",
                        "detail": "\n".join(detail_lines),
                    }
                )
        if not self.action_items:
            self.action_items.append(
                {
                    "title": "No urgent action",
                    "detail": "The console found no blocking configuration issue. You can run a dry review or test providers.",
                }
            )

        self.action_list.delete(0, tk.END)
        for item in self.action_items:
            self.action_list.insert(tk.END, item["title"])
        self.action_list.selection_clear(0, tk.END)
        self.action_list.selection_set(0)
        self._show_selected_action()

    def _show_selected_action(self) -> None:
        if not hasattr(self, "action_detail_text"):
            return
        sel = self.action_list.curselection()
        if not sel:
            return
        item = self.action_items[sel[0]]
        detail = f"# {item['title']}\n\n{item['detail']}\n\nRecommended next step: open the relevant configuration tab, fix it, then refresh the dashboard."
        self._replace_text(self.action_detail_text, detail)

    def _refresh_lab_snapshot(self) -> None:
        if not hasattr(self, "lab_text"):
            return
        roles = self.config_data.get("roles", {})
        models = self.config_data.get("models", {})
        settings = self.config_data.get("settings", {})
        prompt_lines = ["# Prompt And Evaluation Backlog", ""]
        prompt_lines.extend(
            [
                "- Add failure samples from real runs.",
                "- Version role prompts before major changes.",
                "- Build a small eval set for strategy review, code review, and debugging.",
                "- Track disagreements between local and online models.",
            ]
        )
        prompt_lines.extend(["", f"Current role prompts: {len(roles)}", f"Current committee members: {len(models)}"])
        self._replace_text(self.lab_text, "\n".join(prompt_lines))

        routing_lines = [
            "# Routing Strategy Snapshot",
            "",
            f"Orchestrator model: `{settings.get('orchestrator_model') or 'auto planner role'}`",
            f"Synthesizer model: `{settings.get('synthesizer_model') or 'rule-based report'}`",
            "",
            "## Model role map",
            "",
        ]
        for alias, item in sorted(models.items()):
            routing_lines.append(f"- `{alias}` -> `{item.get('provider')}` / `{item.get('model')}` / roles: {', '.join(item.get('roles') or []) or 'none'}")
        self._replace_text(self.routing_text, "\n".join(routing_lines))

    def _replace_text(self, widget: tk.Text, value: str) -> None:
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)

    def _append_text(self, widget: tk.Text, value: str) -> None:
        widget.insert(tk.END, value)
        widget.see(tk.END)

    def _selected_from(self, listbox: tk.Listbox) -> str:
        sel = listbox.curselection()
        return listbox.get(sel[0]) if sel else ""

    def _selected_values(self, listbox: tk.Listbox) -> List[str]:
        return [listbox.get(i) for i in listbox.curselection()]

    def _remote_aliases(self, aliases: List[str]) -> List[str]:
        providers = self.config_data.get("providers", {})
        models = self.config_data.get("models", {})
        remote: List[str] = []
        for alias in aliases:
            provider_id = models.get(alias, {}).get("provider")
            if provider_id and not providers.get(provider_id, {}).get("local", False):
                remote.append(alias)
        return remote

    def _config_file_mtime(self, path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    def _open_config(self) -> None:
        path = filedialog.askopenfilename(
            title="Open committee config",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        self.config_path = Path(path)
        self.config_path_var.set(str(self.config_path))
        self.config_data = load_config(self.config_path)
        self.config_mtime = self._config_file_mtime(self.config_path)
        self._refresh_all()
        self._log(f"Opened config: {self.config_path}")

    def _reload_config(self) -> None:
        self.config_path = Path(self.config_path_var.get()).expanduser()
        self.config_data = load_config(self.config_path)
        self.config_mtime = self._config_file_mtime(self.config_path)
        self._refresh_all()
        self._log(f"Reloaded config: {self.config_path}")

    def _reload_config_if_changed(self) -> bool:
        path = Path(self.config_path_var.get()).expanduser()
        current_mtime = self._config_file_mtime(path)
        if current_mtime and current_mtime > self.config_mtime + 0.001:
            self.config_path = path
            self.config_data = load_config(self.config_path)
            self.config_mtime = current_mtime
            self._refresh_all()
            self._log(f"Config changed on disk; reloaded: {self.config_path}")
            return True
        return False

    def _save_config(self) -> None:
        self.config_path = Path(self.config_path_var.get()).expanduser()
        save_config(self.config_data, self.config_path)
        self.config_mtime = self._config_file_mtime(self.config_path)
        self._log(f"Saved config: {self.config_path}")

    def _load_settings_fields(self, announce: bool = False) -> None:
        if not hasattr(self, "setting_max_file_chars_var"):
            return
        settings = self.config_data.setdefault("settings", {})
        self.setting_max_file_chars_var.set(str(settings.get("max_file_chars", 200000)))
        self.setting_max_total_context_chars_var.set(str(settings.get("max_total_context_chars", 300000)))
        self.setting_max_context_files_var.set(str(settings.get("max_context_files", 80)))
        self.setting_timeout_seconds_var.set(str(settings.get("timeout_seconds", 240)))
        self.setting_max_workers_var.set(str(settings.get("max_workers", 1)))
        if announce and hasattr(self, "setting_save_status_var"):
            stamp = _dt.datetime.now().strftime("%H:%M:%S")
            self.setting_save_status_var.set(f"Reloaded from config at {stamp}")

    def _positive_int_from_setting(self, var: tk.StringVar, label: str) -> int:
        raw = var.get().strip()
        try:
            value = int(raw)
        except ValueError as exc:
            raise ValueError(f"{label} must be a whole number.") from exc
        if value <= 0:
            raise ValueError(f"{label} must be greater than 0.")
        return value

    def _split_setting_list(self, value: str) -> List[str]:
        parts = value.replace(";", "\n").replace(",", "\n").splitlines()
        return [part.strip() for part in parts if part.strip()]

    def _save_settings(self) -> None:
        try:
            max_file_chars = self._positive_int_from_setting(self.setting_max_file_chars_var, "Single file context chars")
            max_total_context_chars = self._positive_int_from_setting(self.setting_max_total_context_chars_var, "Total task context chars")
            max_context_files = self._positive_int_from_setting(self.setting_max_context_files_var, "Folder file limit")
            timeout_seconds = self._positive_int_from_setting(self.setting_timeout_seconds_var, "Timeout seconds")
            max_workers = self._positive_int_from_setting(self.setting_max_workers_var, "Max workers")
        except ValueError as exc:
            messagebox.showerror("Invalid settings", str(exc))
            return
        if max_total_context_chars < max_file_chars:
            if not messagebox.askyesno(
                "Context budget check",
                "Total task context chars is smaller than single file context chars. A large single file may still be truncated by the total budget.\n\nSave anyway?",
            ):
                return
        settings = self.config_data.setdefault("settings", {})
        settings["max_file_chars"] = max_file_chars
        settings["max_total_context_chars"] = max_total_context_chars
        settings["max_context_files"] = max_context_files
        settings["timeout_seconds"] = timeout_seconds
        settings["max_workers"] = max_workers
        self._save_config()
        self._update_dashboard_state()
        self._refresh_lab_snapshot()
        stamp = _dt.datetime.now().strftime("%H:%M:%S")
        if hasattr(self, "setting_save_status_var"):
            self.setting_save_status_var.set(
                f"Saved at {stamp}: file {max_file_chars}, total {max_total_context_chars}, folder {max_context_files}"
            )
        self._log(
            "Saved settings: "
            f"max_file_chars={max_file_chars}, "
            f"max_total_context_chars={max_total_context_chars}, "
            f"max_context_files={max_context_files}, "
            f"timeout_seconds={timeout_seconds}, "
            f"max_workers={max_workers}"
        )

    def _stage_plan_id_from_config(self) -> str:
        configured = str(self.autopilot_config.get("stage_plan_id") or "").strip()
        if configured:
            return configured
        target = str(self.autopilot_config.get("target_version") or "v1.0").strip() or "v1.0"
        return f"{target}-autonomous-rd-loop"

    def _load_stage_plan_snapshot(self) -> Dict[str, Any]:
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

    def _latest_stage_plan_gate(self, progress: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for record in reversed(progress):
            if record.get("event_type") == "autopilot_cycle":
                return record
        return None

    def _latest_stage_plan_work_order(self, progress: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for record in reversed(progress):
            if record.get("event_type") == "patch_work_order_created":
                return record
        return None

    def _stage_plan_readiness(self, snapshot: Dict[str, Any]) -> Dict[str, Any]:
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
        deepseek_gate_ok = bool(latest_details.get("deepseek_ok") and latest_details.get("committee_ok") and verification_ok)
        ui_visible = hasattr(self, "stage_plan_status_text") and hasattr(self, "home_stage_plan_value_var")
        loop_controls = hasattr(PhoenixAutopilot, "run_loop") and hasattr(PhoenixAutopilot, "request_stop")
        git_checkpoint_controls = hasattr(PhoenixAutopilot, "_git_checkpoint") and hasattr(PhoenixAutopilot, "_safe_git_checkpoint_path")
        git_checkpoint_preview = hasattr(PhoenixAutopilot, "preview_git_checkpoint")
        items = [
            {
                "name": "Stage-plan records",
                "status": "Done" if snapshot.get("ok") and active_stage else "Missing",
                "note": "Local objective, active stage, and blocker state are readable." if snapshot.get("ok") else snapshot.get("error", ""),
            },
            {
                "name": "Autopilot evidence",
                "status": "Partial" if progress else "Missing",
                "note": "One-cycle gate evidence exists; full implementation loop is still pending." if progress else "No Autopilot progress event has been recorded.",
            },
            {
                "name": "DeepSeek gate",
                "status": "Done" if deepseek_gate_ok else ("Partial" if latest_details.get("deepseek_ok") else "Missing"),
                "note": "Latest gate passed with DeepSeek and local verification." if deepseek_gate_ok else "No passing DeepSeek acceptance gate found in the stage plan.",
            },
            {
                "name": "UI visibility",
                "status": "Done" if ui_visible else "Missing",
                "note": "Home and Autopilot show objective, progress, next action, and blockers." if ui_visible else "Stage-plan state is not visible in the UI.",
            },
            {
                "name": "Rollback/git checkpoint",
                "status": "Done" if git_checkpoint_controls and git_checkpoint_preview else ("Partial" if git_checkpoint_controls else "Missing"),
                "note": "Commit/tag controls and a no-write preview are available." if git_checkpoint_preview else ("Phoenix-controlled commit/tag controls exist; preview UX is still pending." if git_checkpoint_controls else "Final tag and Phoenix-controlled checkpoint flow are not implemented in the UI yet."),
            },
            {
                "name": "Stop/resume loop",
                "status": "Done" if loop_controls and hasattr(PhoenixAutopilot, "load_loop_state") else ("Partial" if loop_controls else "Missing"),
                "note": "Loop state plus Start/Stop/Resume controls are implemented; pressure testing remains a release practice." if loop_controls else "Autopilot is still a single-cycle controller; scheduled stop/resume is pending.",
            },
            {
                "name": "Patch work order",
                "status": "Done" if latest_work_order else ("Partial" if hasattr(PhoenixAutopilot, "create_patch_work_order") else "Missing"),
                "note": "Latest stage-plan work order is recorded." if latest_work_order else "Phoenix can create a local Patch Lab work order; click Create Patch Work Order to record one.",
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

    def _format_stage_plan_status(self, snapshot: Dict[str, Any], readiness: Dict[str, Any]) -> str:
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
        target = str((snapshot.get("plan") or {}).get("target_version") or self.autopilot_config.get("target_version") or "v1.0")
        self.home_stage_plan_value_var.set(f"{target} readiness {readiness.get('percent')}%")
        self.home_stage_plan_detail_var.set(
            f"{active_stage.get('title', 'No active stage')} is {active_stage.get('status', 'unknown')}; "
            f"blockers {len(open_blockers)}; next: {state.get('next_action')}"
        )

    def _load_autopilot_fields(self) -> None:
        if not hasattr(self, "autopilot_stage_var"):
            return
        self.autopilot_config = load_autopilot_config(self.autopilot_config_path)
        self.autopilot_stage_var.set(str(self.autopilot_config.get("active_stage") or "v0.4"))
        self.autopilot_target_var.set(str(self.autopilot_config.get("target_version") or "v1.0"))
        self.autopilot_max_cycles_var.set(str(self.autopilot_config.get("max_cycles_per_start") or 1))
        self.autopilot_deepseek_key_file_var.set(str(self.autopilot_config.get("deepseek_key_file") or "deepseek_api_key.txt"))
        self.autopilot_allow_remote_var.set(bool(self.autopilot_config.get("allow_remote_calls", True)))
        self.autopilot_require_deepseek_var.set(bool(self.autopilot_config.get("require_deepseek", True)))
        self.autopilot_allow_git_commit_var.set(bool(self.autopilot_config.get("allow_git_commit", False)))
        self.autopilot_allow_git_tag_var.set(bool(self.autopilot_config.get("allow_git_tag", False)))
        self.autopilot_patch_loop_enabled_var.set(bool(self.autopilot_config.get("patch_loop_enabled", False)))
        self.autopilot_patch_loop_max_var.set(str(self.autopilot_config.get("patch_loop_max_iterations") or 1))
        self.autopilot_patch_loop_allow_apply_var.set(bool(self.autopilot_config.get("patch_loop_allow_apply", False)))
        self.autopilot_patch_loop_require_approval_var.set(bool(self.autopilot_config.get("patch_loop_require_approval", True)))
        self.autopilot_patch_loop_auto_repair_var.set(bool(self.autopilot_config.get("patch_loop_auto_repair", True)))
        self.autopilot_patch_loop_repair_max_var.set(str(self.autopilot_config.get("patch_loop_max_repair_attempts") or 1))
        self.autopilot_patch_loop_semantic_review_var.set(bool(self.autopilot_config.get("patch_loop_semantic_review_required", True)))
        self.autopilot_patch_loop_verify_var.set(str(self.autopilot_config.get("patch_loop_verify_command") or ""))
        checkpoint_paths = self.autopilot_config.get("git_checkpoint_paths") or []
        if isinstance(checkpoint_paths, str):
            self.autopilot_git_paths_var.set(checkpoint_paths)
        else:
            self.autopilot_git_paths_var.set(", ".join(str(item) for item in checkpoint_paths))
        self.autopilot_git_commit_message_var.set(str(self.autopilot_config.get("git_commit_message") or "chore: phoenix autopilot checkpoint"))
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

    def _autopilot_selected_models(self) -> List[str]:
        if not hasattr(self, "autopilot_models_list"):
            return []
        return [self.autopilot_models_list.get(idx) for idx in self.autopilot_models_list.curselection()]

    def _latest_patch_loop_result(self) -> Dict[str, Any]:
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

    def _refresh_semantic_gate_panel(self, result: Optional[Dict[str, Any]] = None) -> None:
        if not hasattr(self, "autopilot_semantic_gate_text"):
            return
        loop_result: Dict[str, Any]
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

    def _save_autopilot_settings(self) -> bool:
        try:
            max_cycles = self._positive_int_from_setting(self.autopilot_max_cycles_var, "Max cycles per start")
            patch_loop_max = self._positive_int_from_setting(self.autopilot_patch_loop_max_var, "Patch loop max")
            repair_attempts = self._positive_int_from_setting(self.autopilot_patch_loop_repair_max_var, "Repair attempts")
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
        config["git_commit_message"] = self.autopilot_git_commit_message_var.get().strip() or "chore: phoenix autopilot checkpoint"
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

    def _preview_autopilot_checkpoint(self) -> None:
        if not self._save_autopilot_settings():
            return
        try:
            preview = self._autopilot_runner().preview_git_checkpoint()
        except Exception as exc:
            messagebox.showerror("Git checkpoint preview failed", str(exc))
            return
        self._replace_text(self.autopilot_status_text, self._format_git_checkpoint_preview(preview))

    def _format_git_checkpoint_preview(self, preview: Dict[str, Any]) -> str:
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

    def _release_preflight_result(self, version: str) -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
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
            lines.extend(["", "Result: release gate failed. No official release tag should have been created by this run."])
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

    def _autopilot_runner(self) -> PhoenixAutopilot:
        self._with_runtime_keys()
        return PhoenixAutopilot(
            root=Path(__file__).resolve().parent,
            committee_config=self._config_with_runtime_keys(),
            committee_config_path=self.config_path,
            autopilot_config=dict(self.autopilot_config),
        )

    def _deepseek_provider_ids(self) -> List[str]:
        providers = self.config_data.get("providers", {})
        ids: List[str] = []
        for name, provider in providers.items():
            marker = f"{name} {provider.get('base_url', '')}".lower()
            if "deepseek" in marker:
                ids.append(name)
        return ids

    def _deepseek_model_aliases(self) -> List[str]:
        aliases: List[str] = []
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

        def work() -> Dict[str, Any]:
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

    def _create_patch_work_order(self) -> None:
        if not self._save_autopilot_settings():
            return

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
            return self._autopilot_runner().skip_work_order_queue_task(reason=reason.strip() or "Skipped from Phoenix GUI.")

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

        def work() -> Dict[str, Any]:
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
                "if the saved controls explicitly allow it.\n\n"
                + repair_note,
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

        def work() -> Dict[str, Any]:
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

        def work() -> Dict[str, Any]:
            return self._autopilot_runner().run_cycle()

        self._replace_text(self.autopilot_status_text, "Autopilot cycle running...\n\nDeepSeek may be called if selected and remote calls are enabled.")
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

        def work() -> Dict[str, Any]:
            runner = self._autopilot_runner()
            return runner.run_loop(resume=resume)

        action = "resuming" if resume else "starting"
        self._replace_text(
            self.autopilot_status_text,
            f"Autopilot loop {action}...\n\n"
            "Stop Loop will request a safe stop after the current cycle finishes.",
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

    def _refresh_research_projects(self) -> None:
        if not hasattr(self, "research_project_list"):
            return
        projects = self.research_store.list_projects()
        self.research_projects_cache = projects
        self.research_project_list.delete(0, tk.END)
        for project in projects:
            counts = ""
            try:
                summary = self.research_store.project_summary(str(project.get("project_id")))
                counts = (
                    f" | E:{summary['counts']['evidence']} H:{summary['counts']['hypotheses']} "
                    f"D:{summary['counts']['decisions']} F:{summary['counts']['failures']} T:{summary['counts']['eval_cases']}"
                )
            except Exception:
                pass
            self.research_project_list.insert(tk.END, f"{project.get('title')} | {project.get('project_id')}{counts}")

    def _active_research_project_id(self) -> str:
        project_id = str(getattr(self, "current_research_project_id", "") or "")
        if not project_id:
            raise ValueError("Select or create a research project first.")
        return project_id

    def _load_selected_research_project(self) -> None:
        if not hasattr(self, "research_project_list"):
            return
        sel = self.research_project_list.curselection()
        if not sel:
            return
        projects = getattr(self, "research_projects_cache", [])
        if sel[0] >= len(projects):
            return
        project = projects[sel[0]]
        self.current_research_project_id = str(project.get("project_id") or "")
        self.research_title_var.set(str(project.get("title") or ""))
        self.research_question_var.set(str(project.get("question") or ""))
        self.research_tags_var.set(", ".join(project.get("tags") or []))
        self.research_active_var.set(f"Active project: {self.current_research_project_id}")
        self._research_refresh_summary()

    def _research_new_project(self) -> None:
        try:
            tags = [item.strip() for item in self.research_tags_var.get().split(",") if item.strip()]
            project = self.research_store.create_project(
                title=self.research_title_var.get(),
                question=self.research_question_var.get(),
                tags=tags,
            )
        except Exception as exc:
            messagebox.showerror("Create research project failed", str(exc))
            return
        self.current_research_project_id = str(project["project_id"])
        self.research_active_var.set(f"Active project: {self.current_research_project_id}")
        self._refresh_research_projects()
        self._research_refresh_summary()

    def _research_add_hypothesis(self) -> None:
        try:
            project_id = self._active_research_project_id()
            record = self.research_store.add_hypothesis(project_id, self.research_hypothesis_text.get("1.0", tk.END))
        except Exception as exc:
            messagebox.showerror("Add hypothesis failed", str(exc))
            return
        self.research_hypothesis_text.delete("1.0", tk.END)
        self._research_refresh_summary(f"Added hypothesis: {record['id']}")

    def _research_add_evidence(self) -> None:
        try:
            project_id = self._active_research_project_id()
            record = self.research_store.add_evidence(
                project_id,
                summary=self.research_evidence_text.get("1.0", tk.END),
                source_type="note",
            )
        except Exception as exc:
            messagebox.showerror("Add evidence failed", str(exc))
            return
        self.research_evidence_text.delete("1.0", tk.END)
        self._research_refresh_summary(f"Added evidence: {record['id']}")

    def _research_add_decision(self) -> None:
        try:
            project_id = self._active_research_project_id()
            record = self.research_store.add_decision(
                project_id,
                decision=self.research_decision_text.get("1.0", tk.END),
                rationale="Recorded from Phoenix Research tab.",
            )
        except Exception as exc:
            messagebox.showerror("Add decision failed", str(exc))
            return
        self.research_decision_text.delete("1.0", tk.END)
        self._research_refresh_summary(f"Added decision: {record['id']}")

    def _research_add_failure(self) -> None:
        text = self.research_failure_text.get("1.0", tk.END).strip()
        try:
            project_id = self._active_research_project_id()
            record = self.research_store.add_failure(
                project_id,
                task="Manual failed sample",
                output=text,
                reason="Captured from Phoenix Research tab.",
            )
        except Exception as exc:
            messagebox.showerror("Add failure failed", str(exc))
            return
        self.research_failure_id_var.set(record["id"])
        self.research_failure_text.delete("1.0", tk.END)
        self._research_refresh_summary(f"Added failure: {record['id']}")

    def _research_failure_to_eval(self) -> None:
        try:
            project_id = self._active_research_project_id()
            record = self.research_store.add_eval_case_from_failure(project_id, self.research_failure_id_var.get().strip())
        except Exception as exc:
            messagebox.showerror("Create eval case failed", str(exc))
            return
        self._research_refresh_summary(f"Created eval case: {record['id']}")

    def _research_attach_latest_report(self) -> None:
        path = self._latest_report()
        if not path:
            messagebox.showinfo("No report", "No latest report was found under runs/.")
            return
        try:
            project_id = self._active_research_project_id()
            record = self.research_store.add_evidence(
                project_id,
                summary=f"Committee report: {path.parent.name}",
                source_type="report",
                source_path=str(path),
            )
        except Exception as exc:
            messagebox.showerror("Attach report failed", str(exc))
            return
        self._research_refresh_summary(f"Attached latest report as evidence: {record['id']}")

    def _research_refresh_summary(self, banner: str = "") -> None:
        if not hasattr(self, "research_summary_text"):
            return
        try:
            project_id = self._active_research_project_id()
            summary = self.research_store.project_summary(project_id)
            change = self.research_store.explain_decision_change(project_id)
        except Exception as exc:
            self._replace_text(self.research_summary_text, str(exc))
            return
        project = summary["project"]
        counts = summary["counts"]
        failures = self.research_store.read_records(project_id, "failures")[-5:]
        eval_cases = self.research_store.read_records(project_id, "eval_cases")[-5:]
        lines = []
        if banner:
            lines.extend([banner, ""])
        lines.extend(
            [
                f"Project: {project.get('title')}",
                f"Question: {project.get('question')}",
                f"ID: {project_id}",
                "",
                "Counts:",
                f"- Hypotheses: {counts['hypotheses']}",
                f"- Evidence: {counts['evidence']}",
                f"- Decisions: {counts['decisions']}",
                f"- Failures: {counts['failures']}",
                f"- Eval cases: {counts['eval_cases']}",
                "",
                "Decision change:",
                change,
                "",
                "Recent failures:",
            ]
        )
        lines.extend([f"- {item.get('id')}: {item.get('reason') or item.get('task')}" for item in failures] or ["- none"])
        lines.append("")
        lines.append("Recent eval cases:")
        lines.extend([f"- {item.get('id')}: from {item.get('source_failure_id')}" for item in eval_cases] or ["- none"])
        self._replace_text(self.research_summary_text, "\n".join(lines))
        self._refresh_research_projects()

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

    def _patch_target_files(self) -> List[str]:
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

    def _on_patch_diff_changed(self, _event: Optional[tk.Event] = None) -> None:
        self.patch_diff_check_ok = False
        self.patch_last_diff_check_result = {}
        if hasattr(self, "patch_approved_var") and self.patch_approved_var.get():
            self.patch_approved_var.set(False)
        self._update_patch_apply_state()

    def _set_patch_review_busy(self, busy: bool) -> None:
        self.patch_review_running = bool(busy)
        if hasattr(self, "patch_review_button"):
            self.patch_review_button.configure(state=tk.DISABLED if busy else tk.NORMAL)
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
        parts: List[str] = []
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

    def _update_patch_run_progress(self, event: Dict[str, Any]) -> None:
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

    def _patch_progress_callback(self, event: Dict[str, Any]) -> None:
        def apply(payload: Dict[str, Any]) -> None:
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
        busy = bool(getattr(self, "patch_review_running", False))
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
                self.patch_plan_drop_zone.configure(text="Install tkinterdnd2 to enable drag/drop; Attach Plans works now.")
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
        paths: List[str] = []
        notes: List[str] = []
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

    def _patch_plan_context_files(self) -> tuple[List[str], List[str]]:
        if not self.patch_plan_attachments:
            return [], []
        return collect_context_paths(self.patch_plan_attachments, max_files=self._max_context_files())

    def _patch_input_check_report(
        self,
        *,
        requirement: str,
        target_files: List[str],
        target_context_files: List[str],
        plan_context_files: List[str],
        context_notes: List[str],
        models: List[str],
        errors: List[str],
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

    def _patch_apply_work_order_inputs(self, work_order: Dict[str, Any]) -> Dict[str, Any]:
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

    def _format_patch_work_order_loaded(self, work_order: Dict[str, Any], inputs: Dict[str, Any]) -> str:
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

    def _patch_relative_target_files(self, files: Iterable[str]) -> List[str]:
        return self._patch_workflow().relative_paths(files)

    def _patch_context_files(self, files: Iterable[str]) -> tuple[List[str], List[str]]:
        expanded, notes = collect_context_paths(files, max_files=self._max_context_files())
        return expanded, notes

    def _patch_allowed_target_list(self) -> List[str]:
        return list(getattr(self, "patch_allowed_relative_paths", []) or [])

    def _refresh_patch_task_plan_status(self) -> None:
        if not hasattr(self, "patch_task_plan_status_var"):
            return
        path = str(getattr(self, "patch_task_plan_path", "") or "")
        stage_id = str(getattr(self, "patch_task_plan_stage_id", "") or "")
        if not path:
            self.patch_task_plan_status_var.set("Task Plan: none")
            return
        self.patch_task_plan_status_var.set(f"Task Plan: {Path(path).name} / {stage_id or 'no stage'}")

    def _patch_provider_health_for_models(self, models: Iterable[str]) -> Optional[Dict[str, Dict[str, Any]]]:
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
        provider_health: Dict[str, Dict[str, Any]] = {}
        for item in health_results:
            if not isinstance(item, dict):
                continue
            provider = str(item.get("provider") or "")
            if provider and provider in selected_providers:
                provider_health[provider] = {"ok": bool(item.get("ok")), "required": True}
        return provider_health or None

    def _prepare_task_plan_patch_stage(self, models: List[str]) -> bool:
        path = str(getattr(self, "patch_task_plan_path", "") or "")
        if not path:
            return True
        self._update_patch_run_progress({"stage": "gate", "status": "running", "message": "Checking task plan and repository state."})
        try:
            plan = load_task_plan(path)
        except Exception as exc:
            self._patch_set_status(f"# Task Plan Gate Blocked\n\nCould not load task plan: {exc}")
            self._update_patch_run_progress({"stage": "gate", "status": "blocked", "message": f"Could not load task plan: {exc}"})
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
            self._update_patch_run_progress({"stage": "gate", "status": "blocked", "message": "; ".join(gate.blockers[:2])})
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
        self._update_patch_run_progress({"stage": "gate", "status": "ok", "message": "Execution gate passed and stage claimed."})
        return True

    def _record_task_plan_patch_result(self, patch_result: Dict[str, Any]) -> None:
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

    def _patch_allowed_target_set(self) -> set[str]:
        return set(self._patch_allowed_target_list())

    def _patch_prepare_allowed_targets(self) -> List[str]:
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
            folder_targets = [path for path in files if Path(path).expanduser().is_dir()]
            if folder_targets:
                raise ValueError("No supported text/code files were found in the selected folder target.")
            allowed = self._patch_relative_target_files(files)
        self.patch_allowed_relative_paths = list(allowed)
        return allowed

    def _patch_ensure_session(self, requirement: str = "", selected_paths: Optional[Iterable[str]] = None) -> str:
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

    def _patch_record_event(self, event: str, payload: Optional[Dict[str, Any]] = None) -> None:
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
    ) -> Dict[str, Any]:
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

    def _patch_manifest_status(self, manifest: Dict[str, Any]) -> str:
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

    def _active_patch_work_order_summary(self) -> Dict[str, str]:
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
        manifest: Dict[str, Any],
        *,
        review_status: str = "not_requested",
        apply_result: Optional[Dict[str, Any]] = None,
        verify_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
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

    def _patch_pipeline_status(self, pipeline: Dict[str, Any]) -> str:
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

    def _patch_enforce_allowed_targets(self, result: PatchApplyResult) -> PatchApplyResult:
        allowed = self._patch_allowed_target_set()
        if not result.ok or not allowed:
            return result
        touched = set(result.touched_files or [])
        outside = sorted(touched - allowed)
        if outside:
            result.ok = False
            result.message = (
                "Patch touches files outside the selected review scope:\n"
                + "\n".join(f"- {path}" for path in outside)
            )
        return result

    def _patch_model_default_aliases(self) -> List[str]:
        remote_first = ["deepseek_v4_pro_remote"]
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

    def _selected_patch_model_aliases(self) -> List[str]:
        if not hasattr(self, "patch_models_list"):
            return []
        return [self.patch_models_list.get(i) for i in self.patch_models_list.curselection()]

    def _patch_models(self) -> List[str]:
        selected = self._selected_patch_model_aliases()
        if selected:
            return selected
        return self._patch_model_default_aliases()

    def _patch_runner_config(self, models: List[str]) -> Dict[str, Any]:
        config = self._config_with_runtime_keys()
        if models:
            settings = dict(config.get("settings", {}))
            settings["orchestrator_model"] = models[0]
            config["settings"] = settings
        return config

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
        errors: List[str] = []
        if not requirement:
            errors.append("Requirement is empty. Replace the placeholder with the actual goal or the exact plan section to execute.")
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
            "Editable files relative to allowed root:\n"
            + "".join(f"- {path}\n" for path in relative_files)
            + "\n"
            "Attached plan/evidence files are context only and must not be modified:\n"
            + ("".join(f"- {path}\n" for path in plan_context_files) if plan_context_files else "- (none; use Requirement only)\n")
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

        def work() -> Dict[str, str]:
            runner = CommitteeRunner(self._patch_runner_config(models), self.config_path)
            payload = runner.run(task=task, mode="plan", model_aliases=[lead_model], files=context_files + plan_context_files, dry_run=False)
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8", errors="replace")
            return {
                "text": f"{input_report}\n\n---\nReport: {report_path}\n\n{report}",
                "report_path": str(report_path),
                "report": report,
                "lead_model": lead_model,
            }

        self._patch_set_status(input_report + f"\n\nLead model planning: {lead_model}")
        self._run_background("Patch controller plan", work, target_text=self.patch_status_text, on_finish=self._after_patch_controller_plan)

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
            messagebox.showerror("Missing plan", "Click Plan first, review the generated controller plan, then click Start.")
            return
        self._patch_generate_proposal(auto_review=True)

    def _patch_generate_proposal(self, auto_review: bool = False) -> None:
        self._reset_patch_run_progress("Checking Patch Lab inputs.")
        requirement = self._patch_requirement_value()
        files = self._patch_target_files()
        errors: List[str] = []
        if not requirement:
            errors.append("Requirement is empty. Replace the placeholder with a short instruction, even when a plan file is attached.")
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
        metadata: Dict[str, Any] = {"models": models, "source": "work_order" if active_work_order else "proposal"}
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
        confirmed_plan_note = (
            "Controller plan confirmed by the user:\n"
            f"{confirmed_plan}\n\n"
            if confirmed_plan
            else ""
        )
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
            "Editable files relative to allowed root:\n"
            + "".join(f"- {path}\n" for path in relative_files)
            + "\n"
            "Attached plan/evidence files are context only and must not be modified:\n"
            + ("".join(f"- {path}\n" for path in plan_context_files) if plan_context_files else "- (none; use Requirement only)\n")
            + "\n"
            f"Requirement:\n{requirement}\n\n"
            "Return sections:\n"
            "1. Plan source recognized\n"
            "2. Minimal implementation notes\n"
            "3. Patch Payload as one fenced ```json block with `phoenix_patch_task_queue_v1` for staged multi-file refactors, `phoenix_function_patch_v1` for Python function replacement, `phoenix_config_edit_v1` for JSON/YAML parser edits, `phoenix_text_block_edit_v1` for document section/block edits, `phoenix_whole_file_replace_v1` for generated large files or complete file rewrites, `phoenix_structured_edit_v1` for single-line or small exact block edits, otherwise one fenced ```diff block. Diff fallback must start with `diff --git`, include `--- a/...` and `+++ b/...` file headers, and contain complete hunks, not hunk fragments.\n"
            "4. Risks and behavior that must stay unchanged\n"
            "5. Verification command\n"
        )

        def work() -> Dict[str, str]:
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
        self._update_patch_run_progress({"stage": "models", "status": "running", "message": f"Calling patch models: {', '.join(models)}"})
        self._run_background("Patch proposal", work, target_text=self.patch_status_text, on_finish=self._after_patch_proposal)

    def _after_patch_proposal(self, result: Any) -> None:
        if isinstance(result, str) and result.startswith("ERROR:"):
            self._update_patch_run_progress({"stage": "models", "status": "error", "message": result[:240]})
            self._set_patch_review_busy(False)
            return
        self._update_patch_run_progress({"stage": "materialize", "status": "running", "message": "Materializing structured payload or diff."})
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

        diff_candidates: List[str] = []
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
        engine_evidence_paths: Dict[str, str] = {}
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
            analysis_note = "\n\n---\nPatch safety analysis:\n" + json.dumps(check_result.analysis or {}, ensure_ascii=False, indent=2)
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
                }
            )
            if auto_review:
                if check_result.ok:
                    self._update_patch_run_progress({"stage": "review", "status": "running", "message": "Starting proposal review."})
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
                    if source_kind != "function_patch" and self._patch_auto_repair_diff_format(diff_text, check_result, result_text):
                        return
                    self._patch_set_status(
                        result_text
                        + "\n\n---\nBuild & Review Patch stopped because diff check failed.\n"
                        + json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
                        + patch_diff_check_failure_guidance()
                    )
            if not auto_review or not check_result.ok:
                if not check_result.ok:
                    self._update_patch_run_progress({"stage": "materialize", "status": "blocked", "message": "Diff check blocked the proposal."})
                self._set_patch_review_busy(False)
            else:
                self._update_patch_apply_state()
        else:
            self._update_patch_run_progress({"stage": "materialize", "status": "blocked", "message": "No structured payload or diff was found."})
            self._replace_text(self.patch_diff_text, "")
            self.patch_diff_check_ok = False
            self.patch_last_touched_files = []
            materialization_note = ""
            if engine_result.candidate_count or engine_result.attempts:
                materialization_note = (
                    "\n\n---\nPatch Engine materialization attempts:\n"
                    + json.dumps(engine_summary, ensure_ascii=False, indent=2)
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
            "Editable files relative to allowed root:\n"
            + "".join(f"- {path}\n" for path in relative_files)
            + "\n"
            f"Requirement:\n{requirement}\n\n"
            "Check failure:\n"
            f"```json\n{json.dumps(check_payload, ensure_ascii=False, indent=2)}\n```\n\n"
            "Broken diff to repair:\n"
            f"```text\n{bad_diff}\n```\n\n"
            "If the hunk headers are wrong, recompute them from the attached source file context. "
            "Preserve the same minimal code changes."
        )

        def work() -> Dict[str, str]:
            runner = CommitteeRunner(self._patch_runner_config(models), self.config_path)
            payload = runner.run(task=task, mode="debug", model_aliases=models, files=context_files, dry_run=False)
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8", errors="replace")
            repair_note = (
                f"# Auto Diff Repair\n\n"
                f"Attempt: {self.patch_auto_repair_attempts}/{max_attempts}\n"
                f"Reason: Check Diff failed, so Phoenix asked the patch models to repair only the unified diff format.\n\n"
            )
            return {"text": repair_note + f"Report: {report_path}\n\n{report}", "report_path": str(report_path), "report": report}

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
        self._run_background("Patch diff auto-repair", work, target_text=self.patch_status_text, on_finish=self._after_patch_proposal)
        return True

    def _extract_patch_diff_candidates(self, text: str) -> List[str]:
        candidates: List[str] = []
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
            messagebox.showinfo("Patch repair", "Wait for the current Patch Lab action to finish before requesting repair.")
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
            "Check failure:\n"
            + json.dumps(check_result.to_dict(), ensure_ascii=False, indent=2)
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

    def _patch_work_order_review_pipeline(self) -> None:
        if not getattr(self, "patch_active_work_order", None):
            messagebox.showerror("Missing Work Order", "Load or generate from a Patch Work Order before running this pipeline.")
            return
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            messagebox.showerror("Missing patch", "Generate or paste a patch proposal before running the review pipeline.")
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
        self._update_patch_run_progress({"stage": "review", "status": "running", "message": "Checking diff before review."})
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
                "Review blocked because diff check failed:\n"
                + detail
                + patch_diff_check_failure_guidance()
            )
            self._patch_record_event("review_blocked", check_result.to_dict())
            self._update_patch_run_progress({"stage": "review", "status": "blocked", "message": "Diff check failed before review."})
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
            "Touched files:\n"
            + "".join(f"- {path}\n" for path in self.patch_last_touched_files)
            + "\n"
            "Patch safety analysis:\n"
            f"```json\n{json.dumps(analysis, ensure_ascii=False, indent=2)}\n```\n\n"
            "Patch manifest:\n"
            f"```json\n{json.dumps(manifest, ensure_ascii=False, indent=2)}\n```\n\n"
            "Patch pipeline:\n"
            f"```json\n{json.dumps(pipeline, ensure_ascii=False, indent=2)}\n```\n\n"
            f"Patch proposal:\n```diff\n{diff_text}\n```"
        )

        def work() -> Dict[str, str]:
            models = self._patch_models()
            runner = CommitteeRunner(self._patch_runner_config(models), self.config_path)
            payload = runner.run(task=task, mode="review", model_aliases=models or None, dry_run=False)
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8", errors="replace")
            return {"text": f"Report: {report_path}\n\n{report}", "report_path": str(report_path)}

        self._set_patch_review_busy(True)
        self._update_patch_run_progress({"stage": "review", "status": "running", "message": "Calling review models."})
        self._run_background("Patch review", work, target_text=self.patch_status_text, on_finish=self._after_patch_review)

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

    def _patch_apply(self, clear_approval_on_success: bool = True) -> Optional[PatchApplyResult]:
        diff_text = self.patch_diff_text.get("1.0", tk.END).strip()
        if not diff_text:
            messagebox.showerror("Missing patch", "Paste a unified diff before applying.")
            return None
        if not self.patch_approved_var.get():
            messagebox.showerror("Approval required", "Check `Approve patch` before applying.")
            return None
        self._update_patch_run_progress({"stage": "apply", "status": "running", "message": "Checking and applying approved patch."})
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
                "Apply blocked because diff check failed:\n"
                + detail
                + patch_diff_check_failure_guidance()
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
            self._update_patch_run_progress({"stage": "apply", "status": "blocked", "message": "Diff check failed before apply."})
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
            self._update_patch_run_progress({"stage": "apply", "status": "blocked", "message": "Patch manifest blocked apply."})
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

    def _patch_verify(self) -> Dict[str, Any]:
        self._update_patch_run_progress({"stage": "verify", "status": "running", "message": "Running verification command."})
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
        apply_result = getattr(self, "patch_last_apply_result", {}) if isinstance(getattr(self, "patch_last_apply_result", {}), dict) else {}
        self._record_task_plan_patch_result(
            {
                "diff_found": bool(self.patch_diff_text.get("1.0", tk.END).strip()) if hasattr(self, "patch_diff_text") else True,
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
            failure_text = self._patch_handle_verification_failure(result, touched, pipeline if isinstance(pipeline, dict) else None)
            if failure_text:
                self._patch_set_status(
                    json.dumps(result, ensure_ascii=False, indent=2)
                    + "\n\n---\n"
                    + failure_text
                )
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
        verify_result: Dict[str, Any],
        touched_files: Iterable[str],
        pipeline: Optional[Dict[str, Any]] = None,
    ) -> str:
        try:
            allowed = self._patch_prepare_allowed_targets()
        except ValueError:
            allowed = list(touched_files)
        requirement = self._patch_requirement_value()
        manifest = getattr(self, "patch_last_manifest", {}) if isinstance(getattr(self, "patch_last_manifest", {}), dict) else {}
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
            messagebox.showerror("Missing Work Order", "Load or generate from a Patch Work Order before running this pipeline.")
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

    def _new_provider(self) -> None:
        self.provider_id_var.set("new_provider")
        self.provider_type_var.set("openai_compatible")
        self.provider_base_url_var.set("http://127.0.0.1:11434/v1")
        self.provider_api_key_env_var.set("")
        self.provider_api_key_var.set("")
        self.provider_timeout_var.set("120")
        self.provider_local_var.set(True)
        self.provider_save_key_var.set(False)

    def _load_selected_provider(self) -> None:
        name = self._selected_from(self.provider_list)
        if not name:
            return
        provider = self.config_data.get("providers", {}).get(name, {})
        self.provider_id_var.set(name)
        self.provider_type_var.set(provider.get("type", "openai_compatible"))
        self.provider_base_url_var.set(provider.get("base_url", ""))
        self.provider_api_key_env_var.set(provider.get("api_key_env", ""))
        self.provider_api_key_var.set(provider.get("api_key", "") or self.runtime_api_keys.get(name, ""))
        self.provider_timeout_var.set(str(provider.get("timeout_seconds", 120)))
        self.provider_local_var.set(bool(provider.get("local", False)))
        self.provider_save_key_var.set(bool(provider.get("api_key", "")))

    def _save_provider(self) -> None:
        name = self.provider_id_var.get().strip()
        if not name:
            messagebox.showerror("Missing provider ID", "Provider ID is required.")
            return
        key = self.provider_api_key_var.get().strip()
        if key:
            self.runtime_api_keys[name] = key
        self.config_data.setdefault("providers", {})[name] = {
            "type": self.provider_type_var.get().strip() or "openai_compatible",
            "base_url": self.provider_base_url_var.get().strip(),
            "api_key_env": self.provider_api_key_env_var.get().strip(),
            "api_key": key if self.provider_save_key_var.get() else "",
            "local": bool(self.provider_local_var.get()),
            "timeout_seconds": int(self.provider_timeout_var.get() or 120),
        }
        self._refresh_providers()
        self._refresh_models()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_lab_snapshot()
        self._save_config()
        self._log(f"Saved provider: {name}")

    def _delete_provider(self) -> None:
        name = self._selected_from(self.provider_list)
        if not name:
            return
        if not messagebox.askyesno("Delete provider", f"Delete provider {name}?"):
            return
        self.config_data.get("providers", {}).pop(name, None)
        self.runtime_api_keys.pop(name, None)
        self._refresh_all()
        self._log(f"Deleted provider: {name}")

    def _test_provider(self) -> None:
        name = self.provider_id_var.get().strip()
        self._with_runtime_keys()
        self._run_background(
            f"Testing provider {name}",
            lambda: CommitteeRunner(self._config_with_runtime_keys()).list_provider_models(name),
            on_finish=lambda result: self._remember_provider_models(name, result),
        )

    def _provider_key_source(self, provider: Dict[str, Any]) -> str:
        if str(provider.get("api_key") or "").strip():
            return "key present"
        env_name = str(provider.get("api_key_env") or "").strip()
        if env_name and os.environ.get(env_name):
            return f"env:{env_name}"
        if provider.get("local"):
            return "not required"
        if env_name:
            return f"missing env:{env_name}"
        return "missing key"

    def _health_check_all(self) -> None:
        self._with_runtime_keys()

        def work() -> Dict[str, Any]:
            config = self._config_with_runtime_keys()
            runner = CommitteeRunner(config, self.config_path)
            results: List[Dict[str, Any]] = []
            for name, provider in config.get("providers", {}).items():
                base_url = str(provider.get("base_url") or "").strip()
                entry: Dict[str, Any] = {
                    "provider": name,
                    "base_url": base_url,
                    "key_source": self._provider_key_source(provider),
                    "ok": False,
                    "model_count": 0,
                    "error": "",
                    "diagnosis": "",
                }
                if not base_url:
                    entry["error"] = "Provider has no base_url."
                    entry["diagnosis"] = explain_provider_error(entry["error"])
                    results.append(entry)
                    continue
                try:
                    models = runner.list_provider_models(name)
                    entry["ok"] = True
                    entry["model_count"] = len(models)
                    entry["sample_models"] = models[:8]
                except Exception as exc:
                    entry["error"] = str(exc)
                    entry["diagnosis"] = explain_provider_error(str(exc))
                results.append(entry)
            lines = ["# Provider Health Check", ""]
            for item in results:
                status = "OK" if item.get("ok") else "ERROR"
                lines.extend(
                    [
                        f"## {item.get('provider')} - {status}",
                        f"- Base URL: {item.get('base_url') or '(missing)'}",
                        f"- Key source: {item.get('key_source')}",
                    ]
                )
                if item.get("ok"):
                    sample = ", ".join(str(value) for value in item.get("sample_models", []))
                    lines.append(f"- Models returned: {item.get('model_count')} ({sample or 'no sample'})")
                else:
                    lines.append(f"- Error: {item.get('error')}")
                    lines.append(f"- Diagnosis: {item.get('diagnosis')}")
                lines.append("")
            return {"text": "\n".join(lines), "health_results": results}

        self._run_background(
            "Provider health check",
            work,
            target_text=self.provider_health_text,
            on_finish=self._after_health_check,
        )

    def _after_health_check(self, result: Any) -> None:
        if isinstance(result, dict) and isinstance(result.get("health_results"), list):
            self.last_health_results = result["health_results"]
            self._refresh_action_queue()
            self._update_dashboard_state()

    def _remember_provider_models(self, provider: str, result: Any) -> None:
        if not isinstance(result, list):
            return
        self.provider_model_cache[provider] = [str(item) for item in result]
        if self.model_provider_var.get() == provider:
            self._apply_model_name_values(provider)

    def _apply_model_name_values(self, provider: str) -> None:
        if not hasattr(self, "model_name_combo"):
            return
        self.model_name_combo["values"] = self.provider_model_cache.get(provider, [])

    def _tag_id_from_display(self, value: str) -> str:
        return value.split("|", 1)[0].strip()

    def _new_model(self) -> None:
        self.model_alias_var.set("new_model")
        providers = sorted(self.config_data.get("providers", {}))
        self.model_provider_var.set(providers[0] if providers else "")
        self._apply_model_name_values(self.model_provider_var.get())
        self.model_name_var.set("")
        self.model_temperature_var.set("0.2")
        self.model_max_tokens_var.set("2048")
        self.model_roles_list.selection_clear(0, tk.END)
        self.model_tags_list.selection_clear(0, tk.END)
        self.model_instructions_text.delete("1.0", tk.END)
        if hasattr(self, "model_profile_text"):
            self._replace_text(self.model_profile_text, "")

    def _load_selected_model(self) -> None:
        alias = self._selected_from(self.model_list)
        if not alias:
            return
        model = self.config_data.get("models", {}).get(alias, {})
        self.model_alias_var.set(alias)
        self.model_provider_var.set(model.get("provider", ""))
        self._apply_model_name_values(self.model_provider_var.get())
        self.model_name_var.set(model.get("model", ""))
        self.model_temperature_var.set(str(model.get("temperature", 0.2)))
        self.model_max_tokens_var.set(str(model.get("max_tokens", 2048)))
        roles = set(model.get("roles") or [])
        self.model_roles_list.selection_clear(0, tk.END)
        for idx in range(self.model_roles_list.size()):
            if self.model_roles_list.get(idx) in roles:
                self.model_roles_list.selection_set(idx)
        tags = set(model.get("tags") or [])
        self.model_tags_list.selection_clear(0, tk.END)
        for idx in range(self.model_tags_list.size()):
            if self._tag_id_from_display(self.model_tags_list.get(idx)) in tags:
                self.model_tags_list.selection_set(idx)
        self.model_instructions_text.delete("1.0", tk.END)
        self.model_instructions_text.insert("1.0", model.get("instructions", ""))
        if hasattr(self, "model_profile_text"):
            try:
                self._replace_text(self.model_profile_text, profile_summary(build_model_profile(self.config_data, alias)))
            except Exception as exc:
                self._replace_text(self.model_profile_text, f"Profile unavailable: {exc}")

    def _save_model(self) -> None:
        alias = self.model_alias_var.get().strip()
        if not alias:
            messagebox.showerror("Missing model alias", "Model alias is required.")
            return
        roles = [self.model_roles_list.get(i) for i in self.model_roles_list.curselection()]
        tags = [self._tag_id_from_display(self.model_tags_list.get(i)) for i in self.model_tags_list.curselection()]
        current = dict(self.config_data.setdefault("models", {}).get(alias, {}))
        current.update({
            "provider": self.model_provider_var.get().strip(),
            "model": self.model_name_var.get().strip(),
            "roles": roles,
            "tags": tags,
            "instructions": self.model_instructions_text.get("1.0", tk.END).strip(),
            "temperature": float(self.model_temperature_var.get() or 0.2),
            "max_tokens": int(self.model_max_tokens_var.get() or 2048),
        })
        self.config_data.setdefault("models", {})[alias] = current
        self._refresh_models()
        self._refresh_task_models()
        self._refresh_chat_models()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_lab_snapshot()
        self._save_config()
        if hasattr(self, "model_profile_text"):
            self._replace_text(self.model_profile_text, profile_summary(build_model_profile(self.config_data, alias)))
        self._log(f"Saved model: {alias} with roles {roles}")

    def _delete_model(self) -> None:
        alias = self._selected_from(self.model_list)
        if not alias:
            return
        if not messagebox.askyesno("Delete model", f"Delete model {alias}?"):
            return
        self.config_data.get("models", {}).pop(alias, None)
        self._refresh_models()
        self._refresh_task_models()
        self._refresh_chat_models()
        self._log(f"Deleted model: {alias}")

    def _test_model(self) -> None:
        alias = self.model_alias_var.get().strip()
        self._run_background(f"Testing model {alias}", lambda: CommitteeRunner(self._config_with_runtime_keys()).test_model(alias))

    def _discover_models_for_model_provider(self) -> None:
        provider = self.model_provider_var.get().strip()
        if not provider:
            messagebox.showerror("Missing provider", "Select a provider first.")
            return
        self._run_background(
            f"Discovering models from {provider}",
            lambda: CommitteeRunner(self._config_with_runtime_keys()).list_provider_models(provider),
            on_finish=lambda result: self._remember_provider_models(provider, result),
        )

    def _new_role(self) -> None:
        self.role_id_var.set("new_role")
        self.role_name_var.set("New Role")
        self.role_prompt_text.delete("1.0", tk.END)
        self.role_prompt_text.insert("1.0", "Describe this role's responsibility.")

    def _load_selected_role(self) -> None:
        role_id = self._selected_from(self.role_list)
        if not role_id:
            return
        role = self.config_data.get("roles", {}).get(role_id, {})
        self.role_id_var.set(role_id)
        self.role_name_var.set(role.get("name", role_id))
        self.role_prompt_text.delete("1.0", tk.END)
        self.role_prompt_text.insert("1.0", role.get("prompt", ""))

    def _save_role(self) -> None:
        role_id = self.role_id_var.get().strip()
        if not role_id:
            messagebox.showerror("Missing role ID", "Role ID is required.")
            return
        self.config_data.setdefault("roles", {})[role_id] = {
            "name": self.role_name_var.get().strip() or role_id,
            "prompt": self.role_prompt_text.get("1.0", tk.END).strip(),
        }
        self._refresh_roles()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_lab_snapshot()
        self._log(f"Saved role: {role_id}")

    def _delete_role(self) -> None:
        role_id = self._selected_from(self.role_list)
        if not role_id:
            return
        if not messagebox.askyesno("Delete role", f"Delete role {role_id}?"):
            return
        self.config_data.get("roles", {}).pop(role_id, None)
        for model in self.config_data.get("models", {}).values():
            model["roles"] = [item for item in model.get("roles", []) if item != role_id]
        self._refresh_all()
        self._log(f"Deleted role: {role_id}")

    def _start_chat_prompt_resize(self, event: tk.Event) -> None:
        self._chat_resize_start_y = int(event.y_root)
        self._chat_resize_start_height = int(self.chat_prompt_text.cget("height"))
        self.chat_prompt_resize_handle.configure(bg=self.colors["accent"])

    def _drag_chat_prompt_resize(self, event: tk.Event) -> None:
        start_y = getattr(self, "_chat_resize_start_y", int(event.y_root))
        start_height = getattr(self, "_chat_resize_start_height", int(self.chat_prompt_text.cget("height")))
        delta_rows = round((start_y - int(event.y_root)) / 18)
        new_height = max(4, min(28, start_height + delta_rows))
        self.chat_prompt_text.configure(height=new_height)

    def _finish_chat_prompt_resize(self, _event: tk.Event) -> None:
        self.chat_prompt_resize_handle.configure(bg=self.colors["line"])

    def _default_chat_template(self) -> str:
        return (
            "请输入你要让模型委员会审查的内容。\n\n"
            "你可以直接粘贴问题描述、日志、代码片段、策略想法、运行结果或需求说明；"
            "如果有文件或脚本目录，请用 Attach Files / Attach Folder 添加。\n\n"
            "期望输出：关键判断、主要风险、证据依据、下一步行动。"
        )

    def _chat_sessions_dir(self) -> Path:
        path = self.config_path.parent / "chat_sessions"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _current_chat_session_dir(self) -> Path:
        if self.chat_session_path is None:
            self.chat_session_path = self._chat_sessions_dir() / self.chat_session_id
        self.chat_session_path.mkdir(parents=True, exist_ok=True)
        return self.chat_session_path

    def _chat_transcript_value(self) -> str:
        if not hasattr(self, "chat_transcript"):
            return ""
        return self.chat_transcript.get("1.0", "end-1c").strip()

    def _write_chat_transcript(self) -> Path:
        session_dir = self._current_chat_session_dir()
        path = session_dir / "transcript.md"
        now = _dt.datetime.now().isoformat(timespec="seconds")
        content = self._chat_transcript_value()
        header = [
            "# Command Chat Session",
            "",
            f"- Session: `{self.chat_session_id}`",
            f"- Saved at: `{now}`",
            f"- Config: `{self.config_path}`",
            "",
            "## Transcript",
            "",
        ]
        path.write_text("\n".join(header) + content + "\n", encoding="utf-8")
        if hasattr(self, "chat_session_status_var"):
            self.chat_session_status_var.set(f"Saved: {path}")
        return path

    def _save_chat_event(self, event_type: str, payload: Dict[str, Any]) -> None:
        session_dir = self._current_chat_session_dir()
        event = {
            "timestamp": _dt.datetime.now().isoformat(timespec="seconds"),
            "event": event_type,
            **payload,
        }
        with (session_dir / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        self._write_chat_transcript()

    def _save_chat_session(self, show_message: bool = True) -> None:
        path = self._write_chat_transcript()
        summary = {
            "session_id": self.chat_session_id,
            "saved_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "config_path": str(self.config_path),
            "current_attachments": list(self.chat_attachments),
            "selected_models": [self.chat_models_list.get(i) for i in self.chat_models_list.curselection()]
            if hasattr(self, "chat_models_list")
            else [],
        }
        (path.parent / "session.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        self._log(f"Saved chat session: {path}")
        if show_message:
            messagebox.showinfo("Chat saved", f"Saved chat transcript:\n{path}")

    def _start_new_chat_session(self) -> None:
        if self._chat_transcript_value():
            self._save_chat_session(show_message=False)
        self.chat_session_id = _dt.datetime.now().strftime("chat_%Y%m%d_%H%M%S")
        self.chat_session_path = None
        self.chat_attachments.clear()
        self._refresh_chat_attachments()
        self._clear_chat_image_preview()
        self._replace_text(
            self.chat_transcript,
            "Ready.\n\nThis panel will show committee reports, dry-run prompts, and the latest feedback after you send a task.",
        )
        self.chat_prompt_text.delete("1.0", tk.END)
        self.chat_prompt_text.insert("1.0", self._default_chat_template())
        if hasattr(self, "chat_session_status_var"):
            self.chat_session_status_var.set(f"Session: {self.chat_session_id}")
        self._log(f"Started new chat session: {self.chat_session_id}")

    def _chat_insert_template(self) -> None:
        self.chat_prompt_text.delete("1.0", tk.END)
        self.chat_prompt_text.insert("1.0", self._default_chat_template())

    def _max_context_files(self) -> int:
        return int(self.config_data.get("settings", {}).get("max_context_files") or 80)

    def _normalize_attachment_path(self, path: str) -> str:
        item = Path(path).expanduser()
        try:
            return str(item.resolve())
        except Exception:
            return str(item)

    def _attachment_display(self, index: int, path: str) -> str:
        item = Path(path)
        kind = classify_attachment(path).kind
        try:
            size = item.stat().st_size
            if size >= 1024 * 1024:
                size_text = f"{size / (1024 * 1024):.1f} MB"
            elif size >= 1024:
                size_text = f"{size / 1024:.1f} KB"
            else:
                size_text = f"{size} B"
        except Exception:
            size_text = "unknown"
        return f"{index + 1:02d}. [{kind}] {item.name}  |  {size_text}  |  {item.parent}"

    def _select_vision_models(self) -> None:
        if not hasattr(self, "chat_models_list"):
            return
        selected = set(self.chat_models_list.curselection())
        for idx in range(self.chat_models_list.size()):
            alias = self.chat_models_list.get(idx)
            model = self.config_data.get("models", {}).get(alias, {})
            tags = {str(item).lower() for item in model.get("tags", [])}
            model_id = str(model.get("model") or "").lower()
            if "vision" in tags or "vl" in model_id:
                selected.add(idx)
        self.chat_models_list.selection_clear(0, tk.END)
        for idx in sorted(selected):
            self.chat_models_list.selection_set(idx)
        self._update_dashboard_state()
        self._refresh_chat_routing_preview()

    def _chat_attachment_route_items(self) -> List[Dict[str, str]]:
        return [classify_attachment(path).to_dict() for path in self.chat_attachments]

    def _chat_selected_model_aliases(self) -> List[str]:
        if not hasattr(self, "chat_models_list"):
            return []
        return [self.chat_models_list.get(i) for i in self.chat_models_list.curselection()]

    def _refresh_chat_routing_preview(self) -> None:
        if not hasattr(self, "chat_routing_preview_text"):
            return
        aliases = self._chat_selected_model_aliases()
        if not aliases:
            self._replace_text(self.chat_routing_preview_text, "Select or recommend models to see why they fit this task.")
            return
        task = self.chat_prompt_text.get("1.0", tk.END).strip() if hasattr(self, "chat_prompt_text") else ""
        try:
            explanations = explain_model_selection(
                self.config_data,
                aliases,
                task=task,
                mode=self.chat_mode_var.get() if hasattr(self, "chat_mode_var") else "review",
                attachments=self._chat_attachment_route_items(),
            )
            self._replace_text(self.chat_routing_preview_text, format_routing_markdown(explanations))
        except Exception as exc:
            self._replace_text(self.chat_routing_preview_text, f"Routing preview unavailable: {exc}")

    def _chat_recommend_models(self) -> None:
        if not hasattr(self, "chat_models_list"):
            return
        self._reload_config_if_changed()
        aliases = sorted(self.config_data.get("models", {}))
        if not aliases:
            messagebox.showerror("No models", "No models are configured.")
            return
        task = self.chat_prompt_text.get("1.0", tk.END).strip()
        try:
            recommended = recommend_model_aliases(
                self.config_data,
                task=task,
                mode=self.chat_mode_var.get(),
                attachments=self._chat_attachment_route_items(),
                candidate_aliases=aliases,
                max_models=4,
            )
        except Exception as exc:
            messagebox.showerror("Routing recommendation failed", str(exc))
            return
        selected_aliases = {item.alias for item in recommended}
        self.chat_models_list.selection_clear(0, tk.END)
        for idx in range(self.chat_models_list.size()):
            if self.chat_models_list.get(idx) in selected_aliases:
                self.chat_models_list.selection_set(idx)
        self._replace_text(self.chat_routing_preview_text, format_routing_markdown(recommended))
        self._save_chat_event(
            "routing_recommendation",
            {
                "task": task,
                "mode": self.chat_mode_var.get(),
                "recommended_models": [item.alias for item in recommended],
                "attachments": list(self.chat_attachments),
            },
        )
        self._update_dashboard_state()

    def _set_chat_image_preview(self, path: str) -> None:
        if Image is None or ImageTk is None or not hasattr(self, "chat_preview_label"):
            return
        item = Path(path)
        if not item.exists():
            return
        try:
            image = Image.open(item).convert("RGB")
            preview_width = max(260, int(getattr(self, "chat_preview_frame", self).winfo_width() or 260))
            preview_height = 200
            image.thumbnail((preview_width, preview_height), self._image_resample())
            canvas = Image.new("RGB", (preview_width, preview_height), self.colors["surface_2"])
            canvas.paste(image, ((preview_width - image.width) // 2, (preview_height - image.height) // 2))
            photo = ImageTk.PhotoImage(canvas)
        except Exception as exc:
            self.chat_preview_name_var.set(f"Preview failed: {exc}")
            self.chat_preview_label.configure(image="", text=self.chat_preview_name_var.get())
            return
        self.chat_preview_label.configure(image=photo, text="")
        self.chat_preview_label.image = photo  # type: ignore[attr-defined]
        self.chat_preview_name_var.set(item.name)

    def _clear_chat_image_preview(self) -> None:
        if not hasattr(self, "chat_preview_label"):
            return
        self.chat_preview_label.image = None  # type: ignore[attr-defined]
        self.chat_preview_name_var.set("No image captured.")
        self.chat_preview_label.configure(image="", text=self.chat_preview_name_var.get())

    def _refresh_latest_image_preview(self) -> None:
        for path in reversed(self.chat_attachments):
            if classify_attachment(path).kind == "image":
                self._set_chat_image_preview(path)
                return
        self._clear_chat_image_preview()

    def _frame_to_photo(self, frame: Any, width: int = 640, height: int = 420) -> Optional[Any]:
        if Image is None or ImageTk is None:
            return None
        try:
            import cv2  # type: ignore[import-not-found]
        except Exception:
            return None
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = Image.fromarray(rgb)
        image.thumbnail((width, height), self._image_resample())
        canvas = Image.new("RGB", (width, height), "#050A34")
        canvas.paste(image, ((width - image.width) // 2, (height - image.height) // 2))
        return ImageTk.PhotoImage(canvas)

    def _enable_chat_drag_drop(self, *widgets: tk.Widget) -> None:
        if not DND_FILES:
            if hasattr(self, "chat_drop_zone"):
                self.chat_drop_zone.configure(text="Install tkinterdnd2 to enable file drag/drop; Attach Files works now.")
            return
        for widget in widgets:
            if not hasattr(widget, "drop_target_register"):
                continue
            try:
                widget.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                widget.dnd_bind("<<Drop>>", self._chat_drop_attachments)  # type: ignore[attr-defined]
            except tk.TclError as exc:
                self._log(f"Drag/drop unavailable on {widget}: {exc}")
        if hasattr(self, "chat_drop_zone"):
            self.chat_drop_zone.configure(text="Drop files or folders here")

    def _parse_dropped_paths(self, data: str) -> List[str]:
        try:
            items = self.tk.splitlist(data)
        except tk.TclError:
            items = data.split()
        return [str(Path(str(item).strip()).expanduser()) for item in items if str(item).strip()]

    def _chat_drop_attachments(self, event: tk.Event) -> str:
        raw_paths = self._parse_dropped_paths(str(getattr(event, "data", "")))
        paths: List[str] = []
        notes: List[str] = []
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
        added = self._add_chat_attachments(paths)
        for note in notes:
            self._log(note)
        self._append_text(self.chat_transcript, f"\n\n[Drop] Attached {added} file(s) from drag/drop.\n")
        return "break"

    def _add_chat_attachments(self, paths: Iterable[str]) -> int:
        path_list = list(paths)
        seen = {self._normalize_attachment_path(path).lower() for path in self.chat_attachments}
        added = 0
        for path in path_list:
            normalized = self._normalize_attachment_path(path)
            key = normalized.lower()
            if key in seen:
                continue
            self.chat_attachments.append(normalized)
            seen.add(key)
            added += 1
        self._refresh_chat_attachments()
        if any(classify_attachment(path).kind == "image" for path in path_list):
            self._select_vision_models()
            for path in reversed(path_list):
                if classify_attachment(path).kind == "image":
                    self._set_chat_image_preview(path)
                    break
        return added

    def _chat_attach_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Attach context files")
        if not paths:
            return
        added = self._add_chat_attachments(paths)
        self._log(f"Attached {added} file(s).")

    def _chat_attach_folder(self) -> None:
        folder = filedialog.askdirectory(title="Attach a folder of scripts or context files")
        if not folder:
            return
        paths, notes = collect_context_paths([folder], max_files=self._max_context_files())
        added = self._add_chat_attachments(paths)
        for note in notes:
            self._log(note)
        if not paths:
            allowed = ", ".join(sorted(TEXT_CONTEXT_EXTENSIONS))
            messagebox.showinfo("No supported files", f"No supported text/code files were found.\n\nSupported extensions:\n{allowed}")
            return
        self._append_text(
            self.chat_transcript,
            f"\n\n[Attachments] Added {added} file(s) from folder: {folder}\n",
        )

    def _chat_attach_image(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in sorted(IMAGE_CONTEXT_EXTENSIONS))
        paths = filedialog.askopenfilenames(
            title="Attach image files",
            filetypes=[("Image files", patterns), ("All files", "*.*")],
        )
        if not paths:
            return
        added = self._add_chat_attachments(paths)
        self._append_text(self.chat_transcript, f"\n\n[Images] Attached {added} image file(s). Vision models were selected automatically.\n")

    def _capture_dir(self) -> Path:
        path = self.config_path.parent / "captures"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _chat_capture_camera(self) -> None:
        try:
            import cv2  # type: ignore[import-not-found]
        except Exception:
            messagebox.showerror("Camera unavailable", "Camera capture requires OpenCV. Install with: python -m pip install opencv-python")
            return
        capture = cv2.VideoCapture(0)
        try:
            ok, frame = capture.read()
        finally:
            capture.release()
        if not ok:
            messagebox.showerror("Camera unavailable", "Could not read from camera 0.")
            return
        path = self._capture_dir() / f"camera_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        cv2.imwrite(str(path), frame)
        self._add_chat_attachments([str(path)])
        self._set_chat_image_preview(str(path))
        self._append_text(self.chat_transcript, f"\n\n[Camera] Captured image: {path}\n")

    def _open_camera_preview(self) -> None:
        if getattr(self, "camera_preview_window", None) is not None:
            try:
                self.camera_preview_window.lift()  # type: ignore[attr-defined]
                return
            except Exception:
                self.camera_preview_window = None
        try:
            import cv2  # type: ignore[import-not-found]
        except Exception:
            messagebox.showerror("Camera unavailable", "Camera preview requires OpenCV. Install with: python -m pip install opencv-python")
            return
        capture = cv2.VideoCapture(0)
        if not capture.isOpened():
            capture.release()
            messagebox.showerror("Camera unavailable", "Could not open camera 0.")
            return

        window = tk.Toplevel(self)
        window.title("Phoenix Camera Preview")
        window.configure(bg=self.colors["nav"])
        window.geometry("720x560")
        window.minsize(520, 420)
        self.camera_preview_window = window
        self.camera_preview_capture = capture
        self.camera_preview_frame = None

        preview = tk.Label(window, bg=self.colors["nav"], fg="#FFFFFF", text="Starting camera...")
        preview.pack(fill=tk.BOTH, expand=True, padx=12, pady=(12, 8))
        controls = tk.Frame(window, bg=self.colors["nav"])
        controls.pack(fill=tk.X, padx=12, pady=(0, 12))
        tk.Button(
            controls,
            text="Capture Frame",
            command=self._capture_camera_preview_frame,
            bg=self.colors["accent"],
            fg="#FFFFFF",
            bd=0,
            padx=14,
            pady=8,
            font=("Segoe UI Semibold", 10),
        ).pack(side=tk.LEFT)
        tk.Button(
            controls,
            text="Stop",
            command=self._close_camera_preview,
            bg="#17245E",
            fg="#CFD7FF",
            bd=0,
            padx=14,
            pady=8,
            font=("Segoe UI Semibold", 10),
        ).pack(side=tk.LEFT, padx=(8, 0))

        self.camera_preview_label = preview
        window.protocol("WM_DELETE_WINDOW", self._close_camera_preview)
        self._append_text(self.chat_transcript, "\n\n[Camera] Live preview opened. Camera is active until the preview window is closed.\n")
        self._update_camera_preview()

    def _update_camera_preview(self) -> None:
        window = getattr(self, "camera_preview_window", None)
        capture = getattr(self, "camera_preview_capture", None)
        label = getattr(self, "camera_preview_label", None)
        if window is None or capture is None or label is None:
            return
        try:
            ok, frame = capture.read()
        except Exception:
            ok, frame = False, None
        if ok:
            self.camera_preview_frame = frame
            photo = self._frame_to_photo(frame)
            if photo is not None:
                label.configure(image=photo, text="")
                label.image = photo  # type: ignore[attr-defined]
        else:
            label.configure(text="Camera frame unavailable.", image="")
        try:
            window.after(33, self._update_camera_preview)
        except Exception:
            self._close_camera_preview()

    def _capture_camera_preview_frame(self) -> None:
        frame = getattr(self, "camera_preview_frame", None)
        if frame is None:
            messagebox.showerror("No frame", "No camera frame is available yet.")
            return
        try:
            import cv2  # type: ignore[import-not-found]
        except Exception:
            messagebox.showerror("Camera unavailable", "OpenCV is not available.")
            return
        path = self._capture_dir() / f"camera_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        cv2.imwrite(str(path), frame)
        self._add_chat_attachments([str(path)])
        self._set_chat_image_preview(str(path))
        self._append_text(self.chat_transcript, f"\n[Camera] Captured frame from live preview: {path}\n")

    def _close_camera_preview(self) -> None:
        capture = getattr(self, "camera_preview_capture", None)
        if capture is not None:
            try:
                capture.release()
            except Exception:
                pass
        window = getattr(self, "camera_preview_window", None)
        self.camera_preview_capture = None
        self.camera_preview_window = None
        self.camera_preview_label = None
        self.camera_preview_frame = None
        if window is not None:
            try:
                window.destroy()
            except Exception:
                pass
        if hasattr(self, "chat_transcript"):
            self._append_text(self.chat_transcript, "\n[Camera] Live preview stopped.\n")

    def _chat_record_voice(self) -> None:
        duration = simpledialog.askinteger("Record Voice", "Seconds to record:", minvalue=1, maxvalue=120, initialvalue=10)
        if not duration:
            return
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
            import wave
        except Exception:
            messagebox.showerror("Voice recording unavailable", "Voice recording requires sounddevice. Install with: python -m pip install sounddevice")
            return
        sample_rate = 16000
        self._append_text(self.chat_transcript, f"\n\n[Voice] Recording {duration} second(s)...\n")
        try:
            recording = sd.rec(int(duration * sample_rate), samplerate=sample_rate, channels=1, dtype="int16")
            sd.wait()
        except Exception as exc:
            messagebox.showerror("Voice recording failed", str(exc))
            return
        path = self._capture_dir() / f"voice_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(recording.tobytes())
        self._add_chat_attachments([str(path)])
        self._append_text(self.chat_transcript, f"[Voice] Saved audio attachment: {path}\n")

    def _chat_remove_attachment(self) -> None:
        sel = list(self.chat_attachment_inline_list.curselection()) if hasattr(self, "chat_attachment_inline_list") else []
        if not sel:
            sel = list(self.chat_attachment_list.curselection())
        if not sel:
            return
        for idx in reversed(sel):
            self.chat_attachments.pop(idx)
        self._refresh_chat_attachments()
        self._refresh_latest_image_preview()

    def _refresh_chat_attachments(self) -> None:
        if not hasattr(self, "chat_attachment_list"):
            return
        self.chat_attachment_list.delete(0, tk.END)
        if hasattr(self, "chat_attachment_inline_list"):
            self.chat_attachment_inline_list.delete(0, tk.END)
        if hasattr(self, "chat_attachment_count_var"):
            count = len(self.chat_attachments)
            self.chat_attachment_count_var.set(f"Attached files ({count})")
        if hasattr(self, "chat_attachment_side_title_var"):
            self.chat_attachment_side_title_var.set(f"Attachments ({len(self.chat_attachments)})")
        for index, path in enumerate(self.chat_attachments):
            display = self._attachment_display(index, path)
            self.chat_attachment_list.insert(tk.END, display)
            if hasattr(self, "chat_attachment_inline_list"):
                self.chat_attachment_inline_list.insert(tk.END, display)
        self._refresh_chat_routing_preview()

    def _chat_run_route(self, active_stage: str, failed: bool = False) -> str:
        stages = [
            ("prepare", "Prepare"),
            ("planner", "Planner"),
            ("model_calls", "Models"),
            ("report", "Report"),
            ("complete", "Done"),
        ]
        order = [stage for stage, _label in stages]
        active_index = order.index(active_stage) if active_stage in order else -1
        parts: List[str] = []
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

    def _reset_chat_run_progress(self, mode: str, dry_run: bool, models: List[str]) -> None:
        if hasattr(self, "chat_send_button"):
            self.chat_send_button.configure(state=tk.DISABLED)
        if hasattr(self, "chat_run_progress"):
            self.chat_run_progress.configure(mode="determinate", maximum=100)
            self.chat_run_progress["value"] = 3
        model_text = ", ".join(models) if models else "auto-routed models"
        if hasattr(self, "chat_run_status_var"):
            self.chat_run_status_var.set("Running")
        if hasattr(self, "chat_run_detail_var"):
            self.chat_run_detail_var.set(f"{mode} run started; dry_run={dry_run}; models={model_text}")
        if hasattr(self, "chat_run_route_var"):
            self.chat_run_route_var.set(self._chat_run_route("prepare"))

    def _chat_progress_callback(self, event: Dict[str, Any]) -> None:
        self.after(0, lambda payload=dict(event): self._update_chat_run_progress(payload))

    def _update_chat_run_progress(self, event: Dict[str, Any]) -> None:
        stage = str(event.get("stage") or "prepare")
        status = str(event.get("status") or "running")
        failed = status == "error"
        alias = str(event.get("alias") or "")
        role = str(event.get("role") or "")
        message = str(event.get("message") or "")
        completed = int(event.get("completed") or 0)
        total = int(event.get("total") or 0)

        value = 5
        if stage == "planner":
            value = 18 if status == "running" else 25
        elif stage == "model_calls":
            if total:
                value = 30 + int(55 * max(0, min(completed, total)) / total)
            else:
                value = 30
        elif stage == "report":
            value = 92
        elif stage == "complete":
            value = 100

        if hasattr(self, "chat_run_progress"):
            self.chat_run_progress["value"] = value
        if hasattr(self, "chat_run_route_var"):
            route_stage = "complete" if stage == "complete" else stage
            self.chat_run_route_var.set(self._chat_run_route(route_stage, failed=failed))
        if hasattr(self, "chat_run_status_var"):
            if stage == "complete":
                self.chat_run_status_var.set("Complete")
            elif failed:
                self.chat_run_status_var.set("Needs attention")
            else:
                self.chat_run_status_var.set("Running")
        if hasattr(self, "chat_run_detail_var"):
            target = " / ".join(item for item in [alias, role] if item)
            count = f" ({completed}/{total})" if total else ""
            detail = f"{stage}{count}"
            if target:
                detail += f": {target}"
            if message:
                detail += f" - {message}"
            self.chat_run_detail_var.set(detail)

    def _finish_chat_run_progress(self, ok: bool, result: Any) -> None:
        if hasattr(self, "chat_send_button"):
            self.chat_send_button.configure(state=tk.NORMAL)
        if ok:
            self._update_chat_run_progress({"stage": "complete", "status": "ok", "message": "Report ready"})
            return
        if hasattr(self, "chat_run_progress"):
            self.chat_run_progress["value"] = 100
        if hasattr(self, "chat_run_status_var"):
            self.chat_run_status_var.set("Run failed")
        if hasattr(self, "chat_run_route_var"):
            self.chat_run_route_var.set(self._chat_run_route("model_calls", failed=True))
        if hasattr(self, "chat_run_detail_var"):
            self.chat_run_detail_var.set(self._format_background_result(result)[:300])

    def _chat_clear(self) -> None:
        self.chat_prompt_text.delete("1.0", tk.END)
        self.chat_attachments.clear()
        self._refresh_chat_attachments()
        self._clear_chat_image_preview()
        self._refresh_chat_routing_preview()

    def _run_chat_committee(self) -> None:
        self._reload_config_if_changed()
        task = self.chat_prompt_text.get("1.0", tk.END).strip()
        if not task:
            messagebox.showerror("Missing task", "Type a task first.")
            return
        models = [self.chat_models_list.get(i) for i in self.chat_models_list.curselection()]
        files = list(self.chat_attachments)
        mode = self.chat_mode_var.get()
        dry_run = self.chat_dry_run_var.get()
        self.chat_last_models = list(models)
        attached_names = ", ".join(Path(item).name for item in files) or "none"
        self._save_chat_event(
            "submit",
            {
                "task": task,
                "mode": mode,
                "dry_run": dry_run,
                "models": models,
                "attachments": files,
            },
        )
        self._append_text(
            self.chat_transcript,
            f"\n\n> Task submitted ({mode}, dry_run={dry_run}, attachments={attached_names})\n{task}\n",
        )
        if dry_run:
            self._append_text(
                self.chat_transcript,
                "\n[Dry run] This will generate prompts only. No model will be called until you uncheck `Dry run first`.\n",
            )
        self._write_chat_transcript()
        self._reset_chat_run_progress(mode, dry_run, models)

        def work() -> Dict[str, str]:
            runner = CommitteeRunner(self._config_with_runtime_keys(), self.config_path)
            payload = runner.run(
                task=task,
                mode=mode,
                model_aliases=models or None,
                files=files,
                dry_run=dry_run,
                progress_callback=self._chat_progress_callback,
            )
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8")
            return {
                "report_path": str(report_path),
                "report": report,
                "task": task,
                "models": list(models),
                "attachments": list(files),
                "dry_run": dry_run,
                "text": f"\n\n---\n\nReport: {report_path}\n\n{report}",
            }

        self._run_background(
            "Command chat committee run",
            work,
            target_text=self.chat_transcript,
            append_target=True,
            on_finish=self._after_chat_run,
        )

    def _after_chat_run(self, result: Any) -> None:
        if isinstance(result, dict) and result.get("report_path"):
            self._finish_chat_run_progress(True, result)
            self._show_report(Path(result["report_path"]), result.get("report", ""))
            self._research_record_chat_report(result)
            self._maybe_generate_task_plan_from_chat_result(result)
            self._save_chat_event(
                "result",
                {
                    "report_path": result.get("report_path", ""),
                    "ok": True,
                },
            )
        else:
            self._finish_chat_run_progress(False, result)
            self._save_chat_event("result", {"ok": False, "result": self._format_background_result(result)})
        self._update_dashboard_state()
        self._refresh_action_queue()

    def _task_plan_store(self) -> TaskPlanStore:
        return TaskPlanStore(Path(__file__).resolve().parent)

    def _maybe_generate_task_plan_from_chat_result(self, result: Dict[str, Any]) -> None:
        if bool(result.get("dry_run")):
            if hasattr(self, "chat_task_plan_status_var"):
                self.chat_task_plan_status_var.set("Dry run finished. Run real committee analysis to generate a task plan.")
            return
        try:
            plan = generate_task_plan(
                user_task=str(result.get("task") or self.chat_prompt_text.get("1.0", tk.END).strip()),
                committee_report=str(result.get("report") or ""),
                attachments=result.get("attachments") or list(self.chat_attachments),
                project_root=Path(__file__).resolve().parent,
                models=result.get("models") or list(getattr(self, "chat_last_models", []) or []),
                report_path=str(result.get("report_path") or ""),
            )
            saved = self._task_plan_store().save_plan(plan)
        except Exception as exc:
            self._log(f"Task plan generation failed: {exc}")
            if hasattr(self, "chat_task_plan_status_var"):
                self.chat_task_plan_status_var.set(f"Task plan generation failed: {exc}")
            return
        if not saved.ok:
            self._log(f"Task plan was not saved: {saved.message}")
            if hasattr(self, "chat_task_plan_status_var"):
                self.chat_task_plan_status_var.set(saved.message or "Task plan was not saved.")
            return
        self.current_task_plan = dict(saved.task_plan)
        self.current_task_plan_path = saved.task_plan_path
        self.current_task_plan_details_visible = False
        self._refresh_chat_task_plan_panel()
        self._append_text(
            self.chat_transcript,
            f"\n\n[Task Plan] Generated: {saved.task_plan_path}\nStatus: {saved.task_plan.get('status')}\n",
        )

    def _refresh_chat_task_plan_panel(self) -> None:
        plan = dict(getattr(self, "current_task_plan", {}) or {})
        path = str(getattr(self, "current_task_plan_path", "") or "")
        if not hasattr(self, "chat_task_plan_status_var"):
            return
        for child in getattr(self, "chat_task_plan_decision_frame", []).winfo_children() if hasattr(self, "chat_task_plan_decision_frame") else []:
            child.destroy()
        if not plan:
            self.chat_task_plan_status_var.set("No task plan yet.")
            if hasattr(self, "chat_task_plan_summary_text"):
                self._replace_text(self.chat_task_plan_summary_text, "Run a real committee analysis to generate task_plan.json.")
            if hasattr(self, "chat_task_plan_send_button"):
                self.chat_task_plan_send_button.configure(state=tk.DISABLED, text="Confirm & Send To Patch Lab")
            return

        prompts = task_plan_decision_prompts(plan)
        status = str(plan.get("status") or "")
        self.chat_task_plan_status_var.set(
            f"{status} | {Path(path).name if path else '(not saved)'}"
        )
        if hasattr(self, "chat_task_plan_summary_text"):
            if getattr(self, "current_task_plan_details_visible", False):
                value = json.dumps(plan, ensure_ascii=False, indent=2)
            else:
                value = summarize_task_plan(plan)
            self._replace_text(self.chat_task_plan_summary_text, value)
        if hasattr(self, "chat_task_plan_decision_frame"):
            for prompt in prompts:
                ttk.Label(
                    self.chat_task_plan_decision_frame,
                    text=str(prompt.get("question") or "Choose an option."),
                    style="Muted.TLabel",
                    wraplength=300,
                ).pack(anchor=tk.W, pady=(4, 2))
                row = ttk.Frame(self.chat_task_plan_decision_frame, style="Panel.TFrame")
                row.pack(fill=tk.X, pady=(0, 4))
                for option in prompt.get("options", [])[:3]:
                    label = str(option.get("label") or option.get("option") or "Option")
                    prompt_id = str(prompt.get("prompt_id") or "")
                    option_id = str(option.get("option") or "")
                    ttk.Button(
                        row,
                        text=label,
                        command=lambda p=prompt_id, o=option_id: self._apply_chat_task_plan_decision(p, o),
                    ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        if hasattr(self, "chat_task_plan_send_button"):
            can_advance = status in {"analysis_completed", "ready_for_execution"} and bool(path) and not prompts
            label = "Send To Patch Lab" if status == "ready_for_execution" else "Confirm & Send To Patch Lab"
            self.chat_task_plan_send_button.configure(state=tk.NORMAL if can_advance else tk.DISABLED, text=label)
        if hasattr(self, "chat_task_plan_details_button"):
            text = "Hide Details" if getattr(self, "current_task_plan_details_visible", False) else "Show Details"
            self.chat_task_plan_details_button.configure(text=text)

    def _apply_chat_task_plan_decision(self, prompt_id: str, selected_option: str) -> None:
        if not self.current_task_plan_path:
            messagebox.showerror("Task Plan", "No task_plan.json is available.")
            return
        result = self._task_plan_store().apply_decision(
            self.current_task_plan_path,
            prompt_id=prompt_id,
            selected_option=selected_option,
            resolved_by="user",
        )
        if not result.ok:
            messagebox.showerror("Task Plan", result.message)
            return
        self.current_task_plan = dict(result.task_plan)
        self.current_task_plan_path = result.task_plan_path
        self._refresh_chat_task_plan_panel()
        self._append_text(self.chat_transcript, f"\n[Task Plan] Decision recorded: {prompt_id} -> {selected_option}\n")

    def _confirm_chat_task_plan(self) -> None:
        if not self.current_task_plan_path:
            messagebox.showerror("Task Plan", "No task_plan.json is available.")
            return
        result = self._task_plan_store().confirm_plan(self.current_task_plan_path, confirmed_by="user")
        if not result.ok:
            messagebox.showerror("Task Plan", result.message)
            return
        self.current_task_plan = dict(result.task_plan)
        self.current_task_plan_path = result.task_plan_path
        self._refresh_chat_task_plan_panel()
        self._append_text(self.chat_transcript, f"\n[Task Plan] Confirmed and locked: {result.task_plan_path}\n")
        self._send_current_task_plan_to_patch_lab(show_message=False)

    def _advance_chat_task_plan_to_patch_lab(self) -> None:
        status = str((getattr(self, "current_task_plan", {}) or {}).get("status") or "")
        if status == "ready_for_execution":
            self._send_current_task_plan_to_patch_lab(show_message=True)
            return
        self._confirm_chat_task_plan()

    def _send_current_task_plan_to_patch_lab(self, show_message: bool = True) -> None:
        if not self.current_task_plan_path:
            messagebox.showerror("Task Plan", "No confirmed task_plan.json is available.")
            return
        try:
            plan = load_task_plan(self.current_task_plan_path)
        except Exception as exc:
            messagebox.showerror("Task Plan", f"Could not load task plan: {exc}")
            return
        if str(plan.get("status") or "") != "ready_for_execution":
            messagebox.showerror("Task Plan", "Confirm the task plan before sending it to Patch Lab.")
            return
        self.current_task_plan = dict(plan)
        self._load_task_plan_into_patch_lab(self.current_task_plan_path, plan)
        if show_message:
            messagebox.showinfo("Task Plan", "Task plan loaded into Patch Lab.")

    def _load_task_plan_into_patch_lab(self, task_plan_path: str, plan: Dict[str, Any]) -> None:
        inputs = task_plan_patch_lab_inputs(plan)
        self.patch_task_plan_path = str(task_plan_path)
        self.patch_task_plan_stage_id = str(inputs.get("stage_id") or "")
        if hasattr(self, "patch_root_var"):
            self.patch_root_var.set(str(inputs.get("allowed_root") or Path.cwd()))
        if hasattr(self, "patch_files_var"):
            self.patch_files_var.set(";".join(str(path) for path in inputs.get("target_files") or []))
        if hasattr(self, "patch_requirement_text"):
            self._replace_text(self.patch_requirement_text, str(inputs.get("requirement") or ""))
        if hasattr(self, "patch_diff_text"):
            self._replace_text(self.patch_diff_text, "")
        if hasattr(self, "patch_plan_attachment_list"):
            self._add_patch_plan_attachments([task_plan_path])
        self.patch_generated_plan = summarize_task_plan(plan)
        self.patch_last_plan_report_path = task_plan_path
        self.patch_diff_check_ok = False
        self.patch_last_diff_check_result = {}
        self.patch_approved_var.set(False)
        self.patch_session_id = ""
        if hasattr(self, "patch_session_id_var"):
            self.patch_session_id_var.set("Session: none")
        self._select_patch_models_by_aliases(list(getattr(self, "chat_last_models", []) or []))
        self._refresh_patch_task_plan_status()
        self._update_patch_apply_state()
        self._patch_set_status(
            "# Task Plan Loaded\n\n"
            f"Path: {task_plan_path}\n"
            f"Stage: {self.patch_task_plan_stage_id or '(none)'}\n"
            f"Target files: {len(inputs.get('target_files') or [])}\n\n"
            "Click Start to run the execution gate and request a patch proposal."
        )

    def _toggle_chat_task_plan_details(self) -> None:
        self.current_task_plan_details_visible = not bool(getattr(self, "current_task_plan_details_visible", False))
        self._refresh_chat_task_plan_panel()

    def _research_record_chat_report(self, result: Dict[str, Any]) -> None:
        project_id = str(getattr(self, "current_research_project_id", "") or "")
        if not project_id:
            return
        report_path = str(result.get("report_path") or "")
        if not report_path:
            return
        try:
            record = self.research_store.add_evidence(
                project_id,
                summary=f"Command Chat report from session {self.chat_session_id}",
                source_type="report",
                source_path=report_path,
                metadata={"chat_session_id": self.chat_session_id},
            )
            self._log(f"Research evidence recorded: {record['id']} -> {report_path}")
            self._research_refresh_summary(f"Command Chat report recorded as evidence: {record['id']}")
        except Exception as exc:
            self._log(f"Research evidence record failed: {exc}")

    def _browse_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Select context files")
        if paths:
            self.task_files_var.set(";".join(paths))

    def _browse_folder_files(self) -> None:
        folder = filedialog.askdirectory(title="Select a folder of scripts or context files")
        if not folder:
            return
        paths, notes = collect_context_paths([folder], max_files=self._max_context_files())
        if not paths:
            allowed = ", ".join(sorted(TEXT_CONTEXT_EXTENSIONS))
            messagebox.showinfo("No supported files", f"No supported text/code files were found.\n\nSupported extensions:\n{allowed}")
            return
        existing = [item.strip() for item in self.task_files_var.get().split(";") if item.strip()]
        merged = existing + [path for path in paths if path not in existing]
        self.task_files_var.set(";".join(merged))
        for note in notes:
            self._log(note)

    def _browse_output_dir(self) -> None:
        path = filedialog.askdirectory(title="Select output directory")
        if path:
            self.task_out_var.set(path)

    def _quick_dry_review(self) -> None:
        self.task_dry_run_var.set(True)
        self.task_models_list.selection_set(0, tk.END)
        self._run_committee()

    def _latest_report(self) -> Optional[Path]:
        candidates: List[Path] = []
        for runs_dir in [self.config_path.parent / "runs", Path.cwd() / "runs"]:
            if runs_dir.exists():
                candidates.extend(runs_dir.glob("*/report.md"))
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.stat().st_mtime)

    def _report_candidates(self) -> List[Path]:
        candidates: Dict[str, Path] = {}
        for runs_dir in [self.config_path.parent / "runs", Path.cwd() / "runs"]:
            if runs_dir.exists():
                for item in runs_dir.glob("*/report.md"):
                    candidates[str(item.resolve()).lower()] = item
        return sorted(candidates.values(), key=lambda item: item.stat().st_mtime, reverse=True)

    def _report_summary(self, path: Path) -> Dict[str, str]:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            return {
                "path": str(path),
                "run": path.parent.name,
                "title": f"Unreadable report: {exc}",
                "search": str(path),
                "display": f"{path.parent.name} | unreadable",
            }
        mode = ""
        completed = ""
        task = ""
        lines = text.splitlines()
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("- Mode:"):
                mode = stripped.replace("- Mode:", "").replace("`", "").strip()
            elif stripped.startswith("- Models/roles completed:"):
                completed = stripped.replace("- Models/roles completed:", "").replace("`", "").strip()
            elif stripped == "## Task":
                for next_line in lines[idx + 1 : idx + 8]:
                    if next_line.strip():
                        task = next_line.strip()
                        break
        stamp = _dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%m-%d %H:%M")
        title = task[:72] + ("..." if len(task) > 72 else "")
        display = f"{stamp} | {path.parent.name} | {mode or '?'} | {completed or '?'} | {title or '(no task)'}"
        return {
            "path": str(path),
            "run": path.parent.name,
            "mode": mode,
            "completed": completed,
            "task": task,
            "display": display,
            "search": f"{path} {path.parent.name} {mode} {completed} {task} {text[:2000]}".lower(),
        }

    def _refresh_report_index(self) -> None:
        if not hasattr(self, "report_index_list"):
            return
        query = self.report_search_var.get().strip().lower() if hasattr(self, "report_search_var") else ""
        items = [self._report_summary(path) for path in self._report_candidates()]
        if query:
            parts = [part for part in query.split() if part]
            items = [item for item in items if all(part in item["search"] for part in parts)]
        self.report_index_items = items
        self.report_index_list.delete(0, tk.END)
        for item in items[:200]:
            self.report_index_list.insert(tk.END, item["display"])
        if items:
            selected_idx = 0
            current = str(self.latest_report_path.resolve()).lower() if self.latest_report_path else ""
            if current:
                for idx, item in enumerate(items[:200]):
                    if str(Path(item["path"]).resolve()).lower() == current:
                        selected_idx = idx
                        break
            self.report_index_list.selection_clear(0, tk.END)
            self.report_index_list.selection_set(selected_idx)

    def _load_selected_report_index(self) -> None:
        if not hasattr(self, "report_index_list"):
            return
        sel = self.report_index_list.curselection()
        if not sel:
            return
        items = getattr(self, "report_index_items", [])
        if sel[0] >= len(items):
            return
        self._show_report(Path(items[sel[0]]["path"]))

    def _load_latest_report(self) -> None:
        path = self._latest_report()
        if not path:
            messagebox.showinfo("Latest report", "No report.md found under runs/.")
            return
        self._show_report(path)

    def _browse_report(self) -> None:
        path = filedialog.askopenfilename(
            title="Open committee report",
            filetypes=[("Markdown report", "report.md"), ("Markdown files", "*.md"), ("All files", "*.*")],
        )
        if path:
            self._show_report(Path(path))

    def _show_report(self, path: Path, content: Optional[str] = None) -> None:
        try:
            report = content if content is not None else path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            messagebox.showerror("Open report failed", str(exc))
            return
        self.latest_report_path = path
        text = f"Report: {path}\n\n{report}"
        if hasattr(self, "trace_text"):
            self._replace_text(self.trace_text, text)
        if hasattr(self, "report_text"):
            self._replace_text(self.report_text, text)
        if hasattr(self, "trace_raw_list"):
            self.trace_raw_list.delete(0, tk.END)
            raw_dir = path.parent / "raw"
            if raw_dir.exists():
                for item in sorted(raw_dir.glob("*.md")):
                    self.trace_raw_list.insert(tk.END, item.name)
        self._log(f"Loaded report: {path}")
        self._refresh_report_index()

    def _load_selected_raw_trace(self) -> None:
        if not self.latest_report_path:
            return
        sel = self.trace_raw_list.curselection()
        if not sel:
            return
        path = self.latest_report_path.parent / "raw" / self.trace_raw_list.get(sel[0])
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            text = f"ERROR: {exc}"
        self._replace_text(self.trace_text, f"Raw trace: {path}\n\n{text}")

    def _run_committee(self) -> None:
        self._reload_config_if_changed()
        task = self.task_text.get("1.0", tk.END).strip()
        if not task:
            messagebox.showerror("Missing task", "Task text is required.")
            return
        models = [self.task_models_list.get(i) for i in self.task_models_list.curselection()]
        files = [item.strip() for item in self.task_files_var.get().split(";") if item.strip()]
        out_dir_text = self.task_out_var.get().strip()
        out_dir = Path(out_dir_text) if out_dir_text else None

        def work() -> Dict[str, str]:
            runner = CommitteeRunner(self._config_with_runtime_keys(), self.config_path)
            payload = runner.run(
                task=task,
                mode=self.task_mode_var.get(),
                model_aliases=models or None,
                files=files,
                out_dir=out_dir,
                dry_run=self.task_dry_run_var.get(),
            )
            report_path = Path(payload["report_path"])
            report = report_path.read_text(encoding="utf-8")
            return {
                "report_path": str(report_path),
                "report": report,
                "text": f"Report: {report_path}\n\n{report}",
            }

        self._run_background("Running committee", work, target_text=self.report_text, on_finish=self._after_committee_run)

    def _after_committee_run(self, result: Any) -> None:
        if not isinstance(result, dict) or not result.get("report_path"):
            return
        self._show_report(Path(result["report_path"]), result.get("report", ""))
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_report_index()

    def _with_runtime_keys(self) -> None:
        provider_id = self.provider_id_var.get().strip()
        key = self.provider_api_key_var.get().strip()
        if provider_id and key:
            self.runtime_api_keys[provider_id] = key

    def _config_with_runtime_keys(self) -> Dict[str, Any]:
        self._with_runtime_keys()
        config = {
            "settings": dict(self.config_data.get("settings", {})),
            "providers": {name: dict(value) for name, value in self.config_data.get("providers", {}).items()},
            "roles": {name: dict(value) for name, value in self.config_data.get("roles", {}).items()},
            "tags": {name: dict(value) for name, value in self.config_data.get("tags", {}).items()},
            "models": {name: dict(value) for name, value in self.config_data.get("models", {}).items()},
        }
        for name, key in self.runtime_api_keys.items():
            if name in config["providers"] and not config["providers"][name].get("api_key"):
                config["providers"][name]["api_key"] = key
        return config

    def _run_background(
        self,
        label: str,
        func: Callable[[], Any],
        target_text: Optional[tk.Text] = None,
        append_target: bool = False,
        on_finish: Optional[Callable[[Any], None]] = None,
    ) -> None:
        self._log(f"{label}...")

        def worker() -> None:
            try:
                result = func()
            except Exception as exc:
                result = f"ERROR: {exc}"
            self.after(0, lambda: self._finish_background(label, result, target_text, append_target, on_finish))

        threading.Thread(target=worker, daemon=True).start()

    def _format_background_result(self, result: Any) -> str:
        if isinstance(result, list):
            if not result:
                return "Models:\n(no models returned)"
            return "Models:\n" + "\n".join(f"- {item}" for item in result)
        if isinstance(result, dict) and "text" in result:
            return str(result["text"])
        return str(result)

    def _finish_background(
        self,
        label: str,
        result: Any,
        target_text: Optional[tk.Text],
        append_target: bool,
        on_finish: Optional[Callable[[Any], None]],
    ) -> None:
        result_text = self._format_background_result(result)
        self._log(f"{label} finished.\n{result_text}")
        if target_text is not None:
            if append_target:
                target_text.insert(tk.END, result_text)
                target_text.see(tk.END)
            else:
                target_text.delete("1.0", tk.END)
                target_text.insert("1.0", result_text)
        elif result_text:
            messagebox.showinfo(label, result_text[:4000])
        if on_finish is not None:
            on_finish(result)

    def _log(self, text: str) -> None:
        if not hasattr(self, "log_text"):
            return
        self.log_text.insert(tk.END, text.rstrip() + "\n\n")
        self.log_text.see(tk.END)


def main() -> None:
    app = CommitteeApp()
    app.mainloop()


if __name__ == "__main__":
    main()
