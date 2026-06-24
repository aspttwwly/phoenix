"""Shared helpers and mixin utilities for the Phoenix Command Center GUI.

This module contains:
- Module-level helper functions used across multiple GUI panels (semantic gate
  summaries, patch-lab input resolution, diff-check guidance).
- ``SharedMixin`` – a mixin class providing common Tkinter widget helpers,
  background-task orchestration, and logging that every panel can inherit.
"""

from __future__ import annotations

import threading
import tkinter as tk
from collections.abc import Callable, Iterable
from pathlib import Path
from tkinter import messagebox
from typing import Any

# ---------------------------------------------------------------------------
# Module-level helper functions
# ---------------------------------------------------------------------------


def semantic_gate_summary_from_patch_loop(result: dict[str, Any]) -> dict[str, Any]:
    """Build a normalised semantic-gate summary dict from a patch-loop result.

    The returned dict always contains the keys expected by downstream
    formatters and UI widgets so callers never need to guard against
    ``KeyError``.
    """
    summary: dict[str, Any] = {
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
    latest: dict[str, Any] = {}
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

    evidence_files: list[dict[str, str]] = []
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


def task_plan_patch_lab_inputs(task_plan: dict[str, Any], stage_id: str = "") -> dict[str, Any]:
    """Derive Patch-Lab input parameters from a task plan and optional stage id.

    Depends on ``first_executable_stage_id`` and ``build_patch_lab_requirement``
    which are imported from :mod:`task_plan_generator` at runtime by the main
    GUI module.  When this function is called from extracted code those helpers
    must be passed in or re-imported.
    """
    # Local imports to avoid circular dependency when this module is imported
    # before the main GUI module finishes loading.
    try:
        from ..task_plan_generator import build_patch_lab_requirement, first_executable_stage_id
    except ImportError:
        try:
            from task_plan_generator import (  # type: ignore[no-redef]
                build_patch_lab_requirement,
                first_executable_stage_id,
            )
        except ImportError:  # pragma: no cover – fallback stubs

            def first_executable_stage_id(tp):  # type: ignore[no-redef]
                return ""

            def build_patch_lab_requirement(tp, **kw):  # type: ignore[no-redef]
                return ""

    assets = task_plan.get("source_assets") if isinstance(task_plan, dict) else {}
    workflow = task_plan.get("workflow") if isinstance(task_plan, dict) else []
    selected_stage_id = stage_id or first_executable_stage_id(task_plan)
    selected_stage: dict[str, Any] = {}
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


def resolve_patch_target_inputs(allowed_root: str | Path, raw_inputs: Iterable[str]) -> list[str]:
    """Resolve raw patch-target strings to absolute paths under *allowed_root*."""
    root = Path(allowed_root or Path.cwd()).expanduser()
    try:
        root = root.resolve()
    except Exception:
        pass
    resolved: list[str] = []
    for raw in raw_inputs:
        text = str(raw or "").strip()
        if not text:
            continue
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = root / path
        resolved.append(str(path))
    return resolved


def format_semantic_gate_summary(summary: dict[str, Any]) -> str:
    """Render a human-readable Markdown string from a semantic-gate summary dict."""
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
    """Return whether the *Repair Current Diff* button should be enabled."""
    return bool(diff_ready and not diff_checked and not busy)


def patch_auto_repair_diff_format_allowed(source_kind: str) -> bool:
    """Return whether auto-repair of diff formatting is allowed for *source_kind*."""
    return str(source_kind or "").strip() == "direct_diff"


def patch_diff_check_failure_guidance(action_label: str = "Repair Current Diff") -> str:
    """Return user-facing guidance text shown after a diff check failure."""
    return (
        "\n\nNext action:\n"
        f"- Click `{action_label}` to ask the patch models for a minimal diff-format repair.\n"
        "- Or edit the diff manually, then click `Check Current Diff` again.\n"
        "- Do not approve or apply until Check passes."
    )


# ---------------------------------------------------------------------------
# SharedMixin – common Tkinter widget & background-task helpers
# ---------------------------------------------------------------------------


class SharedMixin:
    """Mixin providing shared utility methods for CommitteeApp panels.

    Every method assumes the host class exposes at minimum:
    * ``config_data`` – the loaded configuration dict (for ``_remote_aliases``).
    * ``log_text``   – a ``tk.Text`` widget used as the application log
      (for ``_log``).
    * ``after()``    – the standard Tk ``after`` scheduler (inherited from
      the Tk root window).
    """

    # -- Text-widget helpers -------------------------------------------------

    def _replace_text(self, widget: tk.Text, value: str) -> None:
        """Clear *widget* and insert *value*."""
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)

    def _append_text(self, widget: tk.Text, value: str) -> None:
        """Append *value* to *widget* and scroll to the end."""
        widget.insert(tk.END, value)
        widget.see(tk.END)

    # -- Listbox helpers -----------------------------------------------------

    def _selected_from(self, listbox: tk.Listbox) -> str:
        """Return the first selected item in *listbox*, or ``""``."""
        sel = listbox.curselection()
        return listbox.get(sel[0]) if sel else ""

    def _selected_values(self, listbox: tk.Listbox) -> list[str]:
        """Return all selected items in *listbox* as a list of strings."""
        return [listbox.get(i) for i in listbox.curselection()]

    # -- Config helpers ------------------------------------------------------

    def _remote_aliases(self, aliases: list[str]) -> list[str]:
        """Filter *aliases* to only those backed by a remote (non-local) provider."""
        providers = self.config_data.get("providers", {})  # type: ignore[attr-defined]
        models = self.config_data.get("models", {})  # type: ignore[attr-defined]
        remote: list[str] = []
        for alias in aliases:
            provider_id = models.get(alias, {}).get("provider")
            if provider_id and not providers.get(provider_id, {}).get("local", False):
                remote.append(alias)
        return remote

    # -- Background-task orchestration ---------------------------------------

    def _run_background(
        self,
        label: str,
        func: Callable[[], Any],
        target_text: tk.Text | None = None,
        append_target: bool = False,
        on_finish: Callable[[Any], None] | None = None,
    ) -> None:
        """Execute *func* in a daemon thread and route the result back to the UI.

        Parameters
        ----------
        label:
            Human-readable label logged at start and finish.
        func:
            Zero-argument callable executed on the background thread.
        target_text:
            Optional ``tk.Text`` widget to receive the formatted result.
        append_target:
            If ``True``, append to *target_text*; otherwise replace its content.
        on_finish:
            Optional callback invoked on the main thread with the raw result.
        """
        self._log(f"{label}...")  # type: ignore[attr-defined]

        def worker() -> None:
            try:
                result = func()
            except Exception as exc:
                result = f"ERROR: {exc}"
            self.after(0, lambda: self._finish_background(label, result, target_text, append_target, on_finish))  # type: ignore[attr-defined]

        threading.Thread(target=worker, daemon=True).start()

    def _format_background_result(self, result: Any) -> str:
        """Convert a background-task result into a displayable string."""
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
        target_text: tk.Text | None,
        append_target: bool,
        on_finish: Callable[[Any], None] | None,
    ) -> None:
        """Post-process a completed background task on the main thread."""
        result_text = self._format_background_result(result)
        self._log(f"{label} finished.\n{result_text}")  # type: ignore[attr-defined]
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

    # -- Logging -------------------------------------------------------------

    def _log(self, text: str) -> None:
        """Append *text* to the application log widget (if present)."""
        if not hasattr(self, "log_text"):
            return
        self.log_text.insert(tk.END, text.rstrip() + "\n\n")  # type: ignore[attr-defined]
        self.log_text.see(tk.END)  # type: ignore[attr-defined]
