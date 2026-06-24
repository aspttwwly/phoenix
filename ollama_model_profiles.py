import copy
import re
from collections.abc import Iterable
from typing import Any

ALIAS_OVERRIDES = {
    "gemma4:latest": "gemma4_latest_reviewer",
    "gemma4:12b": "gemma4_12b_reviewer",
    "gemma4:26b": "gemma4_26b_cross_reviewer",
    "gemma4:31b": "gemma4_31b_cross_reviewer",
    "glm-5.1:cloud": "glm51_cloud_general",
    "gpt-oss:20b": "gpt_oss_20b_code_logic",
    "qwen3.5:27b": "qwen35_27b_logic",
    "qwen3.6:latest": "qwen36_local_reasoner",
    "qwen3:30b": "qwen3_30b_reasoner",
    "qwen3-vl:8b": "qwen3_vl_8b_vision",
    "qwen3-vl:30b": "qwen3_vl_30b_vision",
}


def parse_parameter_size(value: Any) -> float:
    text = str(value or "").strip().upper()
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([BM])", text)
    if not match:
        return 0.0
    amount = float(match.group(1))
    return amount if match.group(2) == "B" else amount / 1000.0


def model_name(record: dict[str, Any]) -> str:
    return str(record.get("model") or record.get("name") or record.get("id") or "").strip()


def is_cloud_model(record: dict[str, Any]) -> bool:
    name = model_name(record).lower()
    return bool(record.get("remote_model") or record.get("remote_host") or name.endswith(":cloud"))


def is_vision_model(record: dict[str, Any]) -> bool:
    name = model_name(record).lower()
    capabilities = {str(item).lower() for item in record.get("capabilities") or []}
    family = " ".join(str(item).lower() for item in (record.get("details") or {}).get("families") or [])
    return "vision" in capabilities or "vl" in name or "vision" in name or "vl" in family


def is_explicit_vision_architecture(record: dict[str, Any]) -> bool:
    name = model_name(record).lower()
    family = " ".join(str(item).lower() for item in (record.get("details") or {}).get("families") or [])
    return "vl" in name or "vision" in name or "vl" in family


def is_code_model(record: dict[str, Any]) -> bool:
    name = model_name(record).lower()
    family = str((record.get("details") or {}).get("family") or "").lower()
    return any(marker in name or marker in family for marker in ("gpt-oss", "gptoss", "code", "coder"))


def parameter_size_b(record: dict[str, Any]) -> float:
    details = record.get("details") if isinstance(record.get("details"), dict) else {}
    return parse_parameter_size(details.get("parameter_size"))


def recommend_num_ctx(record: dict[str, Any]) -> int:
    if is_cloud_model(record):
        return 32768
    params = parameter_size_b(record)
    if is_explicit_vision_architecture(record):
        return 8192 if params >= 20 else 12288
    if is_code_model(record) and params <= 22:
        return 24576
    if params and params <= 12:
        return 16384
    if params and params <= 22:
        return 24576
    if params and params <= 32:
        return 12288
    if params:
        return 8192
    return 12288


def recommend_release_after_call(record: dict[str, Any]) -> bool:
    if is_cloud_model(record):
        return False
    params = parameter_size_b(record)
    size_bytes = int(record.get("size") or 0)
    return bool(params >= 20 or size_bytes >= 14_000_000_000)


def recommend_roles_and_tags(record: dict[str, Any]) -> tuple[list[str], list[str], str]:
    name = model_name(record)
    lower = name.lower()
    if is_cloud_model(record):
        return (
            ["model_evaluator"],
            ["communication", "cross_domain", "model_eval"],
            "云端/代理型模型。适合作为外部对照意见；本地显存画像不适用。",
        )
    if is_vision_model(record):
        tags = ["vision", "model_eval"]
        if parameter_size_b(record) >= 20:
            tags.insert(1, "reasoning")
            guidance = "大参数视觉理解模型。适合复杂截图、图文混合理解和多模态推理；纯文本任务可能较慢。"
        else:
            tags.insert(1, "communication")
            guidance = "轻量视觉理解模型。适合截图、界面、图像信息解释；纯文本任务可作为辅助意见。"
        return ["model_evaluator"], tags, guidance
    if is_code_model(record):
        return (
            ["code_reviewer", "debugger"],
            ["code_logic", "debugging", "reasoning"],
            "本地代码逻辑/调试模型。适合找 bug、审查实现风险、提出补丁思路；大上下文任务建议分阶段执行。",
        )
    if "qwen" in lower:
        return (
            ["planner", "architecture_reviewer"],
            ["reasoning", "architecture", "model_eval"],
            "本地推理/架构评审模型。适合拆解问题、识别依赖、给出稳妥推进顺序。",
        )
    if "gemma" in lower:
        return (
            ["model_evaluator"],
            ["communication", "cross_domain", "model_eval"],
            "本地通用评审模型。适合作为第二意见、表达优化和跨领域启发。",
        )
    return (
        ["model_evaluator"],
        ["communication", "model_eval"],
        "本地通用模型。请根据实测效果调整角色、标签和上下文窗口。",
    )


def alias_for_model(record: dict[str, Any]) -> str:
    name = model_name(record)
    if name in ALIAS_OVERRIDES:
        return ALIAS_OVERRIDES[name]
    stem = re.sub(r"[^0-9A-Za-z]+", "_", name).strip("_").lower()
    if is_vision_model(record):
        suffix = "vision"
    elif is_code_model(record):
        suffix = "code_logic"
    elif "qwen" in name.lower():
        suffix = "reasoner"
    elif "gemma" in name.lower():
        suffix = "reviewer"
    else:
        suffix = "local"
    return f"{stem}_{suffix}"


def resource_profile_for_model(record: dict[str, Any]) -> dict[str, Any]:
    details = record.get("details") if isinstance(record.get("details"), dict) else {}
    recommended_num_ctx = recommend_num_ctx(record)
    return {
        "source": "ollama_api_tags",
        "parameter_size_b": parameter_size_b(record),
        "parameter_size": str(details.get("parameter_size") or ""),
        "quantization_level": str(details.get("quantization_level") or ""),
        "context_length": int(details.get("context_length") or 0),
        "model_size_bytes": int(record.get("size") or 0),
        "recommended_num_ctx": recommended_num_ctx,
        "release_after_call": recommend_release_after_call(record),
        "patch_lab_suitable": bool(
            is_code_model(record) and not is_vision_model(record) and not is_cloud_model(record)
        ),
        "cloud_model": is_cloud_model(record),
        "vision_model": is_vision_model(record),
    }


def model_config_for_record(record: dict[str, Any], provider_id: str = "ollama_local") -> dict[str, Any]:
    roles, tags, guidance = recommend_roles_and_tags(record)
    profile = resource_profile_for_model(record)
    config: dict[str, Any] = {
        "provider": provider_id,
        "model": model_name(record),
        "roles": roles,
        "tags": tags,
        "instructions": guidance,
        "temperature": 0.2,
        "max_tokens": 4096,
        "context_limit": profile["context_length"] or None,
        "release_after_call": bool(profile["release_after_call"]),
        "resource_profile": profile,
    }
    if not profile["cloud_model"]:
        config["extra_body"] = {"options": {"num_ctx": int(profile["recommended_num_ctx"])}}
    return {key: value for key, value in config.items() if value is not None}


def apply_ollama_model_profiles(
    config: dict[str, Any],
    records: Iterable[dict[str, Any]],
    provider_id: str = "ollama_local",
) -> tuple[dict[str, Any], dict[str, Any]]:
    record_list = [record for record in records if isinstance(record, dict)]
    updated = copy.deepcopy(config)
    models = updated.setdefault("models", {})
    added: list[str] = []
    updated_aliases: list[str] = []
    by_model_id = {
        str(model.get("model") or ""): alias
        for alias, model in models.items()
        if isinstance(model, dict) and str(model.get("provider") or "") == provider_id
    }
    for record in record_list:
        name = model_name(record)
        if not name:
            continue
        alias = by_model_id.get(name) or _unique_alias(alias_for_model(record), models)
        recommended = model_config_for_record(record, provider_id=provider_id)
        if alias in models and isinstance(models[alias], dict):
            current = dict(models[alias])
            current.setdefault("roles", recommended.get("roles", []))
            current.setdefault("tags", recommended.get("tags", []))
            current.setdefault("instructions", recommended.get("instructions", ""))
            current.setdefault("temperature", recommended.get("temperature", 0.2))
            current.setdefault("max_tokens", recommended.get("max_tokens", 4096))
            current["provider"] = provider_id
            current["model"] = name
            current["context_limit"] = recommended.get("context_limit")
            current["release_after_call"] = recommended.get("release_after_call", False)
            current["resource_profile"] = recommended.get("resource_profile", {})
            if "extra_body" in recommended:
                current_extra = dict(current.get("extra_body") or {})
                current_options = dict(current_extra.get("options") or {})
                current_options["num_ctx"] = recommended["extra_body"]["options"]["num_ctx"]
                current_extra["options"] = current_options
                current["extra_body"] = current_extra
            models[alias] = current
            updated_aliases.append(alias)
        else:
            models[alias] = recommended
            added.append(alias)
            by_model_id[name] = alias
    report = {
        "provider_id": provider_id,
        "added": added,
        "updated": updated_aliases,
        "total_records": len(record_list),
    }
    return updated, report


def format_ollama_profile_report(report: dict[str, Any], config: dict[str, Any]) -> str:
    lines = [
        "# Ollama Model Profiles",
        "",
        f"Provider: {report.get('provider_id')}",
        f"Added: {len(report.get('added') or [])}",
        f"Updated: {len(report.get('updated') or [])}",
        "",
    ]
    aliases = list(report.get("added") or []) + list(report.get("updated") or [])
    for alias in aliases:
        model = (config.get("models") or {}).get(alias, {})
        profile = model.get("resource_profile") if isinstance(model, dict) else {}
        extra = model.get("extra_body") if isinstance(model, dict) else {}
        options = extra.get("options") if isinstance(extra, dict) else {}
        lines.extend(
            [
                f"## {alias}",
                f"- Model: {model.get('model')}",
                f"- Roles: {', '.join(model.get('roles') or []) or 'none'}",
                f"- Tags: {', '.join(model.get('tags') or []) or 'none'}",
                f"- num_ctx: {options.get('num_ctx') or profile.get('recommended_num_ctx') or 'provider default'}",
                f"- release_after_call: {model.get('release_after_call')}",
                f"- patch_lab_suitable: {profile.get('patch_lab_suitable')}",
                f"- parameter_size: {profile.get('parameter_size') or 'unknown'}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()


def _unique_alias(base: str, models: dict[str, Any]) -> str:
    alias = base
    index = 2
    while alias in models:
        alias = f"{base}_{index}"
        index += 1
    return alias
