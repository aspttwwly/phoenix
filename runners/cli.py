"""Pinned, noninteractive Codex and Qwen discussion adapters."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from deepseek_model_policy import assert_deepseek_model_allowed

from .base import (
    DISCUSSION_INSTRUCTION,
    NATIVE_ID_PATTERN,
    RunnerRequest,
    RunnerResult,
    clean_text,
    observed_model,
    usage_values,
    validate_request,
)
from .process import run_process
from .profiles import CODEX_CONFIG, DSH_DISABLED_PLUGINS, QWEN_EXCLUDED_TOOLS, resolve_credential, safe_endpoint

ENVIRONMENT_NAMES = {
    "PATH",
    "SystemRoot",
    "SYSTEMROOT",
    "WINDIR",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "PATHEXT",
    "COMSPEC",
    "LANG",
    "LC_ALL",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "CODEX_HOME",
    "QWEN_HOME",
    "DSH_HOME",
}


_REASONING_OPTION_META: dict[str, dict[str, Any]] = {
    "off": {"value": "off", "label": "标准直出", "zh": "关闭思考", "timeout_seconds": 120},
    "on": {"value": "on", "label": "深度思考", "zh": "开启思考", "timeout_seconds": 240},
    "low": {"value": "low", "label": "Low", "zh": "低", "timeout_seconds": 120},
    "medium": {"value": "medium", "label": "Med", "zh": "中", "timeout_seconds": 180},
    "high": {"value": "high", "label": "High", "zh": "高", "timeout_seconds": 240},
    "xhigh": {"value": "xhigh", "label": "Extra High", "zh": "极高", "timeout_seconds": 300},
    "max": {"value": "max", "label": "Max", "zh": "最高", "timeout_seconds": 300},
    "ultra": {"value": "ultra", "label": "Ultra", "zh": "超强", "timeout_seconds": 420},
    "persistent": {"value": "persistent", "label": "Persistent", "zh": "持续深思", "timeout_seconds": 600},
}

_CODEX_MODELS_CACHE: tuple[float, dict[str, list[str]]] = (0.0, {})


def _load_codex_cached_efforts() -> dict[str, list[str]]:
    """Read non-secret supported_reasoning_levels from ~/.codex/models_cache.json if present."""
    global _CODEX_MODELS_CACHE
    cache_path = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) / "models_cache.json"
    try:
        if not cache_path.is_file():
            return {}
        mtime = cache_path.stat().st_mtime
        if _CODEX_MODELS_CACHE[0] == mtime and _CODEX_MODELS_CACHE[1]:
            return _CODEX_MODELS_CACHE[1]
        data = json.loads(cache_path.read_text(encoding="utf-8", errors="ignore"))
        out: dict[str, list[str]] = {}
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or "").strip().lower()
            raw_lvls = item.get("supported_reasoning_levels") or []
            lvls = [
                str(x.get("effort") if isinstance(x, dict) else x).strip().lower()
                for x in raw_lvls
            ]
            clean = [v for v in lvls if v in _REASONING_OPTION_META]
            if slug and clean:
                out[slug] = clean
        _CODEX_MODELS_CACHE = (mtime, out)
        return out
    except (OSError, ValueError, TypeError):
        return {}


def _codex_efforts_for_model(model_id: str) -> list[str]:
    low = str(model_id or "").strip().lower()
    cached = _load_codex_cached_efforts()
    raw: list[str] | None = None
    if low in cached:
        raw = cached[low]
    else:
        # Match family slug (e.g. gpt-6.2-astra -> gpt-6-astra, gpt-6.1-sol -> gpt-6-sol)
        for token in ("astra", "sol", "terra", "luna"):
            if token in low:
                fam = next((v for k, v in cached.items() if token in k and "gpt-6" in k), None)
                if fam is None:
                    fam = next((v for k, v in cached.items() if token in k), None)
                if fam:
                    raw = fam
                    break
    if not raw:
        raw = ["low", "medium", "high", "xhigh", "ultra"] if ("astra" in low or "sol" in low) else ["low", "medium", "high", "xhigh"]
    # Present the crisp 5-step ladder (Low | Med | High | Extra High | Ultra) without redundant max when both xhigh & ultra exist
    if "xhigh" in raw and "ultra" in raw and "max" in raw:
        raw = [v for v in raw if v != "max"]
    return list(dict.fromkeys(v for v in raw if v in _REASONING_OPTION_META))


def reasoning_capabilities_for_profile(profile: dict | None, *, route: dict | None = None) -> dict[str, Any]:
    """Return dynamic per-model reasoning effort capabilities (Plan A: only show truly supported levels)."""
    rt = route or {}
    prof = profile or {}
    if rt.get("dispatch_mode") == "manual_handoff":
        levels = ["low", "medium", "high", "xhigh"]
        return {
            "supported": True,
            "mode": "prompt_guidance",
            "default_effort": "xhigh",
            "options": [dict(_REASONING_OPTION_META[k], native=k) for k in levels],
        }

    runner = str(prof.get("runner") or "").strip().lower()
    model_id = str(prof.get("model") or rt.get("requested_model") or "").strip()
    model_low = model_id.lower()
    provider_low = str(prof.get("provider") or "").lower()
    reasoning_mode = str(prof.get("reasoning_mode") or "").strip().lower()
    is_deepseek = "deepseek" in model_low or "deepseek" in provider_low

    if reasoning_mode in {"toggle", "toggle_locked"}:
        if reasoning_mode == "toggle_locked" or prof.get("can_disable_thinking") is False:
            levels = ["on"]
            return {
                "supported": True,
                "mode": "toggle_locked",
                "default_effort": "on",
                "options": [dict(_REASONING_OPTION_META["on"], native="on")],
            }
        levels = ["off", "on"]
        return {
            "supported": True,
            "mode": "toggle",
            "default_effort": "on",
            "options": [dict(_REASONING_OPTION_META[k], native=k) for k in levels],
        }

    if reasoning_mode == "none":
        return {"supported": False, "mode": "none", "default_effort": None, "options": []}

    explicit_efforts = prof.get("reasoning_efforts")
    if isinstance(explicit_efforts, list) and explicit_efforts:
        levels = [str(v).strip().lower() for v in explicit_efforts if str(v).strip().lower() in _REASONING_OPTION_META]
        if "xhigh" in levels and "ultra" in levels and "max" in levels:
            levels = [v for v in levels if v != "max"]
        levels = list(dict.fromkeys(levels))
        if levels:
            pref = str(prof.get("default_reasoning_effort") or "").strip().lower()
            if pref in levels:
                default_eff = pref
            elif "xhigh" in levels:
                default_eff = "xhigh"
            elif "max" in levels:
                default_eff = "max"
            else:
                default_eff = levels[-1]
            return {
                "supported": True,
                "mode": "native",
                "default_effort": default_eff,
                "options": [dict(_REASONING_OPTION_META[k], native=k) for k in levels],
            }

    if runner == "codex_exec" or "gpt-6" in model_low or "astra" in model_low or "sol" in model_low:
        levels = _codex_efforts_for_model(model_id)
        default_eff = "xhigh" if "xhigh" in levels else levels[-1]
    elif runner == "dsh_headless" or is_deepseek:
        req_opts = prof.get("request_options") if isinstance(prof.get("request_options"), dict) else {}
        if isinstance(req_opts.get("thinking"), dict) and req_opts["thinking"].get("type") == "disabled":
            return {"supported": False, "mode": "disabled", "default_effort": None, "options": []}
        levels = ["low", "high", "max"]
        default_eff = "max"
    elif runner == "qwen_headless" or "qwen" in model_low:
        levels = ["low", "high", "xhigh"]
        default_eff = "xhigh"
    else:
        levels = ["low", "medium", "high", "xhigh"]
        default_eff = "xhigh"

    return {
        "supported": bool(levels),
        "mode": "native",
        "default_effort": default_eff,
        "options": [dict(_REASONING_OPTION_META[k], native=k) for k in levels],
    }


def normalize_reasoning_effort(
    value: str | None,
    *,
    allowed: tuple[str, ...] | list[str] | None = None,
    default: str = "xhigh",
) -> str:
    """Normalize reasoning effort while preserving 'xhigh' as the default deep R&D level."""
    if value is None or not str(value).strip():
        effort = default
    else:
        raw = str(value).strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "extra_high": "xhigh",
            "extrahigh": "xhigh",
            "med": "medium",
            "thinking_on": "on",
            "thinking_off": "off",
        }
        effort = aliases.get(raw, raw)
    if allowed is not None:
        allowed_set = list(allowed)
        if effort in allowed_set:
            return effort
        # Backward-compatible mapping for DeepSeek routes: xhigh -> max
        if effort == "xhigh" and "max" in allowed_set:
            return "max"
        if effort == "max" and "xhigh" in allowed_set:
            return "xhigh"
        # Toggle-only models map tier requests cleanly to 'on'
        if set(allowed_set) <= {"on", "off"}:
            if effort in {"low", "medium", "high", "xhigh", "max", "ultra", "persistent"} and "on" in allowed_set:
                return "on"
        raise ValueError(f"当前模型不支持推理力度 '{effort}'，可选档位：{', '.join(allowed_set)}。")
    if effort not in _REASONING_OPTION_META:
        return default
    return effort


def resolve_reasoning_effort_for_profile(
    profile: dict | None,
    value: str | None,
    *,
    route: dict | None = None,
) -> tuple[str, dict[str, Any]]:
    """Validate and resolve a requested reasoning effort against the route's real capability manifest."""
    caps = reasoning_capabilities_for_profile(profile, route=route)
    opts = caps.get("options") or []
    allowed = [o["value"] for o in opts]
    default_eff = str(caps.get("default_effort") or (allowed[-1] if allowed else "xhigh"))
    if not allowed:
        return default_eff, {"value": default_eff, "label": default_eff, "timeout_seconds": 180}
    resolved = normalize_reasoning_effort(value, allowed=allowed, default=default_eff)
    meta = next((o for o in opts if o["value"] == resolved), opts[-1])
    return resolved, meta


def qwen_isolated_settings(profile: dict, reasoning_effort: str | None = None) -> dict:
    """Build a zero-secret, tool-free per-session Qwen settings payload honoring reasoningEffort."""
    model_id = str(profile.get("model") or "")
    protocol = str(profile.get("protocol") or "openai")
    is_deepseek = "deepseek" in model_id.lower()
    if is_deepseek:
        efforts = ["low", "high", "max"]
        default_effort = "max"
        disable_field = "enable_thinking"
        selected_effort = normalize_reasoning_effort(reasoning_effort, allowed=efforts, default=default_effort)
    else:
        raw_efforts = profile.get("reasoning_efforts")
        if isinstance(raw_efforts, list) and raw_efforts:
            efforts = [str(v).strip().lower() for v in raw_efforts if str(v).strip().lower() in _REASONING_OPTION_META]
        else:
            efforts = ["low", "high", "xhigh"]
        if not efforts:
            efforts = ["low", "high", "xhigh"]
        default_effort = "xhigh" if "xhigh" in efforts else efforts[-1]
        disable_field = "reasoning_effort"
        selected_effort = normalize_reasoning_effort(reasoning_effort, allowed=efforts, default=default_effort)
    return {
        "model": {"reasoningEffort": selected_effort},
        "tools": {"core": [], "exclude": list(QWEN_EXCLUDED_TOOLS)},
        "mcpServers": {},
        "hooks": {},
        "modelProviders": {
            protocol: [
                {
                    "id": model_id,
                    "name": model_id,
                    "baseUrl": str(profile.get("base_url") or ""),
                    "envKey": "OPENAI_API_KEY",
                    "capabilities": {
                        "reasoning": {
                            "thinking": True,
                            "efforts": efforts,
                            "defaultEffort": default_effort,
                            "disableField": disable_field,
                        }
                    },
                }
            ]
        },
    }


def dsh_patch_yaml(reasoning_effort: str | None = None, *, model: str | None = None) -> str:
    # DeepSeek Harness enum accepts off | low | high | max; map legacy xhigh -> max.
    dsh_effort = normalize_reasoning_effort(reasoning_effort, allowed=("low", "high", "max"), default="max")
    selected_model = str(model or "deepseek-flash")
    lines = [f"- op: patch\n  id: {plugin_id}\n  disabled: true" for plugin_id in DSH_DISABLED_PLUGINS]
    lines.append(
        "- op: patch\n"
        "  id: llm-deepseek\n"
        "  config:\n"
        "    thinking: enabled\n"
        f"    reasoningEffort: {dsh_effort}"
    )
    lines.append(
        "- op: patch\n"
        "  id: agent-default-model\n"
        "  config:\n"
        "    provider: deepseek-official\n"
        f"    model: {selected_model}\n"
        f"    reasoningEffort: {dsh_effort}"
    )
    return "\n".join(lines) + "\n"


def runtime_environment(
    profile: dict,
    source_root: Path,
    *,
    credential: str | None = None,
    work_dir: Path | None = None,
    fixture_url: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key in ENVIRONMENT_NAMES}
    env.update(
        {
            "NO_COLOR": "1",
            "CI": "1",
            "QWEN_CODE_SAFE_MODE": "true",
            "QWEN_CODE_UNATTENDED_RETRY": "0",
            "QWEN_TELEMETRY_ENABLED": "false",
            "QWEN_CODE_DISABLE_AUTO_UPDATE": "1",
            "DSH_TELEMETRY_MODE": "OFF",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    if profile["runner"] == "qwen_headless":
        secret = credential if credential is not None else resolve_credential(profile, source_root)
        if secret:
            env["OPENAI_API_KEY"] = secret
        env["OPENAI_BASE_URL"] = profile["base_url"]
        env["OPENAI_MODEL"] = profile["model"]
        if work_dir is not None:
            qhome = work_dir / ".phoenix_qwen_home"
            qhome.mkdir(parents=True, exist_ok=True)
            settings_path = qhome / "settings.json"
            settings_path.write_text(
                json.dumps(qwen_isolated_settings(profile, reasoning_effort), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            env["QWEN_HOME"] = str(qhome)
            env["QWEN_CODE_SYSTEM_SETTINGS_PATH"] = str(settings_path)
            env["QWEN_CODE_SYSTEM_DEFAULTS_PATH"] = str(settings_path)
    elif profile["runner"] == "dsh_headless":
        env["ELECTRON_RUN_AS_NODE"] = "1"
        secret = credential if credential is not None else resolve_credential(profile, source_root)
        if secret:
            env["DEEPSEEK_API_KEY"] = secret
        if work_dir is not None:
            # Keep DSH_HOME inside the isolated data root with a short path so Windows MAX_PATH is never exceeded.
            base = work_dir.parents[2] if len(work_dir.parents) >= 3 and work_dir.parent.name == "agent_workspaces" else work_dir
            dsh_home = base / ".dsh"
            dsh_home.mkdir(parents=True, exist_ok=True)
            env["DSH_HOME"] = str(dsh_home)
        if fixture_url:
            endpoint = safe_endpoint(fixture_url)
            if not endpoint or not endpoint.startswith("http://127.0.0.1:"):
                raise ValueError("Fixture endpoint must be literal IPv4 loopback.")
            env["DEEPSEEK_BASE_URL"] = endpoint[:-3] if endpoint.endswith("/v1") else endpoint
    elif credential is not None:
        env["PHOENIX_RUNNER_FIXTURE_KEY"] = credential
    elif os.environ.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
    return env


def codex_command(profile: dict, request: RunnerRequest, *, fixture_url: str | None = None) -> list[str]:
    arguments = [
        profile["executable"],
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--strict-config",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--color",
        "never",
    ]
    config = list(CODEX_CONFIG)
    proxy_enabled = profile.get("codex_network_policy", {}).get("respect_system_proxy") is True
    config.append("features.respect_system_proxy=" + ("true" if proxy_enabled else "false"))
    codex_allowed = _codex_efforts_for_model(str(profile.get("model") or ""))
    effort = normalize_reasoning_effort(request.reasoning_effort, allowed=codex_allowed, default="xhigh")
    config.append("model_reasoning_effort=" + json.dumps(effort))
    if fixture_url:
        endpoint = safe_endpoint(fixture_url)
        if not endpoint or not endpoint.startswith("http://127.0.0.1:"):
            raise ValueError("Fixture endpoint must be literal IPv4 loopback.")
        config.extend(
            [
                'model_provider="phoenix_fixture"',
                'model_providers.phoenix_fixture={name="Phoenix fixture",base_url='
                + json.dumps(endpoint)
                + ',env_key="PHOENIX_RUNNER_FIXTURE_KEY",wire_api="responses",requires_openai_auth=false}',
                "model_providers.phoenix_fixture.request_max_retries=0",
                "model_providers.phoenix_fixture.stream_max_retries=0",
            ]
        )
    for item in config:
        arguments.extend(["-c", item])
    if request.native_session_id:
        arguments.extend(
            [
                "resume",
                "--ignore-user-config",
                "--ignore-rules",
                "--json",
                "--model",
                profile["model"],
                request.native_session_id,
                "-",
            ]
        )
    else:
        arguments.extend(["--json", "--model", profile["model"], "-"])
    return arguments


def qwen_command(profile: dict, request: RunnerRequest) -> list[str]:
    assert_deepseek_model_allowed(
        profile.get("model"),
        provider_name=str(profile.get("provider") or ""),
        base_url=str(profile.get("base_url") or ""),
    )
    if profile.get("protocol") not in {"openai", "openai-responses"}:
        raise ValueError("Only explicitly configured OpenAI-compatible Qwen routes are supported.")
    arguments = [
        profile["executable"],
        profile["entry"],
        "--safe-mode",
        "--approval-mode",
        "plan",
        "--auth-type",
        profile["protocol"],
        "--model",
        profile["model"],
        "--output-format",
        "stream-json",
        "--chat-recording",
        "--max-tool-calls",
        "0",
        "--max-session-turns",
        "8",
        "--max-wall-time",
        f"{request.timeout_seconds}s",
    ]
    # In Qwen safe-mode with isolated QWEN_HOME, explicit tool exclusions survive and reasoning_effort is honored.
    for name in QWEN_EXCLUDED_TOOLS:
        arguments.extend(["--exclude-tools", name])
    if request.native_session_id:
        arguments.extend(["--resume", request.native_session_id])
    return arguments


def dsh_command(profile: dict, request: RunnerRequest, *, patch_path: Path) -> list[str]:
    assert_deepseek_model_allowed(
        profile.get("model"),
        provider_name=str(profile.get("provider") or ""),
        base_url=str(profile.get("base_url") or ""),
    )
    if not profile.get("executable") or not profile.get("entry"):
        raise ValueError("DeepSeek Harness runtime paths are unavailable.")
    arguments = [
        profile["executable"],
        "--expose-internals",
        profile["entry"],
        "--profile",
        "headless",
        "--patch",
        str(patch_path),
        "--json",
        "--permission-mode",
        "read-only",
        "--approval-policy",
        "never",
    ]
    if request.native_session_id:
        arguments.extend(["--session-id", request.native_session_id])
    arguments.append("-")
    return arguments


class CliOutput:
    def __init__(
        self,
        kind: str,
        emit,
        *,
        secrets: tuple[str, ...] = (),
        expected_native_id: str | None = None,
        started_at: float | None = None,
    ):
        self.kind, self.emit, self.secrets = kind, emit, secrets
        self.native_session_id = None
        self.actual_model = None
        self.system_fingerprint = None
        self.usage = None
        self.parts = {}
        self.partial = ""
        self.final_text = None
        self.completed = False
        self.accepted = False
        self.failed_event = False
        self.expected_native_id = expected_native_id
        self.started_at = started_at
        self.ttft_ms: int | None = None

    @property
    def text(self):
        value = self.final_text if self.final_text is not None else "\n\n".join(self.parts.values()) or self.partial
        return clean_text(value, self.secrets)

    def _assistant(self, text: str):
        if text:
            if not self.accepted:
                self.accepted = True
                if self.started_at is not None and self.ttft_ms is None:
                    self.ttft_ms = max(0, int(round((time.monotonic() - self.started_at) * 1000)))
                self.emit({"type": "run.started", "reason": "assistant_output_observed"})
            self.emit({"type": "assistant_delta", "text": clean_text(text, self.secrets)})

    def consume(self, line: str) -> bool:
        try:
            event = json.loads(line)
        except ValueError:
            return True  # A warning is not an assistant reply or proof of completion.
        if not isinstance(event, dict):
            return True
        sid = event.get("session_id") or event.get("thread_id") or event.get("sessionId")
        if sid is not None and (not isinstance(sid, str) or not NATIVE_ID_PATTERN.fullmatch(sid)):
            return False
        if isinstance(sid, str) and self.expected_native_id and sid != self.expected_native_id:
            return False
        if isinstance(sid, str) and sid and sid != self.native_session_id:
            self.native_session_id = sid
            self.emit({"type": "native_session", "native_session_id": sid})
        model = observed_model(event.get("model") or event.get("actual_model"))
        if model:
            self.actual_model = model
        fp = event.get("system_fingerprint") or event.get("systemFingerprint")
        if isinstance(fp, str) and fp.strip() and len(fp.strip()) <= 128:
            self.system_fingerprint = fp.strip()
        kind = event.get("type")
        if self.kind == "codex_exec":
            item = event.get("item") or {}
            if not isinstance(item, dict):
                return False
            # Codex emits startup warnings as item.completed/type=error too.
            # Only a failed turn, nonzero exit, or missing final reply is fatal.
            if isinstance(item, dict) and item.get("type") not in {None, "agent_message", "reasoning", "error"}:
                return False
            if kind == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text")
                if isinstance(text, str):
                    self.parts[str(item.get("id") or len(self.parts))] = text
                    self._assistant(text)
            if kind == "turn.completed":
                self.completed = True
                self.usage = usage_values(event.get("usage"))
                if self.usage:
                    self.emit({"type": "usage.updated", "usage": self.usage})
            if kind in {"turn.failed", "error"}:
                self.failed_event = True
        elif self.kind == "dsh_headless":
            if kind in {"tool_call", "tool_use", "tool_result", "tool_start", "tool_end", "permission_request"}:
                return False
            if kind == "text" and isinstance(event.get("text"), str):
                self.partial += event["text"]
                self._assistant(event["text"])
            if kind == "status":
                raw_usage = event.get("usage")
                if isinstance(raw_usage, dict):
                    parsed_usage = usage_values(raw_usage)
                    if parsed_usage:
                        self.usage = parsed_usage
                        self.emit({"type": "usage.updated", "usage": self.usage})
                reason = event.get("reason")
                if event.get("phase") == "turn_end" and isinstance(reason, dict) and reason.get("kind") == "error":
                    self.failed_event = True
            if kind == "final":
                reason = event.get("reason") if isinstance(event.get("reason"), dict) else {}
                self.completed = reason.get("kind") == "completed"
                raw_usage = event.get("usage")
                if isinstance(raw_usage, dict):
                    parsed_usage = usage_values(raw_usage)
                    if parsed_usage:
                        self.usage = parsed_usage
                        self.emit({"type": "usage.updated", "usage": self.usage})
                if isinstance(event.get("text"), str):
                    self.final_text = event["text"]
                    if self.final_text and not self.accepted:
                        self._assistant(self.final_text)
                self.failed_event = not self.completed
        else:
            if kind == "system" and event.get("tools"):
                return False
            nested = event.get("event") or {}
            if kind == "stream_event" and isinstance(nested, dict):
                if (nested.get("content_block") or {}).get("type") == "tool_use":
                    return False
                delta = nested.get("delta") or {}
                if not isinstance(delta, dict):
                    return False
                if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                    self.partial += delta["text"]
                    self._assistant(delta["text"])
            if kind == "assistant":
                message = event.get("message") or {}
                if not isinstance(message, dict):
                    return False
                content = message.get("content") or []
                if not isinstance(content, list):
                    return False
                if any(isinstance(part, dict) and part.get("type") == "tool_use" for part in content):
                    return False
                text = "".join(
                    part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
                )
                if text:
                    self.parts[str(event.get("uuid") or len(self.parts))] = text
                    if not self.partial:
                        self._assistant(text)
                self.usage = usage_values(message.get("usage")) or self.usage
                self.actual_model = observed_model(message.get("model")) or self.actual_model
            if kind == "result":
                self.completed = event.get("subtype") == "success" and event.get("is_error") is not True
                if isinstance(event.get("result"), str):
                    self.final_text = event["result"]
                    if self.final_text and not self.accepted:
                        self._assistant(self.final_text)
                self.usage = usage_values(event.get("usage")) or self.usage
                if self.usage:
                    self.emit({"type": "usage.updated", "usage": self.usage})
                self.failed_event = not self.completed
        return True


class DiscussionCliRunner:
    kind = ""

    def __init__(self, profile: dict, source_root: str | Path):
        self.profile = dict(profile)
        self.source_root = Path(source_root).resolve()

    def run(self, request: RunnerRequest, emit, cancelled) -> RunnerResult:
        error = validate_request(request, self.source_root, self.profile)
        if error:
            return RunnerResult("failed", error=error, provider=self.profile.get("provider"))
        credential = (
            resolve_credential(self.profile, self.source_root)
            if self.kind in {"qwen_headless", "dsh_headless"}
            else None
        )
        if self.kind in {"qwen_headless", "dsh_headless"} and not credential:
            return RunnerResult(
                "failed", error="此配置的凭据引用当前不可用，未替换其他凭据。", provider=self.profile.get("provider")
            )
        started_at = time.monotonic()
        output = CliOutput(
            self.kind,
            emit,
            secrets=(credential,) if credential else (),
            expected_native_id=request.native_session_id,
            started_at=started_at,
        )
        try:
            if self.kind == "codex_exec":
                command = codex_command(self.profile, request)
            elif self.kind == "dsh_headless":
                request.work_dir.mkdir(parents=True, exist_ok=True)
                patch_path = request.work_dir / ".phoenix_dsh_readonly_patch.yaml"
                patch_path.write_text(
                    dsh_patch_yaml(request.reasoning_effort, model=self.profile.get("model")), encoding="utf-8"
                )
                command = dsh_command(self.profile, request, patch_path=patch_path)
            else:
                command = qwen_command(self.profile, request)
            outcome = run_process(
                command,
                runtime_environment(
                    self.profile,
                    self.source_root,
                    credential=credential,
                    work_dir=request.work_dir,
                    reasoning_effort=request.reasoning_effort,
                ),
                request,
                DISCUSSION_INSTRUCTION + request.prompt,
                output.consume,
                emit,
                cancelled,
            )
        except (ValueError, OSError):
            return RunnerResult(
                "failed", error="讨论程序配置无效，未使用备用模型或其他权限。", provider=self.profile.get("provider")
            )
        elapsed_ms = max(0, int(round((time.monotonic() - started_at) * 1000)))
        status = outcome["status"]
        error = outcome.get("reason", "")
        if status == "exited":
            if outcome["exit_code"] == 0 and output.completed and output.text.strip() and not output.failed_event:
                status = "completed"
            else:
                status = (
                    "failed" if outcome["exit_code"] not in {0, None} or output.failed_event else "dispatch_unknown"
                )
                # Do not persist native stderr: it can echo credential material or URLs.
                error = "原生讨论未返回有效完整回复，请核查鉴权、精确模型与额度；未自动重试。"
        return RunnerResult(
            status,
            text=output.text,
            native_session_id=output.native_session_id or request.native_session_id,
            actual_model=output.actual_model,
            provider=self.profile.get("provider"),
            usage=output.usage,
            error=error,
            exit_code=outcome.get("exit_code"),
            ttft_ms=output.ttft_ms,
            elapsed_ms=elapsed_ms,
            system_fingerprint=output.system_fingerprint,
        )


class CodexExecRunner(DiscussionCliRunner):
    kind = "codex_exec"


class QwenHeadlessRunner(DiscussionCliRunner):
    kind = "qwen_headless"


class DshHeadlessRunner(DiscussionCliRunner):
    kind = "dsh_headless"
