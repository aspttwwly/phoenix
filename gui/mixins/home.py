"""Home / Safety tab mixin for the Phoenix Command Center GUI.

This module provides ``HomeMixin``, which encapsulates all widget construction
and canvas-drawing logic for the **01 Safety** (Home) tab.  The mixin is
designed to be combined with ``CommitteeApp`` (or any compatible base class)
via multiple inheritance and therefore has no ``__init__`` of its own — it
relies on attributes set by the host class (e.g. ``self.tabs``,
``self.colors``, ``self._image_cache``, ``self.after``).

Methods extracted from ``model_committee_gui.py``:
- ``_build_command_tab`` – builds the entire Home/Safety tab layout
- ``_stat_card`` – simple stat card helper (title + value + detail)
- ``_draw_flow_canvas`` – pipeline flow diagram (Task → Roles → Models → Report)
- ``_circle_image`` – PIL-based anti-aliased circle for flow nodes
- ``_dot_image`` – PIL-based coloured dot indicator
- ``_animate_ambient`` – periodic animation driver for the ambient canvas
- ``_draw_ambient_canvas`` – particle-field visualisation on the ambient canvas
- ``_metric_card`` – canvas-based metric card with accent dot
- ``_round_rect`` – general-purpose rounded-rectangle canvas utility
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageTk
except Exception:  # pragma: no cover - optional visual enhancement.
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]


class HomeMixin:
    """Mixin providing the Home / Safety tab and its supporting canvas utilities.

    Expected host-class attributes (set by ``CommitteeApp.__init__``):
        tabs           – ``ttk.Notebook`` that holds all top-level panels
        colors         – ``dict[str, str]`` mapping semantic names to hex colours
        _image_cache   – ``dict[str, Any]`` shared PIL image cache
        after          – Tk scheduling method (inherited from ``tk.Tk``/``Toplevel``)
        _remember_tab  – callback used to register tab metadata for help/tooltips

    The mixin also references several callbacks that live on the host class:
        _show_autopilot_tab, _quick_dry_review, _load_latest_report,
        _update_dashboard_state, _build_insight_tabs, _chart_card
    These are *not* defined here; they remain on their respective mixins or
    on ``CommitteeApp`` itself.
    """

    # ------------------------------------------------------------------
    # Tab construction
    # ------------------------------------------------------------------

    def _build_command_tab(self) -> None:
        """Build the **01 Safety** (Home) tab and pack it into ``self.tabs``."""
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
        ttk.Label(
            tab, text="Track committee activity and model reliability over time.", style="SurfaceMuted.TLabel"
        ).pack(anchor=tk.W, pady=(0, 8))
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
        self.home_stage_plan_detail_var = tk.StringVar(
            value="Open Autopilot to inspect current objective and blockers."
        )
        ttk.Label(left, textvariable=self.home_stage_plan_value_var, style="CardValue.TLabel").pack(
            anchor=tk.W, pady=(6, 0)
        )
        ttk.Label(left, textvariable=self.home_stage_plan_detail_var, style="CardDetail.TLabel", wraplength=620).pack(
            anchor=tk.W, pady=(4, 0)
        )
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
        ttk.Button(quick, text="Run Dry Review", command=self._quick_dry_review, style="Accent.TButton").pack(
            side=tk.LEFT
        )
        ttk.Button(quick, text="Load Latest Report", command=self._load_latest_report).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(quick, text="Refresh Dashboard", command=self._update_dashboard_state).pack(
            side=tk.LEFT, padx=(8, 0)
        )

    # ------------------------------------------------------------------
    # Canvas / drawing utilities
    # ------------------------------------------------------------------

    def _round_rect(self, canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, radius: int, **kwargs: Any) -> int:
        """Draw a smooth rounded rectangle on *canvas* and return the item id."""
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
        """Create a canvas-based metric card with an accent dot indicator."""
        canvas = tk.Canvas(parent, height=118, bg=self.colors["surface"], bd=0, highlightthickness=0)

        def draw(*_args: Any) -> None:
            width = max(canvas.winfo_width(), 180)
            height = 118
            canvas.delete("all")
            self._round_rect(canvas, 8, 12, width - 2, height - 2, 16, fill="#E7ECF6", outline="")
            self._round_rect(canvas, 2, 4, width - 8, height - 10, 16, fill="#FFFFFF", outline="#EDF2FA")
            canvas.create_text(
                24, 32, anchor=tk.W, text=title, fill=self.colors["muted"], font=("Segoe UI Semibold", 9)
            )
            canvas.create_text(
                24, 68, anchor=tk.W, text=value_var.get(), fill=self.colors["text"], font=("Segoe UI Semibold", 22)
            )
            canvas.create_text(
                24, 96, anchor=tk.W, text=detail_var.get(), fill=self.colors["muted"], font=("Segoe UI", 9)
            )
            dot = self._dot_image(16, accent)
            if dot is not None:
                canvas.create_image(width - 32, 35, image=dot)
            else:
                canvas.create_oval(width - 40, 27, width - 24, 43, fill=accent, outline="")

        canvas.bind("<Configure>", draw)
        value_var.trace_add("write", draw)
        detail_var.trace_add("write", draw)
        return canvas

    def _stat_card(self, parent: ttk.Frame, title: str, value_var: tk.StringVar, detail_var: tk.StringVar) -> ttk.Frame:
        """Simple panel-based stat card with title, value, and detail labels."""
        frame = ttk.Frame(parent, padding=14, style="Panel.TFrame")
        ttk.Label(frame, text=title.upper(), style="CardTitle.TLabel").pack(anchor=tk.W)
        ttk.Label(frame, textvariable=value_var, style="CardValue.TLabel").pack(anchor=tk.W, pady=(8, 0))
        ttk.Label(frame, textvariable=detail_var, style="CardDetail.TLabel").pack(anchor=tk.W, pady=(6, 0))
        return frame

    # ------------------------------------------------------------------
    # Flow canvas (pipeline diagram)
    # ------------------------------------------------------------------

    def _draw_flow_canvas(self) -> None:
        """Render the Task → Roles → Models → Report pipeline diagram."""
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
        c.create_text(
            216,
            20,
            text="controlled context -> role dispatch -> traceable synthesis",
            fill=self.colors["muted"],
            font=("Segoe UI", 9),
        )

    # ------------------------------------------------------------------
    # PIL image helpers
    # ------------------------------------------------------------------

    def _circle_image(self, diameter: int) -> Any | None:
        """Return an anti-aliased circle ``PhotoImage`` (cached), or *None* if PIL is unavailable."""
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
        resample = getattr(Image, "Resampling", Image).LANCZOS
        image = image.resize((diameter, diameter), resample)
        photo = ImageTk.PhotoImage(image)
        self._image_cache[key] = photo
        return photo

    def _dot_image(self, diameter: int, color: str) -> Any | None:
        """Return a solid-coloured dot ``PhotoImage`` (cached), or *None* if PIL is unavailable."""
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
        resample = getattr(Image, "Resampling", Image).LANCZOS
        image = image.resize((diameter, diameter), resample)
        photo = ImageTk.PhotoImage(image)
        self._image_cache[key] = photo
        return photo

    # ------------------------------------------------------------------
    # Ambient canvas animation
    # ------------------------------------------------------------------

    def _animate_ambient(self) -> None:
        """Periodic tick that redraws the ambient particle canvas every ~90 ms."""
        if hasattr(self, "ambient_canvas"):
            self._ambient_tick += 1
            self._draw_ambient_canvas(self._ambient_tick)
        self.after(90, self._animate_ambient)

    def _draw_ambient_canvas(self, tick: int) -> None:
        """Draw the animated particle-field visualisation on the ambient canvas."""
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
        points: list[tuple[float, float, float]] = []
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
        canvas.create_oval(
            center_x - orbit * 1.35,
            center_y - orbit * 0.76,
            center_x + orbit * 1.35,
            center_y + orbit * 0.76,
            outline="#DDE5FF",
            width=1,
        )
        canvas.create_oval(
            center_x - orbit * 0.92,
            center_y - orbit * 0.50,
            center_x + orbit * 0.92,
            center_y + orbit * 0.50,
            outline="#E6ECFF",
            width=1,
        )

        canvas.create_text(
            28,
            34,
            anchor=tk.W,
            text="MODEL OPERATIONS FIELD",
            fill=self.colors["accent"],
            font=("Segoe UI Semibold", 9),
        )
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
