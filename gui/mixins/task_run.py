"""Task Run panel mixin for CommitteeApp.

Provides the Run Task tab — mode selection, model picking, context file
browsing, output directory configuration, dry-run review, and live committee
execution with background threading.  All methods reference ``self`` from
CommitteeApp; this class has no ``__init__`` of its own.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

try:
    from ...model_committee import (
        MODES,
        TEXT_CONTEXT_EXTENSIONS,
        CommitteeRunner,
        collect_context_paths,
    )
except ImportError:  # pragma: no cover - supports running this file directly.
    try:
        from model_committee import (
            MODES,
            TEXT_CONTEXT_EXTENSIONS,
            CommitteeRunner,
            collect_context_paths,
        )
    except ImportError:
        MODES = []  # type: ignore[assignment]
        TEXT_CONTEXT_EXTENSIONS = set()  # type: ignore[assignment]
        CommitteeRunner = None  # type: ignore[assignment,misc]
        collect_context_paths = None  # type: ignore[assignment]


class TaskRunMixin:
    """Mixin that builds and manages the Run Task tab."""

    # ------------------------------------------------------------------
    # Tab construction
    # ------------------------------------------------------------------

    def _build_task_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Run Task")
        self._remember_tab(
            tab, "Run Task", "Launch dry-runs or live committee calls with selected models and context files."
        )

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
        ttk.Button(left, text="Run Committee", command=self._run_committee, style="Accent.TButton").pack(
            anchor=tk.W, pady=(10, 0)
        )

        ttk.Label(right, text="Task").pack(anchor=tk.W)
        self.task_text = tk.Text(right, height=9, wrap=tk.WORD)
        self.task_text.pack(fill=tk.X, pady=(0, 8))
        self._style_text(self.task_text)
        self.task_text.insert("1.0", "审查这个策略或脚本，找出主要风险、改进建议和下一步验证方式。")
        ttk.Label(right, text="Latest report").pack(anchor=tk.W)
        self.report_text = tk.Text(right, wrap=tk.WORD)
        self.report_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.report_text)

    # ------------------------------------------------------------------
    # Model list refresh
    # ------------------------------------------------------------------

    def _refresh_task_models(self) -> None:
        self.task_models_list.delete(0, tk.END)
        default_models = set(self.config_data.get("settings", {}).get("default_chat_models") or [])
        for name in sorted(self.config_data.get("models", {})):
            self.task_models_list.insert(tk.END, name)
        for idx in range(self.task_models_list.size()):
            if not default_models or self.task_models_list.get(idx) in default_models:
                self.task_models_list.selection_set(idx)

    # ------------------------------------------------------------------
    # File / folder browsing
    # ------------------------------------------------------------------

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
            messagebox.showinfo(
                "No supported files", f"No supported text/code files were found.\n\nSupported extensions:\n{allowed}"
            )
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

    # ------------------------------------------------------------------
    # Quick dry review
    # ------------------------------------------------------------------

    def _quick_dry_review(self) -> None:
        self.task_dry_run_var.set(True)
        self.task_models_list.selection_set(0, tk.END)
        self._run_committee()

    # ------------------------------------------------------------------
    # Committee execution
    # ------------------------------------------------------------------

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

        def work() -> dict[str, str]:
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

        self._run_background(
            "Running committee", work, target_text=self.report_text, on_finish=self._after_committee_run
        )

    def _after_committee_run(self, result: Any) -> None:
        if not isinstance(result, dict) or not result.get("report_path"):
            return
        self._show_report(Path(result["report_path"]), result.get("report", ""))
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_report_index()
