"""Dispatch-time policy for remote DeepSeek Pro, without reading credentials."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

DEEPSEEK_FLASH_MODEL_ID = "deepseek-flash"
DEEPSEEK_FLASH_MODEL_LABEL = "DeepSeek V4.1 Flash1017"
DEEPSEEK_MODEL_POLICY_VERSION = "remote_deepseek_no_pro_v1"

_BLOCK_REASON = (
    "当前模型策略禁止远程 DeepSeek Pro（含旧 Pro 别名）；"
    "请选择 deepseek-flash（V4.1 Flash1017）并新建会话，旧会话不会自动换模型。"
)


def _hostname(base_url: str) -> str:
    if not isinstance(base_url, str):
        return ""
    try:
        return (urlsplit(base_url).hostname or "").casefold().rstrip(".")
    except (TypeError, ValueError, UnicodeError):
        return ""


def _loopback(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _bailian_token_plan(host: str) -> bool:
    """Official Alibaba Cloud Bailian / ModelStudio Token Plan endpoints."""
    return (
        host.endswith(".maas.aliyuncs.com")
        or host == "dashscope.aliyuncs.com"
        or host.endswith(".dashscope.aliyuncs.com")
    )


def deepseek_model_block_reason(model, *, provider_name="", base_url="") -> str | None:
    """Return a generic diagnostic only for remote DeepSeek Pro requests.

    Call this on the final outgoing model, after aliases and extra_body have
    been resolved. It never rewrites a model, inspects auth, or supplies a
    fallback. Only an explicitly local Ollama provider with a loopback endpoint
    (or its default endpoint), or Alibaba Cloud Bailian / ModelStudio Token Plan
    unified API endpoints, are exempt. A generic local compatible proxy can
    forward to a remote provider and is therefore still subject to this rule.
    """
    if not isinstance(model, str):
        return None
    name = model.strip().casefold()
    provider = provider_name.casefold() if isinstance(provider_name, str) else ""
    host = _hostname(base_url)
    deepseek_endpoint = host == "deepseek.com" or host.endswith(".deepseek.com")
    deepseek_provider = provider.startswith("deepseek") or bool(
        re.search(r"(?:^|[^a-z0-9])deepseek(?:$|[^a-z0-9])", provider)
    )
    deepseek_context = deepseek_endpoint or deepseek_provider
    tokens = re.findall(r"[a-z0-9]+", name)
    names_deepseek = "deepseek" in tokens or name.startswith("deepseek")
    compact = "".join(tokens)
    compact_pro = bool(re.fullmatch(r"deepseek(?:v?\d+)*pro(?:remote|api|latest)?", compact))
    explicit_pro = names_deepseek and ("pro" in tokens or compact_pro)
    bare_alias = deepseek_context and (name == "pro" or bool(re.fullmatch(r"v?4(?:[._-]1)?[._-]pro", name)))
    if not (explicit_pro or bare_alias):
        return None
    # A provider label cannot exempt an actual remote DeepSeek endpoint. Only
    # genuinely local endpoints, an endpoint-free Ollama local declaration, or
    # official Alibaba Cloud Bailian Token Plan endpoints are outside this rule.
    if deepseek_endpoint:
        return _BLOCK_REASON
    if _bailian_token_plan(host):
        return None
    local_ollama = provider in {"ollama", "ollama_local", "local_ollama"}
    if local_ollama and (_loopback(host) or not host):
        return None
    return _BLOCK_REASON


def assert_deepseek_model_allowed(model, *, provider_name="", base_url="") -> None:
    reason = deepseek_model_block_reason(model, provider_name=provider_name, base_url=base_url)
    if reason:
        raise ValueError(reason)
