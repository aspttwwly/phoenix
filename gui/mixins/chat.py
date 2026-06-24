from __future__ import annotations

import datetime as _dt
import json
import tkinter as tk
from collections.abc import Iterable
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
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
    from ..model_committee import (
        IMAGE_CONTEXT_EXTENSIONS,
        MODES,
        TEXT_CONTEXT_EXTENSIONS,
        CommitteeRunner,
        classify_attachment,
        collect_context_paths,
    )
    from ..phoenix_routing import (
        explain_model_selection,
        format_routing_markdown,
        recommend_model_aliases,
    )
    from ..task_plan_generator import (
        build_patch_lab_requirement,
        first_executable_stage_id,
        generate_task_plan,
        summarize_task_plan,
        task_plan_decision_prompts,
    )
    from ..task_plan_schema import load_task_plan
    from ..task_plan_store import TaskPlanStore
except ImportError:  # pragma: no cover - supports running this file directly.
    try:
        from model_committee import (
            IMAGE_CONTEXT_EXTENSIONS,
            MODES,
            TEXT_CONTEXT_EXTENSIONS,
            CommitteeRunner,
            classify_attachment,
            collect_context_paths,
        )
        from phoenix_routing import (
            explain_model_selection,
            format_routing_markdown,
            recommend_model_aliases,
        )
        from task_plan_generator import (
            build_patch_lab_requirement,
            first_executable_stage_id,
            generate_task_plan,
            summarize_task_plan,
            task_plan_decision_prompts,
        )
        from task_plan_schema import load_task_plan
        from task_plan_store import TaskPlanStore
    except ImportError:  # pragma: no cover - stubs for isolated testing.
        IMAGE_CONTEXT_EXTENSIONS = set()  # type: ignore[assignment]
        MODES = ["review"]  # type: ignore[assignment]
        TEXT_CONTEXT_EXTENSIONS = set()  # type: ignore[assignment]
        CommitteeRunner = None  # type: ignore[assignment,misc]
        classify_attachment = None  # type: ignore[assignment]
        collect_context_paths = None  # type: ignore[assignment]
        explain_model_selection = None  # type: ignore[assignment]
        format_routing_markdown = None  # type: ignore[assignment]
        recommend_model_aliases = None  # type: ignore[assignment]
        build_patch_lab_requirement = None  # type: ignore[assignment]
        first_executable_stage_id = None  # type: ignore[assignment]
        generate_task_plan = None  # type: ignore[assignment]
        summarize_task_plan = None  # type: ignore[assignment]
        task_plan_decision_prompts = None  # type: ignore[assignment]
        load_task_plan = None  # type: ignore[assignment]
        TaskPlanStore = None  # type: ignore[assignment,misc]

try:
    from .shared import task_plan_patch_lab_inputs
except ImportError:  # pragma: no cover - supports running this file directly.
    try:
        from shared import task_plan_patch_lab_inputs  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - fallback stub.

        def task_plan_patch_lab_inputs(task_plan: dict[str, Any], stage_id: str = "") -> dict[str, Any]:  # type: ignore[misc]
            return {
                "allowed_root": str(Path.cwd()),
                "target_files": [],
                "stage_id": "",
                "owner_role": "",
                "requirement": "",
                "status": "",
                "confirmed": False,
            }


class ChatMixin:
    """Mixin for the Command Chat tab.

    Covers conversation UI, attachment handling (files, folders, images,
    camera, voice), committee run orchestration with progress tracking,
    task-plan generation / confirmation / Patch-Lab hand-off, and
    research evidence recording.

    All methods assume ``self`` is a ``CommitteeApp`` instance that provides
    the shared helpers (``_replace_text``, ``_append_text``, ``_style_text``,
    ``_style_listbox``, ``_image_resample``, ``_log``, ``_run_background``,
    ``_format_background_result``, ``_config_with_runtime_keys``,
    ``_reload_config_if_changed``, ``_update_dashboard_state``,
    ``_refresh_action_queue``, ``_show_report``, ``_remember_tab``) and the
    standard widget variables created in ``_build_chat_tab``.
    """

    # ------------------------------------------------------------------
    # Build + layout
    # ------------------------------------------------------------------

    def _build_chat_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Command Chat")
        self._remember_tab(
            tab, "Command Chat", "Type a task, attach context files, choose models, and request committee feedback."
        )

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
        ttk.Label(
            left, text="日常入口：输入任务，添加文件，先 dry-run，再按需真实调用模型。", style="Muted.TLabel"
        ).pack(anchor=tk.W, pady=(2, 10))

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
        ttk.Button(composer_buttons, text="Attach Folder", command=self._chat_attach_folder).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(composer_buttons, text="Attach Image", command=self._chat_attach_image).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(composer_buttons, text="Capture Camera", command=self._chat_capture_camera).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(composer_buttons, text="Live Camera", command=self._open_camera_preview).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(composer_buttons, text="Record Voice", command=self._chat_record_voice).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(composer_buttons, text="Template", command=self._chat_insert_template).pack(
            side=tk.LEFT, padx=(8, 0)
        )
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
        ttk.Label(progress_box, textvariable=self.chat_run_detail_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W
        )
        self.chat_run_route_var = tk.StringVar(value="○ Prepare  ○ Planner  ○ Models  ○ Report")
        ttk.Label(progress_box, textvariable=self.chat_run_route_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W, pady=(4, 0)
        )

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
        self.chat_models_list.bind(
            "<<ListboxSelect>>", lambda _event: (self._update_dashboard_state(), self._refresh_chat_routing_preview())
        )

        ttk.Button(right, text="Recommend Models", command=self._chat_recommend_models).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(right, text="Routing Preview").pack(anchor=tk.W)
        self.chat_routing_preview_text = tk.Text(right, width=34, height=9, wrap=tk.WORD)
        self.chat_routing_preview_text.pack(fill=tk.X, pady=(6, 12))
        self._style_text(self.chat_routing_preview_text)
        self._replace_text(self.chat_routing_preview_text, "Select or recommend models to see why they fit this task.")

        ttk.Label(right, text="Task Plan", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(2, 2))
        self.chat_task_plan_status_var = tk.StringVar(value="No task plan yet.")
        ttk.Label(right, textvariable=self.chat_task_plan_status_var, style="Muted.TLabel", wraplength=300).pack(
            anchor=tk.W
        )
        self.chat_task_plan_summary_text = tk.Text(right, width=34, height=8, wrap=tk.WORD)
        self.chat_task_plan_summary_text.pack(fill=tk.X, pady=(6, 6))
        self._style_text(self.chat_task_plan_summary_text)
        self._replace_text(
            self.chat_task_plan_summary_text, "Run a real committee analysis to generate task_plan.json."
        )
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
        self.chat_task_plan_details_button = ttk.Button(
            right, text="Show Details", command=self._toggle_chat_task_plan_details
        )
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

    # ------------------------------------------------------------------
    # Resize handling
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Session management
    # ------------------------------------------------------------------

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

    def _save_chat_event(self, event_type: str, payload: dict[str, Any]) -> None:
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

    # ------------------------------------------------------------------
    # Template + context
    # ------------------------------------------------------------------

    def _chat_insert_template(self) -> None:
        self.chat_prompt_text.delete("1.0", tk.END)
        self.chat_prompt_text.insert("1.0", self._default_chat_template())

    def _max_context_files(self) -> int:
        return int(self.config_data.get("settings", {}).get("max_context_files") or 80)

    # ------------------------------------------------------------------
    # Attachments
    # ------------------------------------------------------------------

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

    def _chat_attachment_route_items(self) -> list[dict[str, str]]:
        return [classify_attachment(path).to_dict() for path in self.chat_attachments]

    def _chat_selected_model_aliases(self) -> list[str]:
        if not hasattr(self, "chat_models_list"):
            return []
        return [self.chat_models_list.get(i) for i in self.chat_models_list.curselection()]

    def _refresh_chat_routing_preview(self) -> None:
        if not hasattr(self, "chat_routing_preview_text"):
            return
        aliases = self._chat_selected_model_aliases()
        if not aliases:
            self._replace_text(
                self.chat_routing_preview_text, "Select or recommend models to see why they fit this task."
            )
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

    def _frame_to_photo(self, frame: Any, width: int = 640, height: int = 420) -> Any | None:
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
                self.chat_drop_zone.configure(
                    text="Install tkinterdnd2 to enable file drag/drop; Attach Files works now."
                )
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

    def _parse_dropped_paths(self, data: str) -> list[str]:
        try:
            items = self.tk.splitlist(data)
        except tk.TclError:
            items = data.split()
        return [str(Path(str(item).strip()).expanduser()) for item in items if str(item).strip()]

    def _chat_drop_attachments(self, event: tk.Event) -> str:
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
            messagebox.showinfo(
                "No supported files", f"No supported text/code files were found.\n\nSupported extensions:\n{allowed}"
            )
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
        self._append_text(
            self.chat_transcript,
            f"\n\n[Images] Attached {added} image file(s). Vision models were selected automatically.\n",
        )

    def _capture_dir(self) -> Path:
        path = self.config_path.parent / "captures"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _chat_capture_camera(self) -> None:
        try:
            import cv2  # type: ignore[import-not-found]
        except Exception:
            messagebox.showerror(
                "Camera unavailable",
                "Camera capture requires OpenCV. Install with: python -m pip install opencv-python",
            )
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
            messagebox.showerror(
                "Camera unavailable",
                "Camera preview requires OpenCV. Install with: python -m pip install opencv-python",
            )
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
        self._append_text(
            self.chat_transcript,
            "\n\n[Camera] Live preview opened. Camera is active until the preview window is closed.\n",
        )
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
        duration = simpledialog.askinteger(
            "Record Voice", "Seconds to record:", minvalue=1, maxvalue=120, initialvalue=10
        )
        if not duration:
            return
        try:
            import wave

            import sounddevice as sd  # type: ignore[import-not-found]
        except Exception:
            messagebox.showerror(
                "Voice recording unavailable",
                "Voice recording requires sounddevice. Install with: python -m pip install sounddevice",
            )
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
        sel = (
            list(self.chat_attachment_inline_list.curselection())
            if hasattr(self, "chat_attachment_inline_list")
            else []
        )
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

    # ------------------------------------------------------------------
    # Run + progress
    # ------------------------------------------------------------------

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

    def _reset_chat_run_progress(self, mode: str, dry_run: bool, models: list[str]) -> None:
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

    def _chat_progress_callback(self, event: dict[str, Any]) -> None:
        self.after(0, lambda payload=dict(event): self._update_chat_run_progress(payload))

    def _update_chat_run_progress(self, event: dict[str, Any]) -> None:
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

        def work() -> dict[str, str]:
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

    # ------------------------------------------------------------------
    # Task plan integration
    # ------------------------------------------------------------------

    def _task_plan_store(self) -> TaskPlanStore:
        return TaskPlanStore(Path(__file__).resolve().parent)

    def _maybe_generate_task_plan_from_chat_result(self, result: dict[str, Any]) -> None:
        if bool(result.get("dry_run")):
            if hasattr(self, "chat_task_plan_status_var"):
                self.chat_task_plan_status_var.set(
                    "Dry run finished. Run real committee analysis to generate a task plan."
                )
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
        for child in (
            getattr(self, "chat_task_plan_decision_frame", []).winfo_children()
            if hasattr(self, "chat_task_plan_decision_frame")
            else []
        ):
            child.destroy()
        if not plan:
            self.chat_task_plan_status_var.set("No task plan yet.")
            if hasattr(self, "chat_task_plan_summary_text"):
                self._replace_text(
                    self.chat_task_plan_summary_text, "Run a real committee analysis to generate task_plan.json."
                )
            if hasattr(self, "chat_task_plan_send_button"):
                latest_exists = self._task_plan_store().latest_path.exists()
                self.chat_task_plan_send_button.configure(
                    state=tk.NORMAL if latest_exists else tk.DISABLED,
                    text="Load Latest & Send To Patch Lab" if latest_exists else "Confirm & Send To Patch Lab",
                )
            return

        prompts = task_plan_decision_prompts(plan)
        status = str(plan.get("status") or "")
        self.chat_task_plan_status_var.set(f"{status} | {Path(path).name if path else '(not saved)'}")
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
        if not getattr(self, "current_task_plan_path", ""):
            if self._load_latest_task_plan_into_chat_panel():
                self._send_current_task_plan_to_patch_lab(show_message=True)
            else:
                messagebox.showerror("Task Plan", "No task_plan.json is available.")
            return
        status = str((getattr(self, "current_task_plan", {}) or {}).get("status") or "")
        if status == "ready_for_execution":
            self._send_current_task_plan_to_patch_lab(show_message=True)
            return
        self._confirm_chat_task_plan()

    def _load_latest_task_plan_into_chat_panel(self) -> bool:
        store = self._task_plan_store()
        if not store.latest_path.exists():
            return False
        try:
            plan = load_task_plan(store.latest_path)
        except Exception as exc:
            messagebox.showerror("Task Plan", f"Could not load latest task plan: {exc}")
            return False
        self.current_task_plan = dict(plan)
        self.current_task_plan_path = str(store.latest_path)
        self.current_task_plan_details_visible = False
        self._refresh_chat_task_plan_panel()
        return True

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

    def _load_task_plan_into_patch_lab(self, task_plan_path: str, plan: dict[str, Any]) -> None:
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

    # ------------------------------------------------------------------
    # Research integration
    # ------------------------------------------------------------------

    def _research_record_chat_report(self, result: dict[str, Any]) -> None:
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
