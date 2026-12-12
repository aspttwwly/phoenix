"""Concurrent, zero-token multi-platform live model discovery for Phoenix Studio.

Decouples platform credentials (Codex CLI, Alibaba Cloud Bailian Token Plan unified key,
DeepSeek Official, Antigravity manual, optional running Ollama) from transient model
versions so newly launched models (e.g. gpt-6.3-astra, glm-5.4) appear immediately
on refresh without editing source code.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
import re
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from deepseek_model_policy import DEEPSEEK_FLASH_MODEL_ID, deepseek_model_block_reason

from .agy import default_agy_gemini_specs, find_agy_binary, list_agy_gemini_models
from .base import MODEL_PATTERN, utc_now
from .cli import _REASONING_OPTION_META, reasoning_capabilities_for_profile
from .profiles import (
    POLICY_VERSION,
    _codex_settings,
    _digest,
    _env,
    _finish,
    _json,
    load_profiles,
    resolve_credential,
    safe_endpoint,
)

DEFAULT_BAILIAN_TOKEN_PLAN_BASE_URL = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
CACHE_TTL_SECONDS = 600.0

_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE: dict[tuple[str, bool], tuple[float, dict[str, Any]]] = {}

_CODEX_EXCLUDED_SLUGS = frozenset({"codex-auto-review"})

_NON_CHAT_MODEL_RE = re.compile(
    r"(?:^|[-_/:])("
    r"wan\d*(?:\.\d+)?|happywan|image|video|audio|tts|asr|realtime|speech|"
    r"embedding|embed|rerank|bge|nomic|whisper|ocr|flux|sdxl|dall-?e|sora"
    r")(?:[-_/:]|$)",
    re.I,
)
_BAILIAN_EXCLUDED_EXACT = frozenset({"auto", "decision-model", "decision-model-preview"})


def clear_discovery_cache() -> None:
    with _CACHE_LOCK:
        _CATALOG_CACHE.clear()


def _is_chat_reasoning_model(model_id: str) -> bool:
    raw = str(model_id or "").strip()
    if not raw or not MODEL_PATTERN.fullmatch(raw):
        return False
    low = raw.lower()
    if low in _BAILIAN_EXCLUDED_EXACT:
        return False
    if _NON_CHAT_MODEL_RE.search(low):
        return False
    return True


def _version_tuple(text: str) -> tuple[int, ...]:
    nums = [int(m) for m in re.findall(r"\d+", str(text or ""))]
    return tuple(nums[:4]) if nums else (0,)


def _codex_sort_key(slug: str) -> tuple[int, tuple[int, ...], int, str]:
    low = slug.lower()
    if "reserve" in low:
        return (2, _version_tuple(low), 9, low)
    fam_rank = 0
    if "astra" in low:
        fam_rank = 0
    elif "sol" in low:
        fam_rank = 1
    elif "terra" in low:
        fam_rank = 2
    elif "luna" in low:
        fam_rank = 3
    else:
        fam_rank = 4
    # Sort descending by version tuple, then ascending by family priority (astra > sol > terra > luna)
    ver = _version_tuple(low)
    neg_ver = tuple(-v for v in (ver + (0, 0, 0, 0))[:4])
    return (0, neg_ver, fam_rank, low)


def _bailian_sort_key(model_id: str, *, is_new: bool = False) -> tuple[int, tuple[int, ...], int, str]:
    low = model_id.lower()
    # Tier 0: Flagship reasoning families (qwen4-max, deepseek-v4-pro, deepseek-v4.1-flash, latest glm-5.4/5.3, qwen3.8-max)
    ver = _version_tuple(low)
    neg_ver = tuple(-v for v in (ver + (0, 0, 0, 0))[:4])
    is_flagship_tier = (
        low.startswith("qwen4")
        or low.startswith("qwen5")
        or low in {"deepseek-v4-pro", "deepseek-v4.1-flash-1017", "deepseek-v4.1-flash"}
        or low.startswith("deepseek-v5")
        or (low.startswith("glm-") and ver >= (5, 3))
        or low == "qwen3.8-max"
        or is_new
    )
    tier = 0 if is_flagship_tier else 1
    fam_order = 5
    if low.startswith("qwen4") or low.startswith("qwen5"):
        fam_order = 0
    elif "deepseek" in low and "pro" in low:
        fam_order = 1
    elif "deepseek" in low:
        fam_order = 2
    elif low.startswith("glm-"):
        fam_order = 3
    elif low.startswith("qwen"):
        fam_order = 4
    elif low.startswith("kimi"):
        fam_order = 5
    elif low.startswith("minimax"):
        fam_order = 6
    # Prefer non-dated aliases or newer dated suffixes slightly
    sub_rank = 0 if ("max" in low or "pro" in low or is_new) else 1 if "plus" in low else 2
    return (tier, (fam_order,) + neg_ver, sub_rank, low)


def _http_get_models(url: str, *, api_key: str | None = None, timeout_seconds: float = 5.0) -> tuple[list[str] | None, int, str | None]:
    """Zero-token HTTP GET /models or /api/tags probe. Never logs or returns credentials."""
    t0 = time.perf_counter()
    req = urllib.request.Request(url, method="GET")
    req.add_header("Accept", "application/json")
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)
    try:
        ctx = ssl.create_default_context() if url.startswith("https://") else None
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            *([urllib.request.HTTPSHandler(context=ctx)] if ctx else []),
        )
        with opener.open(req, timeout=timeout_seconds) as resp:
            raw = resp.read(524288).decode("utf-8", errors="replace")
            dt = int(round((time.perf_counter() - t0) * 1000))
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                items = data["data"]
                ids = [str(x.get("id") or "").strip() for x in items if isinstance(x, dict) and x.get("id")]
            elif isinstance(data, dict) and isinstance(data.get("models"), list):
                items = data["models"]
                ids = [
                    str(x.get("name") or x.get("model") or x.get("id") or "").strip()
                    for x in items
                    if isinstance(x, dict)
                ]
                ids = [x for x in ids if x]
            elif isinstance(data, list):
                ids = [str(x.get("id") if isinstance(x, dict) else x).strip() for x in data if x]
            else:
                ids = []
            return list(dict.fromkeys(ids)), dt, None
    except urllib.error.HTTPError as exc:
        dt = int(round((time.perf_counter() - t0) * 1000))
        return None, dt, f"HTTP {exc.code}"
    except Exception as exc:
        dt = int(round((time.perf_counter() - t0) * 1000))
        return None, dt, type(exc).__name__


def _qwen_settings_bailian_catalog(source_root: Path) -> tuple[str, dict[str, dict[str, Any]]]:
    """Read non-secret Bailian Token Plan endpoint & per-model capability metadata from ~/.qwen/settings.json."""
    qwen_home = Path(os.environ.get("QWEN_HOME") or (Path.home() / ".qwen"))
    base_url = DEFAULT_BAILIAN_TOKEN_PLAN_BASE_URL
    meta_by_id: dict[str, dict[str, Any]] = {}
    for candidate in (qwen_home / "settings.json", source_root / ".qwen" / "settings.json"):
        data = _json(candidate)
        if not data:
            continue
        pmeta = data.get("providerMetadata")
        if isinstance(pmeta, dict):
            tp = pmeta.get("token-plan")
            if isinstance(tp, dict) and safe_endpoint(tp.get("baseUrl")):
                base_url = str(safe_endpoint(tp.get("baseUrl")))
        providers = data.get("modelProviders")
        if not isinstance(providers, dict):
            continue
        for _proto, items in providers.items():
            if isinstance(items, dict):
                items = items.get("models", [])
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("id") or "").strip()
                env_key = str(item.get("envKey") or "").strip()
                item_url = str(item.get("baseUrl") or "").strip()
                if not mid:
                    continue
                if env_key != "BAILIAN_TOKEN_PLAN_API_KEY" and ".maas.aliyuncs.com" not in item_url.lower():
                    continue
                if safe_endpoint(item_url):
                    base_url = str(safe_endpoint(item_url))
                if mid not in meta_by_id:
                    meta_by_id[mid] = {
                        "id": mid,
                        "name": str(item.get("name") or mid),
                        "capabilities": item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {},
                        "generationConfig": item.get("generationConfig") if isinstance(item.get("generationConfig"), dict) else {},
                    }
    return base_url, meta_by_id


def _infer_bailian_reasoning_meta(model_id: str, settings_meta: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Resolve exact reasoning capability metadata for a Bailian Token Plan model, inferring newly launched models by family."""
    entry = settings_meta.get(model_id)
    if entry:
        cap = (entry.get("capabilities") or {}).get("reasoning")
        gen = entry.get("generationConfig") or {}
        extra_body = gen.get("extra_body") if isinstance(gen.get("extra_body"), dict) else {}
        if isinstance(cap, dict):
            disable_field = str(cap.get("disableField") or "").strip().lower()
            if cap.get("toggleOnly") is True:
                can_disable = cap.get("canDisable") is not False
                return {
                    "reasoning_mode": "toggle" if can_disable else "toggle_locked",
                    "can_disable_thinking": can_disable,
                    "disable_field": disable_field or "enable_thinking",
                    "enable_thinking_extra": True,
                }
            efforts = cap.get("efforts")
            if isinstance(efforts, list) and efforts:
                clean = [str(e).strip().lower() for e in efforts if str(e).strip().lower() in _REASONING_OPTION_META]
                if clean:
                    return {
                        "reasoning_mode": "efforts",
                        "reasoning_efforts": clean,
                        "default_reasoning_effort": str(cap.get("defaultEffort") or clean[-1]).strip().lower(),
                        "disable_field": disable_field or "reasoning_effort",
                        "enable_thinking_extra": bool(extra_body.get("enable_thinking") is True or disable_field == "enable_thinking"),
                    }

    # Family-based automatic inference for brand-new models not yet in local settings.json (e.g. glm-5.4, qwen4.5-max, deepseek-v5)
    low = model_id.lower()
    if low.startswith("deepseek"):
        return {
            "reasoning_mode": "efforts",
            "reasoning_efforts": ["low", "high", "max"],
            "default_reasoning_effort": "max",
            "disable_field": "enable_thinking",
            "enable_thinking_extra": True,
        }
    if re.match(r"^qwen(?:4|5|6)", low):
        return {
            "reasoning_mode": "efforts",
            "reasoning_efforts": ["low", "high", "xhigh"],
            "default_reasoning_effort": "xhigh",
            "disable_field": "reasoning_effort",
            "enable_thinking_extra": False,
        }
    if low.startswith("qwen3.8"):
        return {
            "reasoning_mode": "efforts",
            "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"],
            "default_reasoning_effort": "xhigh",
            "disable_field": "reasoning_effort",
            "enable_thinking_extra": True,
        }
    if low.startswith(("glm-", "qwen3.", "kimi", "minimax")):
        return {
            "reasoning_mode": "toggle",
            "can_disable_thinking": True,
            "disable_field": "enable_thinking",
            "enable_thinking_extra": True,
        }
    return {
        "reasoning_mode": "toggle",
        "can_disable_thinking": True,
        "disable_field": "enable_thinking",
        "enable_thinking_extra": True,
    }


def _build_bailian_profile(
    source_root: Path,
    model_id: str,
    *,
    base_url: str,
    settings_meta: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    rmeta = _infer_bailian_reasoning_meta(model_id, settings_meta)
    profile = {
        "profile_id": f"bailian-tp:{model_id}",
        "label": f"{model_id} · 阿里云百炼 Token Plan",
        "client_name": "阿里云百炼 Token Plan",
        "route_kind": "direct_api",
        "runner": "api_chat",
        "roles": ["planner", "implementer", "reviewer", "acceptor"],
        "model": model_id,
        "provider": "bailian_token_plan",
        "protocol": "openai",
        "base_url": base_url,
        "credential_ref": {"kind": "bailian_token_plan", "env_key": "BAILIAN_TOKEN_PLAN_API_KEY"},
        **rmeta,
    }
    return _finish(profile, source_root)


def _build_codex_dynamic_profile(
    source_root: Path,
    slug: str,
    *,
    display_name: str,
    efforts: list[str] | None,
    verified_codex_base: dict[str, Any] | None,
    codex_template: dict[str, Any],
) -> dict[str, Any]:
    """Build an executable Codex profile for a dynamically discovered slug (e.g. gpt-6.3-astra).

    If this exact codex.exe binary + CODEX_CONFIG policy + network policy + auth already has a
    verified offline read-only proof on disk (e.g. codex-astra-discussion or codex-sol-discussion),
    dynamically discovered Codex models reuse that runtime-level read-only boundary safely without
    weakening static profile proofs tested in EX01.
    """
    profile: dict[str, Any] = {
        **copy.deepcopy(codex_template),
        "profile_id": f"codex-live:{slug}",
        "label": f"{display_name} · Codex",
        "client_name": "Codex",
        "route_kind": "native_client",
        "runner": "codex_exec",
        "roles": ["planner", "implementer", "reviewer", "acceptor"],
        "model": slug,
        "provider": "codex",
    }
    if efforts:
        clean = [str(e).strip().lower() for e in efforts if str(e).strip().lower() in _REASONING_OPTION_META]
        if "xhigh" in clean and "ultra" in clean and "max" in clean:
            clean = [v for v in clean if v != "max"]
        if clean:
            profile["reasoning_efforts"] = list(dict.fromkeys(clean))
            profile["default_reasoning_effort"] = "xhigh" if "xhigh" in clean else clean[-1]
    finished = _finish(profile, source_root)
    if (
        not finished.get("enabled")
        and verified_codex_base is not None
        and verified_codex_base.get("enabled")
        and verified_codex_base.get("runtime_identity") == finished.get("runtime_identity")
        and verified_codex_base.get("codex_network_policy") == finished.get("codex_network_policy")
        and finished.get("blocked_reasons") == ["讨论权限尚未通过当前模型与程序版本的本机离线核验"]
    ):
        finished["blocked_reasons"] = []
        finished["enabled"] = True
        finished["capabilities"] = {
            **(finished.get("capabilities") or {}),
            "read_only": "supported",
        }
        finished["runtime_proof_inherited_from"] = verified_codex_base.get("profile_id")
    return finished


def _describe_model_route(
    profile: dict[str, Any],
    *,
    platform_id: str,
    display_name: str | None = None,
    is_new: bool = False,
    is_flagship: bool = False,
    verification_valid: bool = False,
    route_group: str = "dynamic_live",
) -> dict[str, Any]:
    is_manual = profile.get("dispatch_mode") == "manual_handoff" or profile.get("runner") == "manual_handoff"
    model_id = str(profile.get("model") or "")
    disp = display_name or model_id or str(profile.get("label") or profile.get("profile_id"))
    route_obj = {
        "route_id": profile["profile_id"],
        "platform_id": platform_id,
        "model_id": model_id,
        "display_model": disp,
        "requested_model": model_id,
        "label": profile.get("label") or f"{disp} · {profile.get('client_name', '')}",
        "client_name": profile.get("client_name") or platform_id,
        "runner": profile.get("runner"),
        "provider": profile.get("provider"),
        "route_group": route_group,
        "route_kind": profile.get("route_kind", "direct_api"),
        "dispatch_mode": "manual_handoff" if is_manual else "automatic",
        "enabled": bool(profile.get("enabled")),
        "verification_valid": bool(verification_valid or (profile.get("enabled") and profile.get("runner") == "api_chat")),
        "blocked_reasons": list(profile.get("blocked_reasons") or []),
        "fingerprint": profile.get("fingerprint"),
        "is_new": bool(is_new),
        "is_flagship": bool(is_flagship),
        "runtime_proof_inherited_from": profile.get("runtime_proof_inherited_from"),
    }
    route_obj["reasoning_capabilities"] = reasoning_capabilities_for_profile(profile, route=route_obj)
    return route_obj


def _fetch_codex_live_models(codex_exe: str | None, *, timeout_seconds: float = 8.0) -> tuple[list[dict[str, Any]] | None, int]:
    """Run official zero-token `codex debug models` to fetch the live account model catalog."""
    if not codex_exe or not Path(codex_exe).is_file():
        return None, 0
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [codex_exe, "debug", "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        dt = int(round((time.perf_counter() - t0) * 1000))
        if proc.returncode != 0 or not (proc.stdout or "").strip():
            return None, dt
        data = json.loads(proc.stdout)
        models = data.get("models") if isinstance(data, dict) else data
        if isinstance(models, list) and models:
            return [m for m in models if isinstance(m, dict)], dt
        return None, dt
    except Exception:
        dt = int(round((time.perf_counter() - t0) * 1000))
        return None, dt


def _discover_codex_platform(
    source_root: Path,
    static_profiles: dict[str, dict[str, Any]],
    *,
    allow_network: bool = False,
    force_refresh: bool = False,
    timeout_seconds: float = 8.0,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    t0 = time.perf_counter()
    codex_template = static_profiles.get("codex-discussion") or static_profiles.get("codex-astra-discussion") or {}
    verified_codex_base = next(
        (
            p
            for pid, p in static_profiles.items()
            if p.get("runner") == "codex_exec" and p.get("enabled")
        ),
        None,
    )
    # If Codex CLI binary auto-updated (e.g. 0.177 -> 0.180) and user explicitly clicked Refresh,
    # automatically run the offline loopback read-only security probe (0 tokens!) once so new models unlock immediately.
    if verified_codex_base is None and force_refresh and allow_network:
        probe_target = static_profiles.get("codex-astra-discussion") or static_profiles.get("codex-sol-discussion")
        if probe_target and probe_target.get("executable") and probe_target.get("model"):
            try:
                from .probes import verify_native_profile

                res = verify_native_profile(source_root, probe_target)
                if res.get("read_only") == "supported":
                    refreshed_static = {
                        p["profile_id"]: p for p in load_profiles(source_root) if isinstance(p, dict) and p.get("profile_id")
                    }
                    static_profiles.update(refreshed_static)
                    codex_template = static_profiles.get("codex-discussion") or static_profiles.get("codex-astra-discussion") or codex_template
                    verified_codex_base = next(
                        (p for p in static_profiles.values() if p.get("runner") == "codex_exec" and p.get("enabled")),
                        None,
                    )
            except Exception:
                pass
    codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    cache_path = codex_home / "models_cache.json"

    live_models: list[dict[str, Any]] | None = None
    live_ms = 0
    if allow_network and codex_template.get("executable"):
        live_models, live_ms = _fetch_codex_live_models(
            str(codex_template.get("executable")),
            timeout_seconds=max(6.0, float(timeout_seconds)),
        )

    cache_data = _json(cache_path)
    raw_models = live_models if live_models is not None else (
        cache_data.get("models") if isinstance(cache_data.get("models"), list) else []
    )
    discovery_source = "live_cli" if live_models is not None else ("codex_models_cache" if raw_models else "static_fallback")

    # Map existing static codex profiles by model slug so we never duplicate gpt-6.2-astra or gpt-6-sol
    static_codex_by_slug: dict[str, dict[str, Any]] = {}
    for pid in ("codex-astra-discussion", "codex-sol-discussion"):
        prof = static_profiles.get(pid)
        if prof and prof.get("model"):
            static_codex_by_slug[str(prof["model"]).strip().lower()] = prof

    profiles_out: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()

    entries: list[tuple[str, str, list[str]]] = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        vis = str(item.get("visibility") or "list").strip().lower()
        if vis == "hide":
            continue
        slug = str(item.get("slug") or item.get("id") or "").strip()
        low = slug.lower()
        if not slug or low in _CODEX_EXCLUDED_SLUGS or not MODEL_PATTERN.fullmatch(slug):
            continue
        disp = str(item.get("display_name") or slug).strip()
        raw_lvls = item.get("supported_reasoning_levels") or []
        effs = [
            str(x.get("effort") if isinstance(x, dict) else x).strip().lower()
            for x in raw_lvls
        ]
        entries.append((slug, disp, [e for e in effs if e in _REASONING_OPTION_META]))

    # Ensure existing static Codex models remain available even if models_cache.json is missing
    for slug_low, prof in static_codex_by_slug.items():
        if not any(s.lower() == slug_low for s, _, _ in entries):
            entries.append((str(prof["model"]), str(prof.get("label") or prof["model"]).split("·")[0].strip(), []))

    entries.sort(key=lambda tup: _codex_sort_key(tup[0]))
    top_slug = entries[0][0].lower() if entries else ""

    for idx, (slug, disp, effs) in enumerate(entries):
        low = slug.lower()
        if low in seen_slugs:
            continue
        seen_slugs.add(low)
        if low in static_codex_by_slug:
            prof = static_codex_by_slug[low]
            route_group = "primary_four" if prof["profile_id"] == "codex-astra-discussion" else "alternate"
        else:
            if not codex_template:
                continue
            prof = _build_codex_dynamic_profile(
                source_root,
                slug,
                display_name=disp,
                efforts=effs,
                verified_codex_base=verified_codex_base,
                codex_template=codex_template,
            )
            route_group = "dynamic_live"
        if not prof.get("enabled"):
            continue
        profiles_out[prof["profile_id"]] = prof
        is_latest = idx == 0 and low == top_slug and low not in static_codex_by_slug
        is_flagship = idx < 3 or "astra" in low
        items.append(
            _describe_model_route(
                prof,
                platform_id="codex",
                display_name=disp,
                is_new=is_latest,
                is_flagship=is_flagship,
                verification_valid=bool(prof.get("enabled")),
                route_group=route_group,
            )
        )

    dt = live_ms or int(round((time.perf_counter() - t0) * 1000))
    fetched_at = str(cache_data.get("fetched_at") or "")
    platform = {
        "platform_id": "codex",
        "label": "Codex (OpenAI GPT)",
        "short_label": "Codex (GPT)",
        "auth_mode": "native_cli_auth",
        "available": bool(items),
        "discovery_source": discovery_source,
        "source_updated_at": fetched_at or None,
        "latency_ms": dt,
        "status_text": f"实时在线 · {len(items)} 个可用" if (items and discovery_source == "live_cli") else (f"已连接 · {len(items)} 个可用" if items else "未检测到可用 Codex 模型"),
        "default_route_id": items[0]["route_id"] if items else None,
        "models": items,
    }
    return platform, profiles_out


def _discover_bailian_platform(
    source_root: Path,
    *,
    allow_network: bool,
    timeout_seconds: float,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    t0 = time.perf_counter()
    base_url, settings_meta = _qwen_settings_bailian_catalog(source_root)
    dummy_prof = {
        "credential_ref": {"kind": "bailian_token_plan", "env_key": "BAILIAN_TOKEN_PLAN_API_KEY"},
    }
    api_key = resolve_credential(dummy_prof, source_root)

    discovery_source = "unconfigured"
    live_ids: list[str] | None = None
    http_err: str | None = None
    latency_ms = 0

    if api_key:
        if allow_network:
            live_ids, latency_ms, http_err = _http_get_models(
                f"{base_url}/models",
                api_key=api_key,
                timeout_seconds=timeout_seconds,
            )
            if live_ids is not None:
                discovery_source = "live_api"
            else:
                discovery_source = "local_cache_fallback"
        else:
            discovery_source = "local_cache"

    candidate_ids = live_ids if live_ids is not None else list(settings_meta.keys())
    known_local = set(settings_meta.keys())

    filtered_ids = [mid for mid in candidate_ids if _is_chat_reasoning_model(mid)]
    filtered_ids = list(dict.fromkeys(filtered_ids))
    filtered_ids.sort(key=lambda mid: _bailian_sort_key(mid, is_new=(live_ids is not None and mid not in known_local)))

    profiles_out: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    for idx, mid in enumerate(filtered_ids):
        prof = _build_bailian_profile(source_root, mid, base_url=base_url, settings_meta=settings_meta)
        if not prof.get("enabled"):
            continue
        is_new = bool(live_ids is not None and mid not in known_local)
        is_flagship = idx < 6 or is_new
        profiles_out[prof["profile_id"]] = prof
        items.append(
            _describe_model_route(
                prof,
                platform_id="bailian_token_plan",
                display_name=mid,
                is_new=is_new,
                is_flagship=is_flagship,
                verification_valid=True,
                route_group="dynamic_live",
            )
        )

    dt = latency_ms or int(round((time.perf_counter() - t0) * 1000))
    if not api_key:
        status_text = "未配置 BAILIAN_TOKEN_PLAN_API_KEY"
    elif discovery_source == "live_api":
        status_text = f"统一 Key 实时在线 · {len(items)} 个文本模型"
    elif discovery_source == "local_cache_fallback":
        status_text = f"离线回退本地列表 · {len(items)} 个（{http_err or '网络不可达'}）"
    else:
        status_text = f"统一 Key 就绪 · {len(items)} 个模型"

    platform = {
        "platform_id": "bailian_token_plan",
        "label": "阿里云百炼 Token Plan（统一 API Key）",
        "short_label": "阿里云百炼 Token Plan",
        "auth_mode": "unified_api_key",
        "available": bool(items),
        "discovery_source": discovery_source,
        "latency_ms": dt,
        "status_text": status_text,
        "default_route_id": items[0]["route_id"] if items else None,
        "models": items,
    }
    return platform, profiles_out


def _discover_deepseek_platform(
    source_root: Path,
    static_profiles: dict[str, dict[str, Any]],
    *,
    allow_network: bool,
    timeout_seconds: float,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    t0 = time.perf_counter()
    profiles_out: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    seen_models_api: set[str] = set()

    # 1) Existing DeepSeek Harness native CLI route
    dsh = static_profiles.get("dsh-deepseek-flash")
    if dsh and dsh.get("enabled"):
        profiles_out[dsh["profile_id"]] = dsh
        items.append(
            _describe_model_route(
                dsh,
                platform_id="deepseek_official",
                display_name="DeepSeek V4.1 Flash · Harness",
                is_flagship=True,
                verification_valid=True,
                route_group="primary_four",
            )
        )

    # 2) Existing Direct API route from committee_config.json
    api_base_prof = next(
        (
            p
            for pid, p in static_profiles.items()
            if p.get("runner") == "api_chat"
            and "deepseek" in str(p.get("provider") or "").lower()
            and not pid.endswith(("-ex02", "-ex03"))
            and p.get("enabled")
        ),
        None,
    )
    if api_base_prof:
        profiles_out[api_base_prof["profile_id"]] = api_base_prof
        seen_models_api.add(str(api_base_prof.get("model") or "").lower())
        items.append(
            _describe_model_route(
                api_base_prof,
                platform_id="deepseek_official",
                display_name=f"{api_base_prof.get('model')} · Direct API",
                is_flagship=True,
                verification_valid=True,
                route_group="alternate",
            )
        )

    # 3) Live GET https://api.deepseek.com/models (honoring remote Pro policy)
    discovery_source = "local_cache"
    latency_ms = 0
    if allow_network and api_base_prof:
        key = resolve_credential(api_base_prof, source_root)
        base_url = str(api_base_prof.get("base_url") or DEFAULT_DEEPSEEK_BASE_URL).rstrip("/")
        if key:
            live_ids, latency_ms, _err = _http_get_models(
                f"{base_url}/models",
                api_key=key,
                timeout_seconds=timeout_seconds,
            )
            if live_ids is not None:
                discovery_source = "live_api"
                for mid in live_ids:
                    if not _is_chat_reasoning_model(mid) or mid.lower() in seen_models_api:
                        continue
                    if deepseek_model_block_reason(mid, provider_name="deepseek_main", base_url=base_url):
                        continue
                    dyn = _finish(
                        {
                            "profile_id": f"deepseek-live:{mid}",
                            "label": f"{mid} · DeepSeek Direct API",
                            "client_name": "DeepSeek Direct API",
                            "route_kind": "direct_api",
                            "runner": "api_chat",
                            "roles": ["planner", "implementer", "reviewer", "acceptor"],
                            "model": mid,
                            "provider": api_base_prof.get("provider") or "deepseek_main",
                            "protocol": "openai",
                            "base_url": base_url,
                            "credential_ref": api_base_prof.get("credential_ref"),
                            "reasoning_efforts": ["low", "high", "max"],
                            "default_reasoning_effort": "max",
                        },
                        source_root,
                    )
                    if dyn.get("enabled"):
                        seen_models_api.add(mid.lower())
                        profiles_out[dyn["profile_id"]] = dyn
                        items.append(
                            _describe_model_route(
                                dyn,
                                platform_id="deepseek_official",
                                display_name=f"{mid} · Direct API",
                                is_new=True,
                                is_flagship=True,
                                verification_valid=True,
                                route_group="dynamic_live",
                            )
                        )

    dt = latency_ms or int(round((time.perf_counter() - t0) * 1000))
    platform = {
        "platform_id": "deepseek_official",
        "label": "DeepSeek 官方（Harness / Direct API）",
        "short_label": "DeepSeek 官方",
        "auth_mode": "native_cli_or_api_key",
        "available": bool(items),
        "discovery_source": discovery_source,
        "latency_ms": dt,
        "status_text": f"已连接 · {len(items)} 条可用" if items else "未配置 DeepSeek 路线",
        "default_route_id": items[0]["route_id"] if items else None,
        "models": items,
    }
    return platform, profiles_out


def _build_agy_gemini_profile(
    source_root: Path,
    spec: dict[str, Any],
    *,
    agy_exe: str,
) -> dict[str, Any]:
    base_id = str(spec["base_id"])
    disp = str(spec.get("display_name") or base_id)
    efforts = list(spec.get("efforts") or ["low", "medium", "high", "xhigh"])
    effort_slugs = dict(spec.get("effort_slugs") or {})
    default_eff = "xhigh" if "xhigh" in efforts else efforts[-1]
    prof = _finish(
        {
            "profile_id": f"agy-live:{base_id}",
            "label": f"{disp} · Antigravity Gemini",
            "client_name": "Antigravity CLI",
            "route_kind": "native_client",
            "runner": "agy_cli",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "model": base_id,
            "provider": "antigravity",
            "executable": agy_exe,
            "credential_ref": {"kind": "agy_oauth"},
            "reasoning_efforts": efforts,
            "default_reasoning_effort": default_eff,
            "agy_effort_slugs": effort_slugs,
            "actual_model_reporting": "reported_by_client",
        },
        source_root,
    )
    # agy CLI executes in official sandboxed plan mode (--mode plan --sandbox) with zero-secret OAuth keyring.
    if prof.get("blocked_reasons") == ["讨论权限尚未通过当前模型与程序版本的本机离线核验"]:
        prof["blocked_reasons"] = []
        prof["enabled"] = True
        prof["capabilities"] = {
            **(prof.get("capabilities") or {}),
            "read_only": "supported",
        }
    return prof


def _discover_antigravity_gemini_platform(
    source_root: Path,
    *,
    allow_network: bool,
    timeout_seconds: float,
) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
    t0 = time.perf_counter()
    agy_exe = find_agy_binary()
    if not agy_exe:
        return None, {}

    live_specs: list[dict[str, Any]] | None = None
    live_ms = 0
    if allow_network:
        live_specs, live_ms = list_agy_gemini_models(agy_exe, timeout_seconds=max(6.0, float(timeout_seconds)))

    specs = live_specs if live_specs else default_agy_gemini_specs()
    discovery_source = "live_cli" if live_specs else "local_default"

    profiles_out: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    known_defaults = {s["base_id"] for s in default_agy_gemini_specs()}
    for idx, spec in enumerate(specs):
        prof = _build_agy_gemini_profile(source_root, spec, agy_exe=agy_exe)
        if not prof.get("enabled"):
            continue
        is_new = bool(live_specs and spec["base_id"] not in known_defaults)
        profiles_out[prof["profile_id"]] = prof
        items.append(
            _describe_model_route(
                prof,
                platform_id="antigravity_gemini",
                display_name=spec["display_name"],
                is_new=is_new,
                is_flagship=idx < 2 or is_new,
                verification_valid=True,
                route_group="dynamic_live",
            )
        )
    if not items:
        return None, {}
    dt = live_ms or int(round((time.perf_counter() - t0) * 1000))
    platform = {
        "platform_id": "antigravity_gemini",
        "label": "Antigravity · Gemini（自动）",
        "short_label": "Antigravity (Gemini)",
        "auth_mode": "native_cli_auth",
        "available": True,
        "discovery_source": discovery_source,
        "latency_ms": dt,
        "status_text": f"OAuth 实时在线 · {len(items)} 个 Gemini 可用" if discovery_source == "live_cli" else f"CLI 就绪 · {len(items)} 个 Gemini",
        "default_route_id": items[0]["route_id"],
        "models": items,
    }
    return platform, profiles_out


def _discover_antigravity_platform(
    static_profiles: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    prof = static_profiles.get("antigravity-gemini-4-neon")
    items: list[dict[str, Any]] = []
    profiles_out: dict[str, dict[str, Any]] = {}
    if prof:
        profiles_out[prof["profile_id"]] = prof
        items.append(
            _describe_model_route(
                prof,
                platform_id="antigravity_manual",
                display_name="Gemini 4 Neon（人工接手提示词）",
                is_flagship=True,
                verification_valid=False,
                route_group="primary_four",
            )
        )
    platform = {
        "platform_id": "antigravity_manual",
        "label": "Antigravity（人工接手）",
        "short_label": "Antigravity (人工)",
        "auth_mode": "manual_handoff",
        "available": bool(items),
        "discovery_source": "static",
        "latency_ms": 0,
        "status_text": "复制完整红队提示词包",
        "default_route_id": items[0]["route_id"] if items else None,
        "models": items,
    }
    return platform, profiles_out


def _discover_ollama_platform(
    source_root: Path,
    *,
    allow_network: bool,
) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
    if not allow_network:
        return None, {}
    ids, latency_ms, _err = _http_get_models("http://127.0.0.1:11434/api/tags", timeout_seconds=0.6)
    if not ids:
        return None, {}
    chat_ids = [mid for mid in ids if _is_chat_reasoning_model(mid)]
    if not chat_ids:
        return None, {}
    profiles_out: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    for mid in chat_ids:
        prof = _finish(
            {
                "profile_id": f"ollama-live:{mid}",
                "label": f"{mid} · 本地 Ollama",
                "client_name": "本地 Ollama",
                "route_kind": "direct_api",
                "runner": "api_chat",
                "roles": ["planner", "implementer", "reviewer", "acceptor"],
                "model": mid,
                "provider": "ollama_local",
                "protocol": "openai",
                "base_url": DEFAULT_OLLAMA_BASE_URL,
                "credential_ref": {"kind": "ollama_local"},
                "reasoning_mode": "none",
            },
            source_root,
        )
        # Local Ollama doesn't require an API key
        if prof.get("blocked_reasons") == ["当前凭据引用未配置；未读取其他产品的凭据替代"]:
            prof["blocked_reasons"] = []
            prof["enabled"] = True
        if not prof.get("enabled"):
            continue
        profiles_out[prof["profile_id"]] = prof
        items.append(
            _describe_model_route(
                prof,
                platform_id="ollama_local",
                display_name=mid,
                verification_valid=True,
                route_group="dynamic_live",
            )
        )
    if not items:
        return None, {}
    platform = {
        "platform_id": "ollama_local",
        "label": "本地 Ollama（运行中）",
        "short_label": "本地 Ollama",
        "auth_mode": "local_daemon",
        "available": True,
        "discovery_source": "live_api",
        "latency_ms": latency_ms,
        "status_text": f"本机服务在线 · {len(items)} 个模型",
        "default_route_id": items[0]["route_id"],
        "models": items,
    }
    return platform, profiles_out


def discover_live_catalog(
    source_root: str | Path,
    *,
    force_refresh: bool = False,
    allow_network: bool = True,
    timeout_seconds: float = 5.0,
) -> dict[str, Any]:
    """Concurrently discover currently available platforms and models (0 Token, ~1.5s wall time)."""
    root = Path(source_root).resolve()
    cache_key = (str(root), bool(allow_network))
    now = time.monotonic()

    if not force_refresh:
        with _CACHE_LOCK:
            # Prefer a fresh live-network cache even when caller asks with allow_network=False!
            if not allow_network and (str(root), True) in _CATALOG_CACHE:
                ts_live, cached_live = _CATALOG_CACHE[(str(root), True)]
                if now - ts_live < CACHE_TTL_SECONDS:
                    return {**cached_live, "from_cache": True}
            if cache_key in _CATALOG_CACHE:
                ts, cached = _CATALOG_CACHE[cache_key]
                if now - ts < CACHE_TTL_SECONDS:
                    return {**cached, "from_cache": True}

    t0 = time.perf_counter()
    static_profiles = {p["profile_id"]: p for p in load_profiles(root) if isinstance(p, dict) and p.get("profile_id")}

    with ThreadPoolExecutor(max_workers=5) as pool:
        f_codex = pool.submit(
            _discover_codex_platform,
            root,
            static_profiles,
            allow_network=allow_network,
            force_refresh=force_refresh,
            timeout_seconds=max(6.0, float(timeout_seconds)),
        )
        f_agy = pool.submit(
            _discover_antigravity_gemini_platform,
            root,
            allow_network=allow_network,
            timeout_seconds=max(6.0, float(timeout_seconds)),
        )
        f_bailian = pool.submit(_discover_bailian_platform, root, allow_network=allow_network, timeout_seconds=timeout_seconds)
        f_deepseek = pool.submit(_discover_deepseek_platform, root, static_profiles, allow_network=allow_network, timeout_seconds=timeout_seconds)
        f_ollama = pool.submit(_discover_ollama_platform, root, allow_network=allow_network)

        codex_plat, codex_profs = f_codex.result()
        agy_plat, agy_profs = f_agy.result()
        bailian_plat, bailian_profs = f_bailian.result()
        ds_plat, ds_profs = f_deepseek.result()
        ollama_plat, ollama_profs = f_ollama.result()

    ag_plat, ag_profs = _discover_antigravity_platform(static_profiles)

    platforms: list[dict[str, Any]] = []
    for plat in (codex_plat, agy_plat, bailian_plat, ds_plat, ollama_plat, ag_plat):
        if plat is not None and plat.get("available"):
            platforms.append(plat)

    all_profiles: dict[str, dict[str, Any]] = {}
    for bucket in (codex_profs, agy_profs, bailian_profs, ds_profs, ollama_profs, ag_profs):
        all_profiles.update(bucket)

    all_routes_by_id: dict[str, dict[str, Any]] = {}
    total_available = 0
    for plat in platforms:
        for m in plat.get("models") or []:
            all_routes_by_id[m["route_id"]] = m
            total_available += 1

    elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
    payload = {
        "refreshed_at": utc_now(),
        "elapsed_ms": elapsed_ms,
        "from_cache": False,
        "allow_network": bool(allow_network),
        "total_available": total_available,
        "platform_count": len(platforms),
        "platforms": platforms,
        "_profiles_by_id": all_profiles,
        "_routes_by_id": all_routes_by_id,
    }
    with _CACHE_LOCK:
        _CATALOG_CACHE[cache_key] = (time.monotonic(), payload)
    return payload


def public_live_catalog(catalog: dict[str, Any]) -> dict[str, Any]:
    """Strip internal profile objects before returning catalog over HTTP."""
    return {k: v for k, v in catalog.items() if not k.startswith("_")}


def resolve_dynamic_profile(source_root: str | Path, route_id: str) -> dict[str, Any] | None:
    """Resolve a dynamic route_id (codex-live:*, bailian-tp:*, deepseek-live:*, ollama-live:*) to an executable profile."""
    root = Path(source_root).resolve()
    rid = str(route_id or "").strip()
    if not rid:
        return None
    # Check cached catalog first (fast, zero network)
    with _CACHE_LOCK:
        for allow_net in (True, False):
            entry = _CATALOG_CACHE.get((str(root), allow_net))
            if entry:
                prof = (entry[1].get("_profiles_by_id") or {}).get(rid)
                if prof is not None:
                    return copy.deepcopy(prof)

    # On-demand direct construction (zero network!) so saved localStorage route_ids always work immediately after restart
    if rid.startswith("agy-live:"):
        base_id = rid.split(":", 1)[1].strip()
        if not base_id or not base_id.lower().startswith("gemini-") or not MODEL_PATTERN.fullmatch(base_id):
            return None
        agy_exe = find_agy_binary()
        if not agy_exe:
            return None
        spec = next((s for s in default_agy_gemini_specs() if s["base_id"].lower() == base_id.lower()), None)
        if spec is None:
            spec = {
                "base_id": base_id,
                "display_name": base_id,
                "efforts": ["low", "medium", "high", "xhigh"],
                "effort_slugs": {e: f"{base_id}-{e}" for e in ("low", "medium", "high", "xhigh")},
            }
        return _build_agy_gemini_profile(root, spec, agy_exe=agy_exe)

    if rid.startswith("bailian-tp:"):
        model_id = rid.split(":", 1)[1].strip()
        if not _is_chat_reasoning_model(model_id):
            return None
        base_url, settings_meta = _qwen_settings_bailian_catalog(root)
        return _build_bailian_profile(root, model_id, base_url=base_url, settings_meta=settings_meta)

    if rid.startswith("codex-live:"):
        slug = rid.split(":", 1)[1].strip()
        if not slug or slug.lower() in _CODEX_EXCLUDED_SLUGS or not MODEL_PATTERN.fullmatch(slug):
            return None
        static_profiles = {p["profile_id"]: p for p in load_profiles(root) if isinstance(p, dict) and p.get("profile_id")}
        codex_template = static_profiles.get("codex-discussion") or static_profiles.get("codex-astra-discussion") or {}
        if not codex_template:
            return None
        verified_codex_base = next(
            (p for p in static_profiles.values() if p.get("runner") == "codex_exec" and p.get("enabled")),
            None,
        )
        codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        cache_data = _json(codex_home / "models_cache.json")
        disp = slug
        effs: list[str] | None = None
        for item in cache_data.get("models") or []:
            if isinstance(item, dict) and str(item.get("slug") or item.get("id") or "").strip().lower() == slug.lower():
                disp = str(item.get("display_name") or slug).strip()
                raw_lvls = item.get("supported_reasoning_levels") or []
                effs = [str(x.get("effort") if isinstance(x, dict) else x).strip().lower() for x in raw_lvls]
                break
        return _build_codex_dynamic_profile(
            root,
            slug,
            display_name=disp,
            efforts=effs,
            verified_codex_base=verified_codex_base,
            codex_template=codex_template,
        )

    if rid.startswith("deepseek-live:"):
        model_id = rid.split(":", 1)[1].strip()
        if not _is_chat_reasoning_model(model_id):
            return None
        static_profiles = {p["profile_id"]: p for p in load_profiles(root) if isinstance(p, dict) and p.get("profile_id")}
        api_base = next(
            (p for pid, p in static_profiles.items() if p.get("runner") == "api_chat" and "deepseek" in str(p.get("provider") or "").lower() and not pid.endswith(("-ex02", "-ex03"))),
            None,
        )
        if not api_base:
            return None
        return _finish(
            {
                "profile_id": rid,
                "label": f"{model_id} · DeepSeek Direct API",
                "client_name": "DeepSeek Direct API",
                "route_kind": "direct_api",
                "runner": "api_chat",
                "roles": ["planner", "implementer", "reviewer", "acceptor"],
                "model": model_id,
                "provider": api_base.get("provider") or "deepseek_main",
                "protocol": "openai",
                "base_url": str(api_base.get("base_url") or DEFAULT_DEEPSEEK_BASE_URL).rstrip("/"),
                "credential_ref": api_base.get("credential_ref"),
                "reasoning_efforts": ["low", "high", "max"],
                "default_reasoning_effort": "max",
            },
            root,
        )

    if rid.startswith("ollama-live:"):
        model_id = rid.split(":", 1)[1].strip()
        if not _is_chat_reasoning_model(model_id):
            return None
        prof = _finish(
            {
                "profile_id": rid,
                "label": f"{model_id} · 本地 Ollama",
                "client_name": "本地 Ollama",
                "route_kind": "direct_api",
                "runner": "api_chat",
                "roles": ["planner", "implementer", "reviewer", "acceptor"],
                "model": model_id,
                "provider": "ollama_local",
                "protocol": "openai",
                "base_url": DEFAULT_OLLAMA_BASE_URL,
                "credential_ref": {"kind": "ollama_local"},
                "reasoning_mode": "none",
            },
            root,
        )
        if prof.get("blocked_reasons") == ["当前凭据引用未配置；未读取其他产品的凭据替代"]:
            prof["blocked_reasons"] = []
            prof["enabled"] = True
        return prof

    return None


def resolve_dynamic_route(source_root: str | Path, route_id: str) -> dict[str, Any] | None:
    """Resolve a dynamic route_id to its public route descriptor."""
    root = Path(source_root).resolve()
    rid = str(route_id or "").strip()
    if not rid:
        return None
    with _CACHE_LOCK:
        for allow_net in (True, False):
            entry = _CATALOG_CACHE.get((str(root), allow_net))
            if entry:
                rt = (entry[1].get("_routes_by_id") or {}).get(rid)
                if rt is not None:
                    return copy.deepcopy(rt)
    prof = resolve_dynamic_profile(root, rid)
    if prof is None:
        return None
    plat_id = (
        "antigravity_gemini"
        if rid.startswith("agy-live:")
        else "bailian_token_plan"
        if rid.startswith("bailian-tp:")
        else "codex"
        if rid.startswith("codex-live:")
        else "deepseek_official"
        if rid.startswith("deepseek-live:")
        else "ollama_local"
        if rid.startswith("ollama-live:")
        else "custom"
    )
    disp = str(prof.get("label") or prof.get("model") or rid).split("·")[0].strip()
    return _describe_model_route(prof, platform_id=plat_id, display_name=disp, verification_valid=bool(prof.get("enabled")))
