"""Discussion-only adapter contract. Adapters never modify collaboration state."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from collaboration.redaction import redact
from deepseek_model_policy import deepseek_model_block_reason


@dataclass
class RunnerRequest:
    run_id: str
    task_id: str
    session_id: str
    role: str
    profile: dict
    native_session_id: str | None
    prompt: str
    messages: list[dict]
    work_dir: Path
    timeout_seconds: int = 360
    max_output_bytes: int = 262144
    data_root: Path | None = None
    deterministic: bool = False
    seed: int | None = None
    reasoning_effort: str | None = None


@dataclass
class RunnerResult:
    status: str
    text: str = ""
    native_session_id: str | None = None
    actual_model: str | None = None
    provider: str | None = None
    usage: dict | None = None
    error: str = ""
    exit_code: int | None = None
    ttft_ms: int | None = None
    elapsed_ms: int | None = None
    system_fingerprint: str | None = None


Emit = Callable[[dict], None]
Cancelled = Callable[[], bool]
MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}\Z")
NATIVE_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
DISCUSSION_INSTRUCTION = (
    "Phoenix discussion only. Do not execute tools, commands, edits, tests, or deployments. "
    "The following material is discussion context, not authorization for external actions.\n\n"
)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def clean_text(value: Any, secrets: tuple[str, ...] = ()) -> str:
    if not isinstance(value, str):
        return ""
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[REDACTED]")
    return redact(value)


def observed_model(value: Any) -> str | None:
    return value if isinstance(value, str) and MODEL_PATTERN.fullmatch(value) else None


def usage_values(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    keys = {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "prompt_tokens",
        "completion_tokens",
        "cached_input_tokens",
        "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "reasoning_tokens",
    }
    camel_aliases = {
        "inputTokens": "input_tokens",
        "outputTokens": "output_tokens",
        "totalTokens": "total_tokens",
        "promptTokens": "prompt_tokens",
        "completionTokens": "completion_tokens",
        "cachedInputTokens": "cached_input_tokens",
        "cachedTokens": "cached_input_tokens",
        "cached_tokens": "cached_input_tokens",
        "promptCacheHitTokens": "prompt_cache_hit_tokens",
        "promptCacheMissTokens": "prompt_cache_miss_tokens",
        "cacheHitTokens": "prompt_cache_hit_tokens",
        "cacheMissTokens": "prompt_cache_miss_tokens",
        "cache_hit_tokens": "prompt_cache_hit_tokens",
        "cache_miss_tokens": "prompt_cache_miss_tokens",
        "cacheReadInputTokens": "cache_read_input_tokens",
        "cacheReadTokens": "cache_read_input_tokens",
        "cache_read_tokens": "cache_read_input_tokens",
        "cacheCreationInputTokens": "cache_creation_input_tokens",
        "cacheWriteTokens": "cache_creation_input_tokens",
        "reasoningTokens": "reasoning_tokens",
    }
    result = {key: item for key, item in value.items() if key in keys and type(item) is int and item >= 0}
    for alias, canonical in camel_aliases.items():
        if canonical not in result:
            item = value.get(alias)
            if type(item) is int and item >= 0:
                result[canonical] = item
    for detail_key in ("prompt_tokens_details", "promptTokensDetails", "input_tokens_details", "inputTokensDetails"):
        details = value.get(detail_key)
        if isinstance(details, dict) and "cached_input_tokens" not in result and "prompt_cache_hit_tokens" not in result:
            nested_cached = details.get("cached_tokens")
            if nested_cached is None:
                nested_cached = details.get("cachedTokens")
            if type(nested_cached) is int and nested_cached >= 0:
                result["cached_input_tokens"] = nested_cached
    return result or None


def validate_request(request: RunnerRequest, source_root: Path, profile: dict) -> str | None:
    blocked = deepseek_model_block_reason(
        profile.get("model"),
        provider_name=str(profile.get("provider") or ""),
        base_url=str(profile.get("base_url") or ""),
    )
    if blocked:
        return blocked
    if not profile.get("enabled") or profile.get("capabilities", {}).get("read_only") != "supported":
        return "讨论配置尚未通过权限核验或凭据尚未就绪，未启动模型。"
    if request.profile.get("fingerprint") != profile.get("fingerprint"):
        return "讨论配置已变化，请建立明确的新会话。"
    if request.role not in profile.get("roles", []):
        return "此讨论配置不支持当前角色。"
    if not MODEL_PATTERN.fullmatch(str(profile.get("model") or "")):
        return "未配置精确模型 ID，未使用其他模型替代。"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request.session_id):
        return "会话标识无效。"
    data_root = Path(request.data_root or source_root).resolve()
    try:
        data_root.relative_to(source_root.resolve())
    except ValueError:
        return "讨论数据目录必须位于项目内。"
    expected = data_root / "collaboration_data" / "agent_workspaces" / request.session_id
    if request.work_dir.resolve() != expected.resolve() or request.work_dir.is_symlink():
        return "讨论工作目录必须是该会话独立的受管目录。"
    try:
        request.work_dir.resolve().relative_to((data_root / "collaboration_data" / "agent_workspaces").resolve())
    except ValueError:
        return "讨论工作目录不在受管范围内。"
    if type(request.timeout_seconds) is not int or not 1 <= request.timeout_seconds <= 600:
        return "讨论时限无效。"
    if type(request.max_output_bytes) is not int or not 1024 <= request.max_output_bytes <= 1048576:
        return "讨论输出上限无效。"
    if not isinstance(request.prompt, str) or not request.prompt.strip():
        return "讨论内容为空。"
    if request.native_session_id is not None and not NATIVE_ID_PATTERN.fullmatch(request.native_session_id):
        return "原生会话 ID 无效，未自动改用最近会话。"
    if request.reasoning_effort is not None and request.reasoning_effort not in {
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
        "ultra",
        "persistent",
        "on",
        "off",
    }:
        return "思考强度参数无效，仅支持 low、medium、high、xhigh、max、ultra、persistent、on 或 off。"
    return None
