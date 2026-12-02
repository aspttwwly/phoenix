from __future__ import annotations

import argparse
import base64
import concurrent.futures
import datetime as _dt
import io
import json
import mimetypes
import re
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from .code_context_index import build_code_context_pack
    from .deepseek_model_policy import assert_deepseek_model_allowed
    from .phoenix_cost import calculate_cost, calculate_usage_cost, format_cost_summary
    from .phoenix_routing import explain_model_selection, format_routing_markdown
    from .providers.registry import create_provider_client
except ImportError:  # pragma: no cover - supports running this file directly.
    from code_context_index import build_code_context_pack
    from deepseek_model_policy import assert_deepseek_model_allowed
    from phoenix_cost import calculate_cost, calculate_usage_cost, format_cost_summary
    from phoenix_routing import explain_model_selection, format_routing_markdown
    from providers.registry import create_provider_client


MODES = ("review", "plan", "debug")
TEXT_CONTEXT_EXTENSIONS = {
    ".bat",
    ".cfg",
    ".conf",
    ".css",
    ".csv",
    ".env",
    ".html",
    ".ini",
    ".ipynb",
    ".js",
    ".json",
    ".jsx",
    ".md",
    ".mjs",
    ".py",
    ".ps1",
    ".sql",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".vue",
    ".yaml",
    ".yml",
}
IMAGE_CONTEXT_EXTENSIONS = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".webp"}
AUDIO_CONTEXT_EXTENSIONS = {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav", ".webm"}
IGNORED_CONTEXT_DIRS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "runs",
    "venv",
}


DEFAULT_CONFIG: dict[str, Any] = {
    "settings": {
        "timeout_seconds": 120,
        "max_workers": 4,
        "max_file_chars": 200000,
        "max_total_context_chars": 300000,
        "max_context_files": 80,
        "max_image_attachments": 4,
        "code_index_enabled": True,
        "code_index_max_snippets": 12,
        "code_index_context_radius": 8,
        "orchestrator_model": "",
        "synthesizer_model": "",
        "language": "Chinese",
    },
    "providers": {
        "ollama_local": {
            "type": "openai_compatible",
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key_env": "",
            "api_key": "",
            "api_key_file": "",
            "local": True,
            "modalities": ["text"],
            "capabilities": ["local"],
            "cost_posture": "local/no direct API cost",
            "reliability": "unmeasured",
            "timeout_seconds": 120,
        },
        "deepseek_main": {
            "type": "openai_compatible",
            "base_url": "https://api.deepseek.com",
            "api_key_env": "DEEPSEEK_API_KEY",
            "api_key": "",
            "api_key_file": "",
            "local": False,
            "modalities": ["text"],
            "capabilities": ["reasoning", "code", "review"],
            "cost_posture": "remote/API cost possible",
            "reliability": "unmeasured",
            "timeout_seconds": 120,
        },
    },
    "roles": {
        "planner": {
            "name": "Planner",
            "prompt": (
                "You break the task into executable steps, identify missing context, "
                "and assign clear responsibilities. Keep the plan practical."
            ),
        },
        "quant_reviewer": {
            "name": "Quant Reviewer",
            "prompt": (
                "You review quantitative trading logic, backtest design, leakage, "
                "overfitting, walk-forward validation, and risk controls."
            ),
        },
        "code_reviewer": {
            "name": "Code Reviewer",
            "prompt": (
                "You review code for bugs, unsafe assumptions, maintainability risks, "
                "and missing tests. Cite exact files or snippets when possible."
            ),
        },
        "debugger": {
            "name": "Debugger",
            "prompt": (
                "You diagnose failures by ranking likely root causes, proposing "
                "verification steps, and suggesting minimal fixes."
            ),
        },
        "synthesizer": {
            "name": "Synthesizer",
            "prompt": (
                "You combine multiple model opinions into one decision-ready report. "
                "Highlight consensus, conflicts, and concrete next actions."
            ),
        },
    },
    "models": {
        "qwen_local": {
            "provider": "ollama_local",
            "model": "qwen3:8b",
            "roles": ["planner", "quant_reviewer"],
            "modalities": ["text"],
            "capabilities": ["planning", "reasoning", "quantitative"],
            "cost_posture": "local/no direct API cost",
            "temperature": 0.2,
            "max_tokens": 2048,
        },
        "deepseek_review": {
            "provider": "deepseek_main",
            "model": "deepseek-flash",
            "roles": ["code_reviewer", "debugger"],
            "modalities": ["text"],
            "capabilities": ["code", "debugging", "review"],
            "cost_posture": "remote/API cost possible",
            "temperature": 0.2,
            "max_tokens": 4096,
        },
    },
}


def default_config_path() -> Path:
    return Path(__file__).resolve().with_name("committee_config.json")


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return json.loads(json.dumps(DEFAULT_CONFIG))
    with path.open("r", encoding="utf-8") as fh:
        config = json.load(fh)
    return merge_defaults(config)


def merge_defaults(config: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {
        "settings": json.loads(json.dumps(DEFAULT_CONFIG["settings"])),
        "providers": {},
        "roles": {},
        "models": {},
    }
    if isinstance(config.get("settings"), dict):
        merged["settings"].update(config["settings"])
    for section in ("providers", "roles", "models"):
        if isinstance(config.get(section), dict):
            merged[section] = json.loads(json.dumps(config[section]))
        else:
            merged[section] = json.loads(json.dumps(DEFAULT_CONFIG[section]))
    for key, value in config.items():
        if key not in merged:
            merged[key] = value
    return merged


def save_config(config: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def collect_context_paths(raw_inputs: Iterable[str], max_files: int = 80) -> tuple[list[str], list[str]]:
    selected: list[str] = []
    notes: list[str] = []
    seen: set[str] = set()

    def add_path(path: Path) -> None:
        try:
            resolved = path.resolve()
        except Exception:
            resolved = path
        key = str(resolved).lower()
        if key in seen:
            return
        seen.add(key)
        selected.append(str(resolved))

    for raw in raw_inputs:
        text = str(raw or "").strip()
        if not text:
            continue
        path = Path(text).expanduser()
        if path.is_file():
            add_path(path)
            continue
        if not path.is_dir():
            notes.append(f"Skipped missing context path: {text}")
            continue

        before = len(selected)
        truncated = False
        for item in sorted(path.rglob("*"), key=lambda value: str(value).lower()):
            if len(selected) >= max_files:
                truncated = True
                break
            if not item.is_file():
                continue
            parts = {part.lower() for part in item.parts}
            if parts & IGNORED_CONTEXT_DIRS:
                continue
            if item.suffix.lower() not in TEXT_CONTEXT_EXTENSIONS:
                continue
            add_path(item)
        added = len(selected) - before
        note = f"Expanded folder {path}: added {added} text/code file(s)."
        if truncated:
            note += f" Stopped at max_context_files={max_files}."
        notes.append(note)
    return selected, notes


def split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return value.strip("._") or "item"


@dataclass
class ContextAttachment:
    path: str
    kind: str
    mime: str = ""
    note: str = ""
    transcript: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind,
            "mime": self.mime,
            "note": self.note,
            "transcript": self.transcript,
        }


@dataclass
class ModelCallResult:
    alias: str
    provider: str
    model: str
    role_id: str
    role_name: str
    prompt: str
    output: str
    ok: bool
    error: str = ""
    elapsed_seconds: float = 0.0
    image_paths: list[str] | None = None
    prompt_tokens: int = 0
    cached_prompt_tokens: int = 0
    cache_hit_rate: float = 0.0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    savings_usd: float = 0.0
    system_fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "provider": self.provider,
            "model": self.model,
            "role_id": self.role_id,
            "role_name": self.role_name,
            "ok": self.ok,
            "error": self.error,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "image_paths": list(self.image_paths or []),
            "prompt": self.prompt,
            "output": self.output,
            "prompt_tokens": self.prompt_tokens,
            "cached_prompt_tokens": self.cached_prompt_tokens,
            "cache_hit_rate": round(self.cache_hit_rate, 4),
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "savings_usd": round(self.savings_usd, 6),
            "system_fingerprint": self.system_fingerprint,
        }


def classify_attachment(path: str) -> ContextAttachment:
    item = Path(path).expanduser()
    suffix = item.suffix.lower()
    mime = mimetypes.guess_type(str(item))[0] or ""
    if suffix in IMAGE_CONTEXT_EXTENSIONS:
        kind = "image"
    elif suffix in AUDIO_CONTEXT_EXTENSIONS:
        kind = "audio"
    else:
        kind = "text"
    try:
        resolved = str(item.resolve())
    except Exception:
        resolved = str(item)
    transcript = _audio_transcript_sidecar(item) if kind == "audio" else ""
    return ContextAttachment(path=resolved, kind=kind, mime=mime, transcript=transcript)


def _audio_transcript_sidecar(path: Path) -> str:
    candidates = [
        path.with_suffix(path.suffix + ".txt"),
        path.with_suffix(path.suffix + ".md"),
        path.with_suffix(".txt"),
        path.with_suffix(".md"),
    ]
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            try:
                return candidate.read_text(encoding="utf-8", errors="replace").strip()
            except Exception:
                return ""
    return ""


def image_data_url(path: str) -> str:
    item = Path(path).expanduser()
    mime = mimetypes.guess_type(str(item))[0] or "image/png"
    data = image_base64(str(item))
    return f"data:{mime};base64,{data}"


def image_base64(path: str) -> str:
    return base64.b64encode(Path(path).expanduser().read_bytes()).decode("ascii")


def image_payload_base64(path: str, max_side: int = 1280, jpeg_quality: int = 90) -> str:
    item = Path(path).expanduser()
    try:
        from PIL import Image
    except Exception:
        return image_base64(str(item))

    try:
        with Image.open(item) as image:
            image.load()
            if max(image.size) > max_side:
                image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            if image.mode in ("RGBA", "LA"):
                background = Image.new("RGB", image.size, "white")
                background.paste(image, mask=image.getchannel("A"))
                image = background
            elif image.mode != "RGB":
                image = image.convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=jpeg_quality, optimize=True)
            return base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception:
        return image_base64(str(item))


def explain_provider_error(error: str) -> str:
    text = str(error or "").strip()
    lower = text.lower()
    if not text:
        return "No error detail was returned by the provider."
    if "http 401" in lower or "authentication" in lower or "invalid api key" in lower:
        return (
            "Authentication failed. Check the API key, key environment variable, account status, and provider endpoint."
        )
    if "http 403" in lower or "permission" in lower or "forbidden" in lower:
        return "Permission denied. The key may not have access to this model or endpoint."
    if "http 404" in lower or "model" in lower and "not found" in lower:
        return "Model or endpoint was not found. Verify the configured model ID and base URL."
    if "http 429" in lower or "rate limit" in lower or "quota" in lower:
        return "Rate limit or quota problem. Reduce concurrency, wait, or check account quota/billing."
    if "http 400" in lower and ("context" in lower or "token" in lower or "too long" in lower):
        return "Request is too large. Reduce attached context or lower the context budget."
    if "http 503" in lower or "service unavailable" in lower:
        return "Service unavailable. For Ollama, the model may be loading, busy, out of memory, or the local service may need a restart."
    if "timed out" in lower or "timeout" in lower:
        return "Request timed out. Increase provider timeout, reduce context size, or use fewer parallel workers."
    if (
        "could not reach" in lower
        or "connection failed" in lower
        or "connection refused" in lower
        or "connectionreset" in lower
        or "winerror 10061" in lower
        or "max retries exceeded" in lower
        or "failed to establish a new connection" in lower
    ):
        return "Connection failed. Check network access, local service status, firewall, and base URL."
    if "no base_url" in lower or "no base url" in lower:
        return "Provider has no base URL. Fill the endpoint before testing models."
    return "Unclassified provider error. Inspect the raw error and provider logs."


# Provider client is now in the providers/ package.
# This import preserves backward compatibility for any code that imports
# ``OpenAICompatibleClient`` from ``model_committee``.
try:
    from .providers.ollama_native import OllamaNativeClient  # noqa: F401
    from .providers.openai_compatible import OpenAICompatibleClient  # noqa: F401
except ImportError:  # pragma: no cover
    from providers.ollama_native import OllamaNativeClient  # noqa: F401
    from providers.openai_compatible import OpenAICompatibleClient  # noqa: F401


class CommitteeRunner:
    def __init__(self, config: dict[str, Any], config_path: Path | None = None) -> None:
        self.config = merge_defaults(config)
        self.config_path = config_path

    @property
    def providers(self) -> dict[str, Any]:
        return self.config.setdefault("providers", {})

    @property
    def models(self) -> dict[str, Any]:
        return self.config.setdefault("models", {})

    @property
    def roles(self) -> dict[str, Any]:
        return self.config.setdefault("roles", {})

    @property
    def settings(self) -> dict[str, Any]:
        return self.config.setdefault("settings", {})

    def client_for_provider(self, provider_name: str) -> Any:
        provider = self.providers.get(provider_name)
        if not provider:
            raise KeyError(f"Unknown provider: {provider_name}")
        return create_provider_client(provider_name, provider)

    def _assert_model_dispatch_policy(self, model_cfg: dict[str, Any], model: str) -> None:
        provider_name = str(model_cfg["provider"])
        endpoint = str(self.providers.get(provider_name, {}).get("base_url") or "")
        assert_deepseek_model_allowed(model, provider_name=provider_name, base_url=endpoint)
        extra = self._model_extra_body(model_cfg)
        if "model" in extra:
            assert_deepseek_model_allowed(extra["model"], provider_name=provider_name, base_url=endpoint)

    def list_provider_models(self, provider_name: str) -> list[str]:
        return self.client_for_provider(provider_name).list_models()

    def list_provider_model_details(self, provider_name: str) -> list[dict[str, Any]]:
        client = self.client_for_provider(provider_name)
        if hasattr(client, "list_model_details"):
            return client.list_model_details()
        if hasattr(client, "list_ollama_model_details"):
            return client.list_ollama_model_details()
        return []

    def test_model(self, alias: str) -> str:
        model_cfg = self._model_config(alias)
        provider_name = model_cfg["provider"]
        self._assert_model_dispatch_policy(model_cfg, model_cfg["model"])
        client = self.client_for_provider(provider_name)
        output, _usage = client.chat(
            model=model_cfg["model"],
            messages=[
                {"role": "system", "content": "You are a short connection test."},
                {"role": "user", "content": "Reply with OK and the model name."},
            ],
            temperature=0,
            max_tokens=512,
            extra_body=self._model_extra_body(model_cfg),
        )
        return output.strip()

    def expected_review_participants(self, model_aliases: Iterable[str] | None = None) -> list[tuple[str, str]]:
        """Describe the configured calls without invoking a provider.

        Acceptance callers use this before a run so a partial response cannot
        silently omit one of a model's configured roles.
        """
        aliases = list(model_aliases or self.models.keys())
        planner_alias = str(self.settings.get("orchestrator_model") or "").strip()
        if planner_alias and planner_alias not in self.models:
            planner_alias = ""
        if not planner_alias:
            planner_alias = next(
                (alias for alias in aliases if "planner" in (self._model_config(alias).get("roles") or [])), ""
            )
        participants = [(planner_alias, "planner")] if planner_alias else []
        reviewers = [
            (alias, str(role))
            for alias in aliases
            for role in (self._model_config(alias).get("roles") or ["general"])
            if role != "planner"
        ]
        participants.extend(reviewers or [(alias, "general") for alias in aliases])
        return participants

    def run(
        self,
        task: str,
        mode: str,
        model_aliases: Iterable[str] | None = None,
        files: Iterable[str] | None = None,
        out_dir: Path | None = None,
        dry_run: bool = False,
        max_workers: int | None = None,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        aliases = list(model_aliases or self.models.keys())
        if not aliases:
            raise ValueError("No models configured or selected.")
        for alias in aliases:
            self._model_config(alias)

        run_id = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        if out_dir is None:
            out_dir = Path.cwd() / "runs" / run_id
        out_dir = Path(out_dir)
        raw_dir = out_dir / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        self._emit_progress(
            progress_callback,
            stage="prepare",
            status="running",
            message="Collecting context and routing models.",
        )

        input_files = list(files or [])
        expanded_files, context_notes = collect_context_paths(
            input_files,
            int(self.settings.get("max_context_files") or 80),
        )
        attachments = [classify_attachment(path) for path in expanded_files]
        text_files = [item.path for item in attachments if item.kind == "text"]
        media_attachments = [item for item in attachments if item.kind != "text"]
        context = self._build_context(text_files, context_notes, media_attachments, query=task)
        routing_explanations = explain_model_selection(self.config, aliases, task, mode, attachments)
        routing_markdown = format_routing_markdown(routing_explanations)
        self._emit_progress(
            progress_callback,
            stage="prepare",
            status="ok",
            message=f"Prepared {len(attachments)} attachment(s).",
        )
        self._emit_progress(
            progress_callback,
            stage="planner",
            status="running",
            message="Running planner stage." if not dry_run else "Generating planner prompt.",
        )
        planner_result = self._run_planner(task, mode, aliases, context, dry_run, media_attachments, routing_markdown)
        self._emit_progress(
            progress_callback,
            stage="planner",
            status="ok" if planner_result else "skipped",
            alias=planner_result.alias if planner_result else "",
            role=planner_result.role_id if planner_result else "",
            message="Planner ready." if planner_result else "No planner role selected.",
        )
        invocations = self._build_invocations(
            task,
            mode,
            aliases,
            context,
            planner_result.output if planner_result else "",
            media_attachments,
            routing_markdown,
        )

        started = time.time()
        results: list[ModelCallResult] = []
        if planner_result:
            results.append(planner_result)
        worker_count = max_workers or int(self.settings.get("max_workers") or 4)
        total_invocations = len(invocations)
        self._emit_progress(
            progress_callback,
            stage="model_calls",
            status="running",
            completed=0,
            total=total_invocations,
            message="Generating dry-run prompts." if dry_run else "Calling committee models.",
        )
        if dry_run:
            for index, item in enumerate(invocations, start=1):
                results.append(item)
                self._emit_progress(
                    progress_callback,
                    stage="model_calls",
                    status="ok",
                    alias=item.alias,
                    role=item.role_id,
                    completed=index,
                    total=total_invocations,
                    message="Prompt generated.",
                )
        elif max(1, worker_count) == 1:
            blocked_providers: dict[str, str] = {}
            for index, item in enumerate(invocations, start=1):
                if item.provider in blocked_providers:
                    item.ok = False
                    item.error = (
                        f"Skipped after previous provider authentication failure: {blocked_providers[item.provider]}"
                    )
                    item.output = ""
                    results.append(item)
                    self._emit_progress(
                        progress_callback,
                        stage="model_calls",
                        status="error",
                        alias=item.alias,
                        role=item.role_id,
                        completed=index,
                        total=total_invocations,
                        message=item.error,
                    )
                    continue
                self._emit_progress(
                    progress_callback,
                    stage="model_calls",
                    status="running",
                    alias=item.alias,
                    role=item.role_id,
                    completed=index - 1,
                    total=total_invocations,
                    message=f"Calling {item.alias} / {item.role_id}.",
                )
                result = self._execute_invocation(item)
                results.append(result)
                self._emit_progress(
                    progress_callback,
                    stage="model_calls",
                    status="ok" if result.ok else "error",
                    alias=result.alias,
                    role=result.role_id,
                    completed=index,
                    total=total_invocations,
                    message=result.error or "Model response received.",
                )
                if self._is_auth_failure(result.error):
                    blocked_providers[result.provider] = result.error
        else:

            def execute_with_progress(item: ModelCallResult) -> ModelCallResult:
                self._emit_progress(
                    progress_callback,
                    stage="model_calls",
                    status="running",
                    alias=item.alias,
                    role=item.role_id,
                    completed=0,
                    total=total_invocations,
                    message=f"Calling {item.alias} / {item.role_id}.",
                )
                return self._execute_invocation(item)

            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, worker_count)) as pool:
                future_map = {pool.submit(execute_with_progress, item): item for item in invocations}
                completed = 0
                for future in concurrent.futures.as_completed(future_map):
                    completed += 1
                    result = future.result()
                    results.append(result)
                    self._emit_progress(
                        progress_callback,
                        stage="model_calls",
                        status="ok" if result.ok else "error",
                        alias=result.alias,
                        role=result.role_id,
                        completed=completed,
                        total=total_invocations,
                        message=result.error or "Model response received.",
                    )

        for result in results:
            filename = f"{safe_name(result.alias)}__{safe_name(result.role_id)}.md"
            (raw_dir / filename).write_text(self._format_raw_result(result), encoding="utf-8")

        self._emit_progress(
            progress_callback,
            stage="report",
            status="running",
            message="Synthesizing report.",
        )
        report = self._synthesize_report(task, mode, context, results, dry_run, media_attachments, routing_markdown)
        report_path = out_dir / "report.md"
        report_path.write_text(report, encoding="utf-8")

        payload = {
            "run_id": run_id,
            "mode": mode,
            "task": task,
            "dry_run": dry_run,
            "config_path": str(self.config_path) if self.config_path else "",
            "out_dir": str(out_dir),
            "elapsed_seconds": round(time.time() - started, 3),
            "models": aliases,
            "input_files": input_files,
            "files": expanded_files,
            "attachments": [item.to_dict() for item in attachments],
            "routing": [item.to_dict() for item in routing_explanations],
            "results": [result.to_dict() for result in results],
            "report_path": str(report_path),
            "cost_summary": format_cost_summary(results),
        }
        (out_dir / "committee.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self._emit_progress(
            progress_callback,
            stage="complete",
            status="ok",
            completed=total_invocations,
            total=total_invocations,
            message="Report ready.",
        )
        return payload

    def _emit_progress(
        self,
        callback: Callable[[dict[str, Any]], None] | None,
        **event: Any,
    ) -> None:
        if callback is None:
            return
        try:
            callback(dict(event))
        except Exception:
            return

    def _model_config(self, alias: str) -> dict[str, Any]:
        model_cfg = self.models.get(alias)
        if not model_cfg:
            raise KeyError(f"Unknown model alias: {alias}")
        if not model_cfg.get("provider"):
            raise ValueError(f"Model {alias} has no provider.")
        if not model_cfg.get("model"):
            raise ValueError(f"Model {alias} has no model name.")
        if model_cfg["provider"] not in self.providers:
            raise KeyError(f"Model {alias} points to unknown provider {model_cfg['provider']}.")
        return model_cfg

    def _role_config(self, role_id: str) -> dict[str, str]:
        role = self.roles.get(role_id) or {}
        return {
            "name": str(role.get("name") or role_id),
            "prompt": str(role.get("prompt") or "Give a careful, practical answer."),
        }

    def _build_context(
        self,
        files: Iterable[str],
        notes: Iterable[str] | None = None,
        media: Iterable[ContextAttachment] | None = None,
        query: str = "",
    ) -> str:
        chunks: list[str] = []
        note_text = "\n".join(str(item) for item in notes or [] if str(item).strip())
        if note_text:
            chunks.append(f"## Context input notes\n{note_text}\n")
        code_index_context = self._build_code_index_context(files, query=query)
        if code_index_context:
            chunks.append(code_index_context + "\n")
        media_items = list(media or [])
        if media_items:
            lines = ["## Media attachments"]
            for item in media_items:
                lines.append(f"- {item.kind}: `{item.path}` ({item.mime or 'unknown mime'})")
                if item.transcript:
                    lines.append(f"  transcript: {item.transcript}")
                elif item.kind == "audio":
                    lines.append("  transcript: not generated yet")
            chunks.append("\n".join(lines) + "\n")
        max_chars = int(self.settings.get("max_file_chars") or 20000)
        max_total_chars = int(self.settings.get("max_total_context_chars") or 0)
        used_chars = 0
        omitted_count = 0
        for raw in files:
            path = Path(raw).expanduser()
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:
                chunks.append(f"## File: {raw}\nCould not read file: {exc}\n")
                continue
            if max_total_chars > 0 and used_chars >= max_total_chars:
                omitted_count += 1
                chunks.append(
                    f"## File: {path}\n[OMITTED: total context budget exhausted at {max_total_chars} characters]\n"
                )
                continue
            file_budget = max_chars
            if max_total_chars > 0:
                file_budget = min(file_budget, max_total_chars - used_chars)
            clipped = text[:file_budget]
            used_chars += len(clipped)
            suffix_parts = []
            if len(text) > max_chars:
                suffix_parts.append(f"[TRUNCATED after per-file limit {max_chars} characters]")
            if max_total_chars > 0 and len(text) > file_budget and used_chars >= max_total_chars:
                suffix_parts.append(f"[TRUNCATED because total context budget reached {max_total_chars} characters]")
            suffix = "" if not suffix_parts else "\n\n" + "\n".join(suffix_parts)
            chunks.append(f"## File: {path}\n```text\n{clipped}{suffix}\n```\n")
        if omitted_count:
            chunks.append(
                f"## Context budget note\nOmitted {omitted_count} file(s) after total context budget was exhausted.\n"
            )
        return "\n".join(chunks).strip()

    def _build_code_index_context(self, files: Iterable[str], query: str = "") -> str:
        if not bool(self.settings.get("code_index_enabled", True)):
            return ""
        file_list = list(files)
        if not file_list:
            return ""
        try:
            pack = build_code_context_pack(
                file_list,
                query=query,
                max_snippets=int(self.settings.get("code_index_max_snippets") or 12),
                context_radius=int(self.settings.get("code_index_context_radius") or 8),
            )
        except Exception as exc:
            return f"## Code Index Context\n\nNotes:\n- Code index failed: {exc}"
        return pack.to_markdown()

    def _run_planner(
        self,
        task: str,
        mode: str,
        aliases: list[str],
        context: str,
        dry_run: bool,
        media: list[ContextAttachment] | None = None,
        routing_context: str = "",
    ) -> ModelCallResult | None:
        planner_alias = str(self.settings.get("orchestrator_model") or "").strip()
        if planner_alias and planner_alias not in self.models:
            planner_alias = ""
        if not planner_alias:
            for alias in aliases:
                roles = self.models[alias].get("roles") or []
                if "planner" in roles:
                    planner_alias = alias
                    break
        if not planner_alias:
            return None
        result = self._make_invocation(
            planner_alias,
            "planner",
            task,
            mode,
            context,
            "",
            self._committee_context(aliases, routing_context),
            media,
        )
        if dry_run:
            return result
        return self._execute_invocation(result)

    def _committee_context(self, aliases: Iterable[str], routing_context: str = "") -> str:
        lines = [
            "The following model aliases and model IDs are from the local committee configuration.",
            "Treat these as configured runtime identifiers, especially for Ollama where tags may not match public product names.",
        ]
        tag_defs = self.config.get("tags", {}) if isinstance(self.config.get("tags"), dict) else {}
        for alias in aliases:
            model_cfg = self._model_config(alias)
            provider_name = str(model_cfg.get("provider") or "")
            provider = self.providers.get(provider_name, {})
            local_label = "local" if provider.get("local") else "remote"
            roles = ", ".join(model_cfg.get("roles") or []) or "none"
            tag_names = [str(tag_defs.get(tag, {}).get("name") or tag) for tag in model_cfg.get("tags", [])]
            tags = ", ".join(tag_names) or "none"
            lines.append(
                f"- {alias}: provider={provider_name} ({local_label}), model_id={model_cfg.get('model')}, roles=[{roles}], tags=[{tags}]"
            )
        if routing_context:
            lines.extend(["", routing_context])
        return "\n".join(lines)

    def _model_guidance(self, alias: str) -> str:
        model_cfg = self._model_config(alias)
        tag_defs = self.config.get("tags", {}) if isinstance(self.config.get("tags"), dict) else {}
        lines: list[str] = []
        instructions = str(model_cfg.get("instructions") or "").strip()
        if instructions:
            lines.extend(["Model-specific human notes:", instructions])
        tag_lines = []
        for tag in model_cfg.get("tags", []):
            tag_cfg = tag_defs.get(tag, {}) if isinstance(tag_defs, dict) else {}
            name = str(tag_cfg.get("name") or tag)
            prompt = str(tag_cfg.get("prompt") or "").strip()
            keywords = ", ".join(str(item) for item in tag_cfg.get("keywords", []) if str(item).strip())
            detail = prompt
            if keywords:
                detail = f"{detail} Keywords: {keywords}." if detail else f"Keywords: {keywords}."
            tag_lines.append(f"- {name}: {detail or tag}")
        if tag_lines:
            lines.append("Active model tag guidance:")
            lines.extend(tag_lines)
        return "\n".join(lines).strip()

    def _model_extra_body(self, model_cfg: dict[str, Any]) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        provider_cfg = self.providers.get(str(model_cfg.get("provider") or ""), {})
        provider_extra = provider_cfg.get("extra_body")
        if isinstance(provider_extra, dict):
            self._merge_extra_body(extra, provider_extra)
        for key in ("thinking", "reasoning_effort", "response_format", "tools", "tool_choice"):
            if key in model_cfg:
                extra[key] = model_cfg[key]
        model_extra = model_cfg.get("extra_body")
        if isinstance(model_extra, dict):
            self._merge_extra_body(extra, model_extra)
        profile = model_cfg.get("resource_profile") if isinstance(model_cfg.get("resource_profile"), dict) else {}
        if bool(model_cfg.get("release_after_call") or profile.get("release_after_call")):
            extra["keep_alive"] = "0s"
        return extra

    @staticmethod
    def _merge_extra_body(target: dict[str, Any], update: dict[str, Any]) -> None:
        for key, value in update.items():
            if key == "options" and isinstance(value, dict) and isinstance(target.get("options"), dict):
                target["options"].update(value)
            elif key == "options" and isinstance(value, dict):
                target["options"] = dict(value)
            else:
                target[key] = value

    def _is_auth_failure(self, error: str) -> bool:
        text = str(error or "").lower()
        return "http 401" in text or "authentication" in text or "invalid api key" in text

    def _model_accepts_images(self, alias: str) -> bool:
        model_cfg = self._model_config(alias)
        tags = {str(item).lower() for item in model_cfg.get("tags", [])}
        model_name = str(model_cfg.get("model") or "").lower()
        return "vision" in tags or "vl" in model_name or "vision" in model_name

    def _provider_uses_ollama_native_images(self, provider_name: str) -> bool:
        provider = self.providers.get(provider_name, {})
        base_url = str(provider.get("base_url") or "").lower()
        return "ollama" in provider_name.lower() or "127.0.0.1:11434" in base_url or "localhost:11434" in base_url

    def _image_paths_for_invocation(self, invocation: ModelCallResult) -> list[str]:
        if not self._model_accepts_images(invocation.alias):
            return []
        image_paths = list(invocation.image_paths or [])
        max_images = int(self.settings.get("max_image_attachments") or 4)
        return image_paths[:max_images]

    def _prompt_with_image_note(self, prompt: str, image_paths: list[str]) -> str:
        if not image_paths:
            return prompt
        return (
            f"{prompt}\n\n"
            "Visual input note: The image attachment(s) are included in this request as actual image pixels. "
            "Analyze the visual content directly. File paths are audit metadata only."
        )

    def _messages_for_invocation(self, invocation: ModelCallResult) -> list[dict[str, Any]]:
        system_message = {
            "role": "system",
            "content": (
                "You are one member of a multi-model committee. "
                "Stay within your assigned role and be explicit about uncertainty."
            ),
        }
        image_paths = self._image_paths_for_invocation(invocation)
        if not image_paths:
            return [system_message, {"role": "user", "content": invocation.prompt}]

        content: list[dict[str, Any]] = [
            {"type": "text", "text": self._prompt_with_image_note(invocation.prompt, image_paths)}
        ]
        for path in image_paths:
            try:
                content.append({"type": "image_url", "image_url": {"url": image_data_url(path)}})
            except Exception as exc:
                content.append({"type": "text", "text": f"[Could not attach image {path}: {exc}]"})
        return [system_message, {"role": "user", "content": content}]

    def _build_invocations(
        self,
        task: str,
        mode: str,
        aliases: list[str],
        context: str,
        planner_note: str,
        media: list[ContextAttachment] | None = None,
        routing_context: str = "",
    ) -> list[ModelCallResult]:
        items: list[ModelCallResult] = []
        committee_context = self._committee_context(aliases, routing_context)
        for alias in aliases:
            model_cfg = self._model_config(alias)
            role_ids = list(model_cfg.get("roles") or ["general"])
            for role_id in role_ids:
                if role_id == "planner":
                    continue
                items.append(
                    self._make_invocation(alias, role_id, task, mode, context, planner_note, committee_context, media)
                )
        if not items:
            for alias in aliases:
                items.append(
                    self._make_invocation(alias, "general", task, mode, context, planner_note, committee_context, media)
                )
        return items

    def _make_invocation(
        self,
        alias: str,
        role_id: str,
        task: str,
        mode: str,
        context: str,
        planner_note: str,
        committee_context: str = "",
        media: list[ContextAttachment] | None = None,
    ) -> ModelCallResult:
        model_cfg = self._model_config(alias)
        role = self._role_config(role_id)
        model_guidance = self._model_guidance(alias)
        prompt = self._build_prompt(
            task,
            mode,
            role_id,
            role["name"],
            role["prompt"],
            context,
            planner_note,
            committee_context,
            model_guidance,
        )
        return ModelCallResult(
            alias=alias,
            provider=str(model_cfg["provider"]),
            model=str(model_cfg["model"]),
            role_id=role_id,
            role_name=role["name"],
            prompt=prompt,
            output="[DRY RUN] Prompt generated but model was not called.",
            ok=True,
            image_paths=[item.path for item in media or [] if item.kind == "image"],
        )

    def _build_prompt(
        self,
        task: str,
        mode: str,
        role_id: str,
        role_name: str,
        role_prompt: str,
        context: str,
        planner_note: str,
        committee_context: str,
        model_guidance: str,
    ) -> str:
        language = self.settings.get("language") or "Chinese"
        mode_guidance = {
            "plan": "Focus on decomposition, sequencing, dependencies, risks, and decision points.",
            "review": "Focus on concrete findings, severity, evidence, and suggested fixes.",
            "debug": "Focus on root-cause hypotheses, verification steps, and minimal changes.",
        }[mode]
        parts = [
            f"Role: {role_name} ({role_id})",
            f"Role instructions: {role_prompt}",
            f"Task mode: {mode}",
            f"Mode guidance: {mode_guidance}",
            f"Preferred response language: {language}",
            "",
            "Original task:",
            task.strip(),
        ]
        if committee_context:
            parts.extend(["", "Committee configuration:", committee_context])
        if model_guidance:
            parts.extend(["", "Current model guidance:", model_guidance])
        if planner_note:
            parts.extend(["", "Planner notes from the first stage:", planner_note.strip()])
        if context:
            parts.extend(["", "Context pack:", context])
        parts.extend(
            [
                "",
                "Return a concise Markdown response with:",
                "- Key judgment",
                "- Evidence or reasoning",
                "- Risks and assumptions",
                "- Concrete next actions",
            ]
        )
        return "\n".join(parts)

    def _execute_invocation(self, invocation: ModelCallResult) -> ModelCallResult:
        model_cfg = self._model_config(invocation.alias)
        started = time.time()
        try:
            self._assert_model_dispatch_policy(model_cfg, invocation.model)
            client = self.client_for_provider(invocation.provider)
            image_paths = self._image_paths_for_invocation(invocation)
            temperature = float(model_cfg.get("temperature", 0.2))
            max_tokens = int(model_cfg.get("max_tokens", 2048))
            extra_body = self._model_extra_body(model_cfg)
            if image_paths and hasattr(client, "chat_with_images"):
                output, usage = client.chat_with_images(
                    model=invocation.model,
                    prompt=self._prompt_with_image_note(invocation.prompt, image_paths),
                    image_paths=image_paths,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body=extra_body,
                )
            else:
                output, usage = client.chat(
                    model=invocation.model,
                    messages=self._messages_for_invocation(invocation),
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body=extra_body,
                )
            invocation.output = output.strip()
            invocation.ok = True
            cost_info = calculate_usage_cost(invocation.model, usage)
            invocation.prompt_tokens = cost_info["prompt_tokens"]
            invocation.cached_prompt_tokens = cost_info["cached_tokens"]
            invocation.cache_hit_rate = cost_info["cache_hit_rate"]
            invocation.completion_tokens = cost_info["completion_tokens"]
            invocation.total_tokens = cost_info["total_tokens"]
            invocation.cost_usd = cost_info["cost_usd"]
            invocation.savings_usd = cost_info["savings_usd"]
            meta = getattr(client, "last_response_meta", None) or {}
            invocation.system_fingerprint = str(meta.get("system_fingerprint") or "")
        except Exception as exc:
            invocation.output = ""
            invocation.ok = False
            invocation.error = str(exc)
        invocation.elapsed_seconds = time.time() - started
        return invocation

    def _synthesize_report(
        self,
        task: str,
        mode: str,
        context: str,
        results: list[ModelCallResult],
        dry_run: bool,
        media: list[ContextAttachment] | None = None,
        routing_context: str = "",
    ) -> str:
        synth_alias = str(self.settings.get("synthesizer_model") or "").strip()
        if synth_alias and synth_alias in self.models and not dry_run:
            prompt = self._build_synth_prompt(task, mode, context, results, media, routing_context)
            invocation = self._make_invocation(synth_alias, "synthesizer", task, mode, context, "")
            invocation.prompt = prompt
            result = self._execute_invocation(invocation)
            if result.ok:
                return f"{routing_context}\n\n{result.output}" if routing_context else result.output
        return self._rule_based_report(task, mode, results, dry_run, media, routing_context)

    def _build_synth_prompt(
        self,
        task: str,
        mode: str,
        context: str,
        results: list[ModelCallResult],
        media: list[ContextAttachment] | None = None,
        routing_context: str = "",
    ) -> str:
        sections = []
        for result in results:
            status = "OK" if result.ok else f"ERROR: {result.error}"
            sections.append(
                f"## {result.alias} / {result.role_name} / {result.model}\n"
                f"Status: {status}\n\n{result.output or '[no output]'}"
            )
        media_block = "\n".join(self._media_report_lines(media))
        return (
            f"Task mode: {mode}\n"
            f"Task: {task}\n\n"
            "You are the final synthesizer. Produce a decision-ready Chinese Markdown report. "
            "Separate consensus from conflicts and list concrete next actions. "
            "If media attachments are present, preserve their paths and summarize any vision/audio observations.\n\n"
            f"Routing decision:\n{routing_context or 'No routing explanation available.'}\n\n"
            f"Media attachments:\n{media_block}\n\n"
            f"{chr(10).join(sections)}"
        )

    def _rule_based_report(
        self,
        task: str,
        mode: str,
        results: list[ModelCallResult],
        dry_run: bool,
        media: list[ContextAttachment] | None = None,
        routing_context: str = "",
    ) -> str:
        ok_count = sum(1 for item in results if item.ok)
        lines = [
            "# Phoenix Committee Report",
            "",
            f"- Mode: `{mode}`",
            f"- Dry run: `{dry_run}`",
            f"- Models/roles completed: `{ok_count}/{len(results)}`",
            "",
            "## Task",
            "",
            task.strip(),
            "",
            "## Media Attachments",
            "",
            *self._media_report_lines(media),
            "",
            "## Routing Decision",
            "",
            routing_context.replace("## Routing Decision\n", "", 1)
            if routing_context
            else "No routing explanation available.",
            "",
            "## Committee Outputs",
            "",
        ]
        for item in results:
            status = "OK" if item.ok else f"ERROR: {item.error}"
            lines.extend(
                [
                    f"### {item.alias} / {item.role_name} / {item.model}",
                    "",
                    f"Status: {status}",
                    "",
                    item.output or "[no output]",
                    "",
                ]
            )
        lines.extend(
            [
                "## Next Step",
                "",
                "If the committee outputs conflict, run a second pass with a synthesizer model or ask the strongest reviewer to critique the full report.",
                "",
            ]
        )
        return "\n".join(lines)

    def _media_report_lines(self, media: Iterable[ContextAttachment] | None) -> list[str]:
        items = list(media or [])
        if not items:
            return ["(none)"]
        lines: list[str] = []
        for item in items:
            lines.append(f"- `{item.kind}` `{item.path}` ({item.mime or 'unknown mime'})")
            if item.transcript:
                lines.append(f"  - transcript: {item.transcript}")
            elif item.kind == "audio":
                lines.append("  - transcript: not generated yet")
        return lines

    def _format_raw_result(self, result: ModelCallResult) -> str:
        status = "OK" if result.ok else f"ERROR: {result.error}"
        return (
            f"# {result.alias} / {result.role_name}\n\n"
            f"- Provider: `{result.provider}`\n"
            f"- Model: `{result.model}`\n"
            f"- Status: {status}\n"
            f"- Elapsed seconds: `{result.elapsed_seconds:.3f}`\n\n"
            f"- Image attachments sent: `{len(result.image_paths or [])}`\n"
            + "".join(f"  - `{path}`\n" for path in (result.image_paths or []))
            + "\n"
            "## Prompt\n\n"
            f"```text\n{result.prompt}\n```\n\n"
            "## Output\n\n"
            f"{result.output or '[no output]'}\n"
        )


def print_config_summary(config: dict[str, Any]) -> None:
    config = merge_defaults(config)
    print("Providers:")
    for name, provider in config.get("providers", {}).items():
        print(f"  - {name}: {provider.get('type')} {provider.get('base_url')}")
    print("\nRoles:")
    for name, role in config.get("roles", {}).items():
        print(f"  - {name}: {role.get('name')}")
    print("\nModels:")
    for name, model in config.get("models", {}).items():
        roles = ", ".join(model.get("roles") or [])
        print(f"  - {name}: {model.get('provider')} / {model.get('model')} [{roles}]")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a local multi-model committee.")
    parser.add_argument("--config", default=str(default_config_path()), help="Path to committee_config.json.")
    parser.add_argument("--init-config", action="store_true", help="Create a starter config file and exit.")
    parser.add_argument("--list", action="store_true", help="List configured providers, roles, and models.")
    parser.add_argument("--test-model", help="Call one configured model with a short connection test.")
    parser.add_argument("--task", help="Task text to run.")
    parser.add_argument("--mode", choices=MODES, default="review", help="Committee mode.")
    parser.add_argument("--models", help="Comma-separated model aliases. Defaults to all configured models.")
    parser.add_argument("--files", nargs="*", default=[], help="Optional context files.")
    parser.add_argument("--out", help="Output directory. Defaults to ./runs/<timestamp>.")
    parser.add_argument("--dry-run", action="store_true", help="Generate prompts and reports without calling models.")
    parser.add_argument("--max-workers", type=int, help="Parallel model calls.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config_path = Path(args.config)

    if args.init_config:
        if config_path.exists():
            print(f"Config already exists: {config_path}")
            return 0
        save_config(DEFAULT_CONFIG, config_path)
        print(f"Created config: {config_path}")
        return 0

    config = load_config(config_path)
    runner = CommitteeRunner(config, config_path)

    if args.list:
        print_config_summary(config)
        return 0

    if args.test_model:
        print(runner.test_model(args.test_model))
        return 0

    if not args.task:
        print("Provide --task, --list, --test-model, or --init-config.", file=sys.stderr)
        return 2

    aliases = split_csv(args.models) if args.models else None
    out_dir = Path(args.out) if args.out else None
    payload = runner.run(
        task=args.task,
        mode=args.mode,
        model_aliases=aliases,
        files=args.files,
        out_dir=out_dir,
        dry_run=args.dry_run,
        max_workers=args.max_workers,
    )
    print(f"Report written to: {payload['report_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
