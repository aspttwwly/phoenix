from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass


class InsightsMixin:
    """Mixin for the Optimize / Lab / Insights tab.

    Covers the Optimization Lab text view, routing-strategy snapshot,
    insight range tabs, chart cards (bar and line), interactive chart
    hover/click behaviour, detail drill-down dialog, and the lab
    snapshot refresh.  All methods assume ``self`` is a ``CommitteeApp``
    instance that provides ``colors``, ``config_data``, ``insight_range``,
    ``insight_tab_widgets``, ``insight_chart_canvases``, and helper
    methods such as ``_replace_text``, ``_style_text``, ``_round_rect``,
    and ``_remember_tab``.
    """

    # ------------------------------------------------------------------
    # Tab construction
    # ------------------------------------------------------------------

    def _build_lab_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="04 Optimize")
        self._remember_tab(
            tab, "Optimization Lab", "Evaluation sets, failure samples, prompt versions, and routing strategy."
        )

        left = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(left, text="Optimization Lab", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(
            left, text="Patch Loop 会自动把失败样本、证据、假设和决策沉淀到本地 Research Memory。", style="Muted.TLabel"
        ).pack(anchor=tk.W, pady=(2, 10))
        self.lab_text = tk.Text(left, wrap=tk.WORD)
        self.lab_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.lab_text)

        right = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(14, 0))
        ttk.Label(right, text="Routing Strategy Snapshot", style="Section.TLabel").pack(anchor=tk.W)
        self.routing_text = tk.Text(right, wrap=tk.WORD)
        self.routing_text.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        self._style_text(self.routing_text)
        ttk.Button(right, text="Refresh Snapshot", command=self._refresh_lab_snapshot, style="Accent.TButton").pack(
            anchor=tk.E, pady=(10, 0)
        )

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

    # ------------------------------------------------------------------
    # Range selection & sync
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Data source
    # ------------------------------------------------------------------

    def _insight_data(self, metric: str) -> dict[str, Any]:
        ranges = {
            "Last 3 days": {
                "calls": ("Committee calls by count", "18,642", "+ 2.4%", [0.42, 0.62, 0.76], ("06-17", "06-19")),
                "success": ("Model success rate", "91.6%", "+ 0.8%", [0.50, 0.58, 0.70], ("06-17", "06-19")),
            },
            "Last 7 days": {
                "calls": (
                    "Committee calls by count",
                    "127,273",
                    "+ 6.23%",
                    [0.46, 0.46, 0.58, 0.40, 0.34, 0.54, 0.72],
                    ("06-13", "06-19"),
                ),
                "success": (
                    "Model success rate",
                    "92.28%",
                    "+ 2.1%",
                    [0.47, 0.32, 0.56, 0.46, 0.62, 0.53, 0.78],
                    ("06-13", "06-19"),
                ),
            },
            "Last 1 month": {
                "calls": (
                    "Committee calls by count",
                    "518,904",
                    "+ 11.7%",
                    [0.24, 0.36, 0.31, 0.48, 0.52, 0.46, 0.64, 0.58, 0.72, 0.69, 0.76, 0.82],
                    ("05-20", "06-19"),
                ),
                "success": (
                    "Model success rate",
                    "93.04%",
                    "+ 3.4%",
                    [0.35, 0.42, 0.39, 0.47, 0.55, 0.52, 0.60, 0.58, 0.65, 0.69, 0.72, 0.80],
                    ("05-20", "06-19"),
                ),
            },
            "Last 3 months": {
                "calls": (
                    "Committee calls by count",
                    "1.42M",
                    "+ 18.2%",
                    [0.20, 0.28, 0.34, 0.31, 0.42, 0.50, 0.47, 0.62, 0.58, 0.71, 0.76, 0.88],
                    ("03-19", "06-19"),
                ),
                "success": (
                    "Model success rate",
                    "94.12%",
                    "+ 4.9%",
                    [0.30, 0.33, 0.44, 0.40, 0.51, 0.57, 0.55, 0.63, 0.67, 0.71, 0.78, 0.84],
                    ("03-19", "06-19"),
                ),
            },
        }
        title, value, badge, series, dates = ranges.get(self.insight_range, ranges["Last 7 days"])[metric]
        return {"title": title, "value": value, "badge": badge, "series": series, "dates": dates}

    # ------------------------------------------------------------------
    # Chart card & drawing
    # ------------------------------------------------------------------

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
        canvas.create_text(
            28, 44, anchor=tk.W, text=data["title"], fill=self.colors["text"], font=("Segoe UI Semibold", 12)
        )
        canvas.create_text(
            28, 78, anchor=tk.W, text=data["value"], fill=self.colors["text"], font=("Segoe UI Semibold", 19)
        )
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
            points: list[float] = []
            for idx, item in enumerate(values):
                x = left + (right - left) * idx / max(len(values) - 1, 1)
                y = base - (base - top) * item
                points.extend([x, y])
            canvas.create_line(*points, fill="#36D28F", width=2.5, smooth=True)
        canvas.view_more_bounds = (28, height - 36, 96, height - 12)  # type: ignore[attr-defined]
        canvas.create_text(
            28, height - 24, anchor=tk.W, text="View more", fill=self.colors["accent"], font=("Segoe UI Semibold", 9)
        )

    # ------------------------------------------------------------------
    # Chart interaction
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Lab snapshot refresh
    # ------------------------------------------------------------------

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
            routing_lines.append(
                f"- `{alias}` -> `{item.get('provider')}` / `{item.get('model')}` / roles: {', '.join(item.get('roles') or []) or 'none'}"
            )
        self._replace_text(self.routing_text, "\n".join(routing_lines))
