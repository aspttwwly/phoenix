"""Dashboard panel mixin for CommitteeApp.

Provides the Actions, Trace/Evidence, and Log tabs — covering action queue
management, report browsing and indexing, raw trace inspection, and the
system log panel.  All methods reference ``self`` from CommitteeApp; this
class has no ``__init__`` of its own.
"""

from __future__ import annotations

import datetime as _dt
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


class DashboardMixin:
    """Mixin that builds and manages the Actions, Evidence/Trace, and Log tabs."""

    # ------------------------------------------------------------------
    # Actions tab
    # ------------------------------------------------------------------

    def _build_actions_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="02 Actions")
        self._remember_tab(tab, "Action Queue", "Approvals, failed tasks, model conflicts, and human confirmations.")

        left = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(left, text="Action Queue", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Label(left, text="只显示需要你处理、批准或复核的事项。", style="Muted.TLabel").pack(
            anchor=tk.W, pady=(2, 10)
        )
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

    def _refresh_action_queue(self) -> None:
        if not hasattr(self, "action_list"):
            return
        providers = self.config_data.get("providers", {})
        models = self.config_data.get("models", {})
        roles = self.config_data.get("roles", {})
        self.action_items: list[dict[str, str]] = []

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

    # ------------------------------------------------------------------
    # Trace / Evidence tab
    # ------------------------------------------------------------------

    def _build_trace_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="03 Evidence")
        self._remember_tab(
            tab, "Evidence Trace", "Model comparisons, raw prompts, outputs, reports, and source records."
        )

        left = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="Trace Sources", style="Section.TLabel").pack(anchor=tk.W)
        ttk.Button(left, text="Load Latest Report", command=self._load_latest_report, style="Accent.TButton").pack(
            fill=tk.X, pady=(12, 6)
        )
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

    def _browse_report(self) -> None:
        path = filedialog.askopenfilename(
            title="Open committee report",
            filetypes=[("Markdown report", "report.md"), ("Markdown files", "*.md"), ("All files", "*.*")],
        )
        if path:
            self._show_report(Path(path))

    def _show_report(self, path: Path, content: str | None = None) -> None:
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

    def _report_summary(self, path: Path) -> dict[str, str]:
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

    def _report_candidates(self) -> list[Path]:
        """Return all ``report.md`` paths under ``runs/``, newest first."""
        runs_dir = Path.cwd() / "runs"
        if not runs_dir.exists():
            return []
        paths = sorted(runs_dir.glob("*/report.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        return paths

    def _latest_report(self) -> Path | None:
        """Return the most recent ``report.md`` path, or None."""
        candidates = self._report_candidates()
        return candidates[0] if candidates else None

    def _load_latest_report(self) -> None:
        path = self._latest_report()
        if not path:
            messagebox.showinfo("Latest report", "No report.md found under runs/.")
            return
        self._show_report(path)

    # ------------------------------------------------------------------
    # Log tab
    # ------------------------------------------------------------------

    def _build_log_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Log")
        self._remember_tab(tab, "System Log", "Background actions, connection tests, report loading, and run status.")
        self.log_text = tk.Text(tab, wrap=tk.WORD)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.log_text)
