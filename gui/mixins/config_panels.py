"""Configuration panel mixin for the Phoenix Command Center GUI.

This module provides ``ConfigPanelsMixin``, which owns every method related to
the four configuration tabs – **Providers**, **Models**, **Roles**, and
**Settings** – plus shared refresh / dashboard-state helpers.

The mixin is designed to be combined with ``CommitteeApp`` (or any class that
exposes the same instance attributes).  It does **not** define ``__init__``;
all required widgets, variables, and data structures are expected to already
exist on ``self`` when these methods are called.
"""

from __future__ import annotations

import datetime as _dt
import os
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

try:
    from ..model_committee import CommitteeRunner, explain_provider_error
    from ..ollama_model_profiles import apply_ollama_model_profiles, format_ollama_profile_report
    from ..phoenix_routing import build_model_profile, profile_summary
except ImportError:  # pragma: no cover
    try:
        from model_committee import CommitteeRunner, explain_provider_error
        from ollama_model_profiles import apply_ollama_model_profiles, format_ollama_profile_report
        from phoenix_routing import build_model_profile, profile_summary
    except ImportError:  # pragma: no cover
        pass


class ConfigPanelsMixin:
    """Mixin providing all configuration-tab builders and CRUD operations.

    Covers the Providers, Models, Roles, and Settings tabs as well as
    cross-cutting helpers such as ``_refresh_all`` and
    ``_update_dashboard_state``.
    """

    # ------------------------------------------------------------------
    # Providers tab
    # ------------------------------------------------------------------

    def _build_providers_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Providers")
        self._remember_tab(
            tab, "Providers", "Register model endpoints, runtime keys, connection tests, and local/remote status."
        )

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
        ttk.Checkbutton(form, text="Local provider", variable=self.provider_local_var).grid(
            row=6, column=1, sticky=tk.W, pady=4
        )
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
        self._replace_text(
            self.provider_health_text, "Run Health Check All to test configured providers and explain failures."
        )

        form.columnconfigure(1, weight=1)
        form.rowconfigure(9, weight=1)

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
        current = dict(self.config_data.setdefault("providers", {}).get(name, {}))
        current.update(
            {
                "type": self.provider_type_var.get().strip() or "openai_compatible",
                "base_url": self.provider_base_url_var.get().strip(),
                "api_key_env": self.provider_api_key_env_var.get().strip(),
                "api_key": key if self.provider_save_key_var.get() else "",
                "local": bool(self.provider_local_var.get()),
                "timeout_seconds": int(self.provider_timeout_var.get() or 120),
            }
        )
        self.config_data.setdefault("providers", {})[name] = current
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

    def _provider_key_source(self, provider: dict[str, Any]) -> str:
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

        def work() -> dict[str, Any]:
            config = self._config_with_runtime_keys()
            runner = CommitteeRunner(config, self.config_path)
            results: list[dict[str, Any]] = []
            for name, provider in config.get("providers", {}).items():
                base_url = str(provider.get("base_url") or "").strip()
                entry: dict[str, Any] = {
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

    def _refresh_providers(self) -> None:
        self.provider_list.delete(0, tk.END)
        for name in sorted(self.config_data.get("providers", {})):
            self.provider_list.insert(tk.END, name)
        values = sorted(self.config_data.get("providers", {}))
        self.model_provider_combo["values"] = values
        if self.model_provider_var.get() in self.provider_model_cache:
            self._apply_model_name_values(self.model_provider_var.get())

    # ------------------------------------------------------------------
    # Models tab
    # ------------------------------------------------------------------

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
        self.model_provider_combo.bind(
            "<<ComboboxSelected>>", lambda _event: self._apply_model_name_values(self.model_provider_var.get())
        )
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
        ttk.Button(buttons, text="Discover Models", command=self._discover_models_for_model_provider).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(buttons, text="Sync Ollama Profiles", command=self._sync_ollama_model_profiles).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        form.columnconfigure(1, weight=1)
        form.rowconfigure(5, weight=1)
        form.rowconfigure(6, weight=1)
        form.rowconfigure(7, weight=1)
        form.rowconfigure(8, weight=1)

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
                self._replace_text(
                    self.model_profile_text, profile_summary(build_model_profile(self.config_data, alias))
                )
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
        current.update(
            {
                "provider": self.model_provider_var.get().strip(),
                "model": self.model_name_var.get().strip(),
                "roles": roles,
                "tags": tags,
                "instructions": self.model_instructions_text.get("1.0", tk.END).strip(),
                "temperature": float(self.model_temperature_var.get() or 0.2),
                "max_tokens": int(self.model_max_tokens_var.get() or 2048),
            }
        )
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
        self._run_background(
            f"Testing model {alias}", lambda: CommitteeRunner(self._config_with_runtime_keys()).test_model(alias)
        )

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

    def _sync_ollama_model_profiles(self) -> None:
        provider = self.model_provider_var.get().strip() or "ollama_local"
        provider_cfg = self.config_data.get("providers", {}).get(provider, {})
        base_url = str(provider_cfg.get("base_url") or "").lower()
        if "ollama" not in provider.lower() and "11434" not in base_url:
            messagebox.showerror("Ollama Profiles", "Select an Ollama provider before syncing model profiles.")
            return

        def work() -> dict[str, Any]:
            records = CommitteeRunner(self._config_with_runtime_keys()).list_provider_model_details(provider)
            return {
                "text": f"Fetched {len(records)} Ollama model record(s) from {provider}.",
                "records": records,
                "provider": provider,
            }

        self._run_background(
            f"Syncing Ollama model profiles from {provider}",
            work,
            target_text=self.model_profile_text,
            on_finish=self._after_sync_ollama_model_profiles,
        )

    def _after_sync_ollama_model_profiles(self, result: Any) -> None:
        if not isinstance(result, dict) or not isinstance(result.get("records"), list):
            return
        provider = str(result.get("provider") or self.model_provider_var.get().strip() or "ollama_local")
        updated_config, report = apply_ollama_model_profiles(self.config_data, result["records"], provider_id=provider)
        self.config_data = updated_config
        self._refresh_models()
        self._refresh_task_models()
        self._refresh_chat_models()
        self._update_dashboard_state()
        self._refresh_action_queue()
        self._refresh_lab_snapshot()
        self._save_config()
        report_text = format_ollama_profile_report(report, self.config_data)
        if hasattr(self, "model_profile_text"):
            self._replace_text(self.model_profile_text, report_text)
        self._log(report_text)

    def _refresh_models(self) -> None:
        self.model_list.delete(0, tk.END)
        for name in sorted(self.config_data.get("models", {})):
            self.model_list.insert(tk.END, name)

    # ------------------------------------------------------------------
    # Roles tab
    # ------------------------------------------------------------------

    def _build_roles_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Roles")
        self._remember_tab(
            tab, "Roles", "Define the operating doctrine for planners, reviewers, debuggers, and specialists."
        )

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

    def _refresh_roles(self) -> None:
        self.role_list.delete(0, tk.END)
        self.model_roles_list.delete(0, tk.END)
        for name in sorted(self.config_data.get("roles", {})):
            self.role_list.insert(tk.END, name)
            self.model_roles_list.insert(tk.END, name)

    # ------------------------------------------------------------------
    # Settings tab
    # ------------------------------------------------------------------

    def _build_settings_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=14, style="Surface.TFrame")
        self.tabs.add(tab, text="Settings")
        self._remember_tab(tab, "Settings", "Context budget, concurrency, timeout, and default routing controls.")

        shell = ttk.Frame(tab, padding=16, style="Panel.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        form = ttk.Frame(shell, style="Panel.TFrame")
        form.pack(fill=tk.X)
        ttk.Label(form, text="Context Budget", style="Section.TLabel").grid(
            row=0, column=0, columnspan=3, sticky=tk.W, pady=(0, 12)
        )

        self.setting_max_file_chars_var = tk.StringVar()
        self.setting_max_total_context_chars_var = tk.StringVar()
        self.setting_max_context_files_var = tk.StringVar()
        self.setting_timeout_seconds_var = tk.StringVar()
        self.setting_max_workers_var = tk.StringVar()
        self.setting_code_index_enabled_var = tk.BooleanVar(value=True)
        self.setting_code_index_max_snippets_var = tk.StringVar()
        self.setting_code_index_context_radius_var = tk.StringVar()

        self._settings_row(
            form,
            "Single file context chars",
            self.setting_max_file_chars_var,
            "Maximum characters read from each attached file.",
            1,
        )
        self._settings_row(
            form,
            "Total task context chars",
            self.setting_max_total_context_chars_var,
            "Total character budget shared by all attached files.",
            2,
        )
        self._settings_row(
            form,
            "Folder file limit",
            self.setting_max_context_files_var,
            "Maximum text/code files collected from one folder attachment.",
            3,
        )
        self._settings_row(
            form,
            "Timeout seconds",
            self.setting_timeout_seconds_var,
            "Per-provider call timeout used by committee runs.",
            4,
        )
        self._settings_row(
            form, "Max workers", self.setting_max_workers_var, "Parallel model calls. Keep 1 for large local models.", 5
        )
        ttk.Checkbutton(form, text="Enable code index context", variable=self.setting_code_index_enabled_var).grid(
            row=6, column=1, sticky=tk.W, pady=5, padx=(8, 8)
        )
        self._settings_row(
            form,
            "Code index snippets",
            self.setting_code_index_max_snippets_var,
            "Maximum related code snippets prepended before full files.",
            7,
        )
        self._settings_row(
            form,
            "Snippet context radius",
            self.setting_code_index_context_radius_var,
            "Lines included before and after each matched symbol.",
            8,
        )

        buttons = ttk.Frame(form, style="Panel.TFrame")
        buttons.grid(row=9, column=1, sticky=tk.W, pady=(14, 0))
        ttk.Button(buttons, text="Save Settings", command=self._save_settings).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Reload Values", command=lambda: self._load_settings_fields(True)).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        self.setting_save_status_var = tk.StringVar(value="")
        ttk.Label(buttons, textvariable=self.setting_save_status_var, style="Success.TLabel").pack(
            side=tk.LEFT, padx=(12, 0)
        )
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

    def _row_entry(self, parent: ttk.Frame, label: str, var: tk.StringVar, row: int, show: str = "") -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
        ttk.Entry(parent, textvariable=var, show=show).grid(row=row, column=1, sticky=tk.EW, pady=4)

    def _load_settings_fields(self, announce: bool = False) -> None:
        if not hasattr(self, "setting_max_file_chars_var"):
            return
        settings = self.config_data.setdefault("settings", {})
        self.setting_max_file_chars_var.set(str(settings.get("max_file_chars", 200000)))
        self.setting_max_total_context_chars_var.set(str(settings.get("max_total_context_chars", 300000)))
        self.setting_max_context_files_var.set(str(settings.get("max_context_files", 80)))
        self.setting_timeout_seconds_var.set(str(settings.get("timeout_seconds", 240)))
        self.setting_max_workers_var.set(str(settings.get("max_workers", 1)))
        self.setting_code_index_enabled_var.set(bool(settings.get("code_index_enabled", True)))
        self.setting_code_index_max_snippets_var.set(str(settings.get("code_index_max_snippets", 12)))
        self.setting_code_index_context_radius_var.set(str(settings.get("code_index_context_radius", 8)))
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

    def _split_setting_list(self, value: str) -> list[str]:
        parts = value.replace(";", "\n").replace(",", "\n").splitlines()
        return [part.strip() for part in parts if part.strip()]

    def _save_settings(self) -> None:
        try:
            max_file_chars = self._positive_int_from_setting(
                self.setting_max_file_chars_var, "Single file context chars"
            )
            max_total_context_chars = self._positive_int_from_setting(
                self.setting_max_total_context_chars_var, "Total task context chars"
            )
            max_context_files = self._positive_int_from_setting(self.setting_max_context_files_var, "Folder file limit")
            timeout_seconds = self._positive_int_from_setting(self.setting_timeout_seconds_var, "Timeout seconds")
            max_workers = self._positive_int_from_setting(self.setting_max_workers_var, "Max workers")
            code_index_max_snippets = self._positive_int_from_setting(
                self.setting_code_index_max_snippets_var, "Code index snippets"
            )
            code_index_context_radius = self._positive_int_from_setting(
                self.setting_code_index_context_radius_var, "Snippet context radius"
            )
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
        settings["code_index_enabled"] = bool(self.setting_code_index_enabled_var.get())
        settings["code_index_max_snippets"] = code_index_max_snippets
        settings["code_index_context_radius"] = code_index_context_radius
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

    def _refresh_tags(self) -> None:
        if not hasattr(self, "model_tags_list"):
            return
        self.model_tags_list.delete(0, tk.END)
        tags = self.config_data.get("tags", {})
        for tag_id in sorted(tags):
            name = tags.get(tag_id, {}).get("name", tag_id)
            self.model_tags_list.insert(tk.END, f"{tag_id} | {name}")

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

    # ------------------------------------------------------------------
    # Shared config helpers
    # ------------------------------------------------------------------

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
            name for name, item in providers.items() if not item.get("local") and str(item.get("api_key") or "").strip()
        ]
        health_failures = [
            str(item.get("provider") or "") for item in getattr(self, "last_health_results", []) if not item.get("ok")
        ]
        live_remote_aliases: list[str] = []
        live_local_aliases: list[str] = []
        if hasattr(self, "chat_models_list") and hasattr(self, "chat_dry_run_var") and not self.chat_dry_run_var.get():
            chat_aliases = self._selected_values(self.chat_models_list)
            live_remote_aliases.extend(self._remote_aliases(chat_aliases))
            live_local_aliases.extend(alias for alias in chat_aliases if alias not in live_remote_aliases)
        if hasattr(self, "task_models_list") and hasattr(self, "task_dry_run_var") and not self.task_dry_run_var.get():
            task_aliases = self._selected_values(self.task_models_list)
            task_remote = self._remote_aliases(task_aliases)
            live_remote_aliases.extend(task_remote)
            live_local_aliases.extend(alias for alias in task_aliases if alias not in task_remote)

        status_reasons: list[str] = []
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
        self.provider_health_detail_var.set(
            "URLs ready" if not missing_provider_urls else f"Missing URL: {', '.join(missing_provider_urls)}"
        )
        self.model_health_value_var.set(f"{len(models)} model(s)")
        self.model_health_detail_var.set(
            "All models wired" if not broken_models else f"Broken: {', '.join(broken_models)}"
        )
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
