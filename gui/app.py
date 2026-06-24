from __future__ import annotations

import datetime as _dt
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any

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
    from .mixins.autopilot import AutopilotMixin
    from .mixins.chat import ChatMixin
    from .mixins.config_panels import ConfigPanelsMixin
    from .mixins.dashboard import DashboardMixin
    from .mixins.home import HomeMixin
    from .mixins.insights import InsightsMixin
    from .mixins.patch_lab import PatchLabMixin
    from .mixins.research import ResearchMixin
    from .mixins.task_run import TaskRunMixin
except ImportError:
    from gui.mixins.autopilot import AutopilotMixin
    from gui.mixins.chat import ChatMixin
    from gui.mixins.config_panels import ConfigPanelsMixin
    from gui.mixins.dashboard import DashboardMixin
    from gui.mixins.home import HomeMixin
    from gui.mixins.insights import InsightsMixin
    from gui.mixins.patch_lab import PatchLabMixin
    from gui.mixins.research import ResearchMixin
    from gui.mixins.task_run import TaskRunMixin

try:
    from .execution_gatekeeper import run_execution_gate_file
    from .model_committee import (
        IMAGE_CONTEXT_EXTENSIONS,
        MODES,
        TEXT_CONTEXT_EXTENSIONS,
        CommitteeRunner,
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
    from .ollama_model_profiles import apply_ollama_model_profiles, format_ollama_profile_report
    from .patch_result_recorder import record_patch_result_file
    from .phoenix_autopilot import (
        PhoenixAutopilot,
        default_autopilot_config_path,
        load_autopilot_config,
        save_autopilot_config,
    )
    from .phoenix_patch_plan import PhoenixPatchPlanStore
    from .phoenix_release import PhoenixReleasePreflight, format_release_preflight
    from .phoenix_research import PhoenixResearchStore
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
        default_config_path,
        load_config,
        save_config,
    )
    from phoenix_autopilot import (
        default_autopilot_config_path,
        load_autopilot_config,
    )
    from phoenix_research import PhoenixResearchStore
    from phoenix_stage_plan import PhoenixStagePlanStore


class CommitteeApp(
    HomeMixin,
    ChatMixin,
    ResearchMixin,
    PatchLabMixin,
    AutopilotMixin,
    DashboardMixin,
    InsightsMixin,
    ConfigPanelsMixin,
    TaskRunMixin,
    _DND_ROOT,
):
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
        self.runtime_api_keys: dict[str, str] = {}
        self.provider_model_cache: dict[str, list[str]] = {}
        self.latest_report_path: Path | None = None
        self.chat_attachments: list[str] = []
        self.patch_plan_attachments: list[str] = []
        self.chat_last_models: list[str] = []
        self.current_task_plan: dict[str, Any] = {}
        self.current_task_plan_path = ""
        self.current_task_plan_details_visible = False
        self.patch_task_plan_path = ""
        self.patch_task_plan_stage_id = ""
        self.chat_session_id = _dt.datetime.now().strftime("chat_%Y%m%d_%H%M%S")
        self.chat_session_path: Path | None = None
        self.last_health_results: list[dict[str, Any]] = []
        self._ambient_tick = 0
        self._tab_animation_token = 0
        self._tab_meta: dict[str, dict[str, str]] = {}
        self.nav_items: list[tuple[str, int]] = []
        self.sidebar_active_index = 0
        self._image_cache: dict[str, Any] = {}
        self.insight_range = "Last 7 days"
        self.insight_tab_widgets: dict[str, tk.Label] = {}
        self.insight_chart_canvases: list[tk.Canvas] = []
        self.patch_active_work_order: dict[str, Any] = {}
        self.patch_active_work_order_inputs: dict[str, Any] = {}
        self.patch_auto_review_after_build = False
        self.patch_generated_plan = ""
        self.patch_last_plan_report_path = ""
        self.patch_review_running = False
        self.patch_diff_check_ok = False
        self.patch_last_diff_check_result: dict[str, Any] = {}
        self.patch_auto_repair_attempts = 0
        self.patch_requirement_placeholder = (
            "补充说明：写清楚本次要执行计划中的哪一部分、必须保护的行为、验证要求。大幅调整请重新上传改造计划。"
        )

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

    # ------------------------------------------------------------------
    # Theme & visual helpers
    # ------------------------------------------------------------------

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
        style.configure(
            "Title.TLabel", background=self.colors["bg"], foreground=self.colors["text"], font=("Segoe UI Semibold", 24)
        )
        style.configure(
            "Kicker.TLabel",
            background=self.colors["bg"],
            foreground=self.colors["accent"],
            font=("Segoe UI Semibold", 9),
        )
        style.configure(
            "Subtitle.TLabel", background=self.colors["bg"], foreground=self.colors["muted"], font=("Segoe UI", 10)
        )
        style.configure(
            "SurfaceTitle.TLabel",
            background=self.colors["surface"],
            foreground=self.colors["text"],
            font=("Segoe UI Semibold", 20),
        )
        style.configure(
            "SurfaceMuted.TLabel",
            background=self.colors["surface"],
            foreground=self.colors["muted"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "Section.TLabel",
            background=self.colors["panel"],
            foreground=self.colors["text"],
            font=("Segoe UI Semibold", 14),
        )
        style.configure(
            "CardTitle.TLabel",
            background=self.colors["panel"],
            foreground=self.colors["muted"],
            font=("Segoe UI Semibold", 9),
        )
        style.configure(
            "CardValue.TLabel",
            background=self.colors["panel"],
            foreground=self.colors["text"],
            font=("Segoe UI Semibold", 18),
        )
        style.configure(
            "CardDetail.TLabel", background=self.colors["panel"], foreground=self.colors["muted"], font=("Segoe UI", 9)
        )
        style.configure(
            "Ok.TLabel", background=self.colors["panel"], foreground=self.colors["ok"], font=("Segoe UI Semibold", 18)
        )
        style.configure(
            "Warn.TLabel",
            background=self.colors["panel"],
            foreground=self.colors["warn"],
            font=("Segoe UI Semibold", 18),
        )
        style.configure(
            "Danger.TLabel",
            background=self.colors["panel"],
            foreground=self.colors["danger"],
            font=("Segoe UI Semibold", 18),
        )
        style.configure("Muted.TLabel", background=self.colors["panel"], foreground=self.colors["muted"])
        style.configure(
            "HeaderDetail.TLabel", background=self.colors["bg"], foreground=self.colors["muted"], font=("Segoe UI", 9)
        )
        style.configure(
            "Success.TLabel",
            background=self.colors["panel"],
            foreground=self.colors["ok"],
            font=("Segoe UI Semibold", 10),
        )
        style.configure(
            "TButton",
            background=self.colors["panel_2"],
            foreground=self.colors["text"],
            borderwidth=0,
            focusthickness=0,
            padding=(12, 7),
        )
        style.map("TButton", background=[("active", self.colors["line"])], foreground=[("active", self.colors["text"])])
        style.configure(
            "Accent.TButton", background=self.colors["accent"], foreground="#FFFFFF", font=("Segoe UI Semibold", 10)
        )
        style.map("Accent.TButton", background=[("active", "#3B82F6")], foreground=[("active", "#FFFFFF")])
        style.configure("TCheckbutton", background=self.colors["panel"], foreground=self.colors["text"])
        style.map(
            "TCheckbutton", background=[("active", self.colors["panel"])], foreground=[("active", self.colors["text"])]
        )
        style.configure(
            "TEntry",
            fieldbackground=self.colors["panel"],
            foreground=self.colors["text"],
            bordercolor=self.colors["line"],
            lightcolor=self.colors["line"],
            darkcolor=self.colors["line"],
        )
        style.configure(
            "TCombobox",
            fieldbackground=self.colors["panel"],
            foreground=self.colors["text"],
            bordercolor=self.colors["line"],
            arrowcolor=self.colors["accent"],
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", self.colors["panel"])],
            foreground=[("readonly", self.colors["text"])],
        )
        style.configure("TNotebook", background=self.colors["bg"], borderwidth=0)
        style.configure("Hidden.TNotebook", background=self.colors["bg"], borderwidth=0)
        try:
            style.layout("Hidden.TNotebook.Tab", [])
        except tk.TclError:
            pass
        style.configure(
            "TNotebook.Tab",
            background=self.colors["surface"],
            foreground=self.colors["muted"],
            padding=(14, 9),
            borderwidth=0,
            font=("Segoe UI Semibold", 10),
        )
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
        return getattr(Image, "Resampling", Image).LANCZOS

    def _phoenix_sidebar_image(self, width: int, height: int, eye_y_target: int | None = None) -> Any | None:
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

    def _phoenix_line_logo(self, size: int) -> Any | None:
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
        resized = crop.resize(
            (max(1, int(crop.width * scale)), max(1, int(crop.height * scale))), self._image_resample()
        )
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.paste(resized, ((size - resized.width) // 2, (size - resized.height) // 2), resized)
        photo = ImageTk.PhotoImage(canvas)
        self._image_cache[key] = photo
        return photo

    # ------------------------------------------------------------------
    # Layout construction
    # ------------------------------------------------------------------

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
        ttk.Label(
            brand, text="Multi-model operations, safety, and feedback in one surface.", style="Subtitle.TLabel"
        ).pack(anchor=tk.W, pady=(3, 0))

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
                c.create_text(
                    37, text_y + 1, anchor=tk.W, text=label, fill=self.colors["nav"], font=("Segoe UI Semibold", 10)
                )
                c.create_text(
                    36, text_y, anchor=tk.W, text=label, fill=self.colors["nav_muted"], font=("Segoe UI Semibold", 10)
                )

    def _sidebar_nav_index_at(self, y: int) -> int | None:
        item_height = 38
        row = int(y // item_height)
        if 0 <= row < len(self.nav_items):
            return self.nav_items[row][1]
        return None

    def _on_sidebar_nav_click(self, event: tk.Event) -> None:
        index = self._sidebar_nav_index_at(int(event.y))
        if index is not None:
            self.tabs.select(index)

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

    def _on_tab_changed(self, _event: tk.Event | None = None) -> None:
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

    def _animate_tab_focus(self, token: int, meta: dict[str, str], frame: int) -> None:
        if token != self._tab_animation_token or not hasattr(self, "tab_focus_canvas"):
            return
        frames = 12
        progress = min(frame / frames, 1.0)
        eased = 1 - (1 - progress) ** 3
        self._draw_tab_focus(meta, eased)
        if frame < frames:
            self.after(18, lambda: self._animate_tab_focus(token, meta, frame + 1))

    def _draw_tab_focus(self, meta: dict[str, str], progress: float) -> None:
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

    # ------------------------------------------------------------------
    # Config management
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Style helpers
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    def _log(self, text: str) -> None:
        if not hasattr(self, "log_text"):
            return
        self.log_text.insert(tk.END, text.rstrip() + "\n\n")
        self.log_text.see(tk.END)


def main() -> None:
    app = CommitteeApp()
    app.mainloop()
