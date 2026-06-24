from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass


class ResearchMixin:
    """Mixin for the Research tab.

    Covers project management, hypotheses, evidence notes, decisions,
    failed samples, eval-case promotion, report attachment, and the
    project memory summary view.  All methods assume ``self`` is a
    ``CommitteeApp`` instance that provides ``research_store``,
    ``_replace_text``, ``_style_listbox``, ``_style_text``,
    ``_latest_report``, and the standard widget variables created in
    ``_build_research_tab``.
    """

    # ------------------------------------------------------------------
    # Tab construction
    # ------------------------------------------------------------------

    def _build_research_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Research")
        self._remember_tab(
            tab, "Research", "Projects, hypotheses, evidence, decisions, failed samples, and evaluation cases."
        )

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
        ttk.Entry(setup, textvariable=self.research_question_var).grid(
            row=1, column=1, sticky=tk.EW, padx=(8, 0), pady=3
        )
        ttk.Label(setup, text="Tags").grid(row=2, column=0, sticky=tk.W, pady=3)
        ttk.Entry(setup, textvariable=self.research_tags_var).grid(row=2, column=1, sticky=tk.EW, padx=(8, 0), pady=3)
        setup.columnconfigure(1, weight=1)

        setup_buttons = ttk.Frame(form, style="Panel.TFrame")
        setup_buttons.pack(fill=tk.X)
        ttk.Button(setup_buttons, text="New Project", command=self._research_new_project, style="Accent.TButton").pack(
            side=tk.LEFT
        )
        ttk.Button(setup_buttons, text="Attach Latest Report", command=self._research_attach_latest_report).pack(
            side=tk.LEFT, padx=(8, 0)
        )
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
        ttk.Entry(failure_buttons, textvariable=self.research_failure_id_var, width=20).pack(
            side=tk.LEFT, padx=(8, 8), fill=tk.X, expand=True
        )
        ttk.Button(failure_buttons, text="Make Eval Case", command=self._research_failure_to_eval).pack(side=tk.LEFT)

        ttk.Label(form, text="Project Memory").pack(anchor=tk.W, pady=(12, 2))
        self.research_summary_text = tk.Text(form, height=10, wrap=tk.WORD)
        self.research_summary_text.pack(fill=tk.BOTH, expand=True)
        self._style_text(self.research_summary_text)
        self._replace_text(self.research_summary_text, "Select or create a research project.")

    # ------------------------------------------------------------------
    # Project list helpers
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # CRUD operations
    # ------------------------------------------------------------------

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
            record = self.research_store.add_eval_case_from_failure(
                project_id, self.research_failure_id_var.get().strip()
            )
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
        lines.extend(
            [f"- {item.get('id')}: {item.get('reason') or item.get('task')}" for item in failures] or ["- none"]
        )
        lines.append("")
        lines.append("Recent eval cases:")
        lines.extend([f"- {item.get('id')}: from {item.get('source_failure_id')}" for item in eval_cases] or ["- none"])
        self._replace_text(self.research_summary_text, "\n".join(lines))
        self._refresh_research_projects()
