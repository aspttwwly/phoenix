import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TAG_CAPABILITIES: dict[str, list[str]] = {
    "architecture": ["architecture", "reasoning"],
    "code": ["code"],
    "code_logic": ["code", "debugging", "reasoning"],
    "communication": ["communication"],
    "cross_domain": ["cross_domain", "research"],
    "debugging": ["debugging", "code"],
    "model_eval": ["model_evaluation", "evaluation"],
    "quant": ["quantitative"],
    "reasoning": ["reasoning", "planning"],
    "research": ["research", "evidence"],
    "vision": ["vision"],
}

ROLE_CAPABILITIES: dict[str, list[str]] = {
    "architecture_reviewer": ["architecture", "reasoning"],
    "code_reviewer": ["code", "review"],
    "debugger": ["debugging", "code"],
    "model_evaluator": ["model_evaluation", "evaluation"],
    "planner": ["planning", "reasoning"],
    "quant_reviewer": ["quantitative", "review"],
    "synthesizer": ["synthesis", "communication"],
}

MODE_CAPABILITIES: dict[str, list[str]] = {
    "debug": ["debugging", "code"],
    "plan": ["planning", "reasoning"],
    "review": ["review", "evidence"],
}
IMAGE_SUFFIXES = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".webp"}
AUDIO_SUFFIXES = {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav", ".webm"}


@dataclass(frozen=True)
class ProviderProfile:
    provider_id: str
    local: bool
    base_url: str
    cost_posture: str
    modalities: list[str]
    capabilities: list[str]
    reliability: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "local": self.local,
            "base_url": self.base_url,
            "cost_posture": self.cost_posture,
            "modalities": list(self.modalities),
            "capabilities": list(self.capabilities),
            "reliability": self.reliability,
        }


@dataclass(frozen=True)
class ModelProfile:
    alias: str
    provider_id: str
    model_id: str
    roles: list[str]
    tags: list[str]
    modalities: list[str]
    capabilities: list[str]
    cost_posture: str
    context_limit: int | None
    reliability: str
    instructions: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "roles": list(self.roles),
            "tags": list(self.tags),
            "modalities": list(self.modalities),
            "capabilities": list(self.capabilities),
            "cost_posture": self.cost_posture,
            "context_limit": self.context_limit,
            "reliability": self.reliability,
            "instructions": self.instructions,
        }


@dataclass(frozen=True)
class TaskRequirements:
    mode: str
    required_modalities: list[str]
    desired_capabilities: list[str]
    evidence_types: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "required_modalities": list(self.required_modalities),
            "desired_capabilities": list(self.desired_capabilities),
            "evidence_types": list(self.evidence_types),
        }


@dataclass(frozen=True)
class RouteExplanation:
    alias: str
    provider_id: str
    model_id: str
    score: int
    matched_capabilities: list[str]
    missing_requirements: list[str]
    reasons: list[str]
    warnings: list[str]
    profile: ModelProfile

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "score": self.score,
            "matched_capabilities": list(self.matched_capabilities),
            "missing_requirements": list(self.missing_requirements),
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
            "profile": self.profile.to_dict(),
        }


def build_provider_profile(config: dict[str, Any], provider_id: str) -> ProviderProfile:
    provider = _dict(config.get("providers", {}).get(provider_id, {}))
    local = bool(provider.get("local"))
    capabilities = _ordered_unique(_as_list(provider.get("capabilities")))
    modalities = _ordered_unique(["text", *_as_list(provider.get("modalities"))])
    if not local and "remote" not in capabilities:
        capabilities.append("remote")
    if local and "local" not in capabilities:
        capabilities.append("local")
    cost_posture = str(provider.get("cost_posture") or "").strip()
    if not cost_posture:
        cost_posture = "local/no direct API cost" if local else "remote/API cost possible"
    reliability = str(provider.get("reliability") or "unmeasured").strip() or "unmeasured"
    return ProviderProfile(
        provider_id=provider_id,
        local=local,
        base_url=str(provider.get("base_url") or ""),
        cost_posture=cost_posture,
        modalities=modalities,
        capabilities=capabilities,
        reliability=reliability,
    )


def build_model_profile(config: dict[str, Any], alias: str) -> ModelProfile:
    model = _dict(config.get("models", {}).get(alias, {}))
    provider_id = str(model.get("provider") or "")
    provider = build_provider_profile(config, provider_id)
    model_id = str(model.get("model") or "")
    roles = _ordered_unique(_as_list(model.get("roles")))
    tags = _ordered_unique(_as_list(model.get("tags")))
    capabilities: list[str] = []
    for item in _as_list(model.get("capabilities")):
        capabilities.append(str(item).strip().lower())
    for role in roles:
        capabilities.extend(ROLE_CAPABILITIES.get(role.lower(), []))
    for tag in tags:
        capabilities.extend(TAG_CAPABILITIES.get(tag.lower(), []))
    lower_model = model_id.lower()
    lower_alias = alias.lower()
    if any(marker in lower_model or marker in lower_alias for marker in ("vl", "vision", "image")):
        capabilities.append("vision")
    if any(marker in lower_model or marker in lower_alias for marker in ("code", "coder", "gpt-oss")):
        capabilities.extend(["code", "debugging"])
    if "audio" in lower_model or "audio" in lower_alias:
        capabilities.append("audio")
    capabilities = _ordered_unique(capabilities)

    modalities = _ordered_unique(["text", *_as_list(model.get("modalities")), *_as_list(provider.modalities)])
    if "vision" in capabilities and "image" not in modalities:
        modalities.append("image")
    if "audio" in capabilities and "audio" not in modalities:
        modalities.append("audio")

    context_limit = _first_int(
        model.get("context_limit"),
        model.get("context_window"),
        model.get("max_context_chars"),
        model.get("max_input_chars"),
    )
    cost_posture = str(model.get("cost_posture") or provider.cost_posture).strip()
    reliability = str(model.get("reliability") or provider.reliability or "unmeasured").strip() or "unmeasured"
    return ModelProfile(
        alias=alias,
        provider_id=provider_id,
        model_id=model_id,
        roles=roles,
        tags=tags,
        modalities=modalities,
        capabilities=capabilities,
        cost_posture=cost_posture,
        context_limit=context_limit,
        reliability=reliability,
        instructions=str(model.get("instructions") or "").strip(),
    )


def build_model_profiles(config: dict[str, Any], aliases: Iterable[str] | None = None) -> list[ModelProfile]:
    model_map = _dict(config.get("models", {}))
    selected = list(aliases) if aliases is not None else sorted(model_map)
    return [build_model_profile(config, alias) for alias in selected if alias in model_map]


def infer_task_requirements(
    task: str,
    mode: str = "review",
    attachments: Iterable[Any] | None = None,
) -> TaskRequirements:
    text = f"{mode} {task}".lower()
    required_modalities: list[str] = ["text"]
    evidence_types: list[str] = []
    for item in attachments or []:
        kind = _attachment_kind(item)
        if kind:
            evidence_types.append(kind)
            if kind == "image":
                required_modalities.append("image")
            elif kind == "audio":
                required_modalities.append("audio")
    if _contains_any(
        text, ["image", "photo", "picture", "screenshot", "camera", "vision", "图像", "图片", "截图", "摄像头", "视觉"]
    ):
        required_modalities.append("image")
    if _contains_any(text, ["voice", "audio", "record", "语音", "音频", "录音"]):
        required_modalities.append("audio")

    desired = list(MODE_CAPABILITIES.get(mode, []))
    if _contains_any(
        text, ["bug", "debug", "traceback", "exception", "脚本", "代码", "报错", "修复", "补丁", "diff", "patch"]
    ):
        desired.extend(["code", "debugging"])
    if _contains_any(text, ["architecture", "routing", "provider", "系统", "架构", "路由", "供应商", "中台"]):
        desired.extend(["architecture", "reasoning"])
    if _contains_any(
        text,
        ["hypothesis", "evidence", "decision", "research", "eval", "benchmark", "假设", "证据", "决策", "评测", "研究"],
    ):
        desired.extend(["research", "evidence", "evaluation"])
    if "image" in required_modalities:
        desired.append("vision")
    if "audio" in required_modalities:
        desired.append("audio")
    return TaskRequirements(
        mode=mode,
        required_modalities=_ordered_unique(required_modalities),
        desired_capabilities=_ordered_unique(desired),
        evidence_types=_ordered_unique(evidence_types),
    )


def explain_model_selection(
    config: dict[str, Any],
    aliases: Iterable[str],
    task: str = "",
    mode: str = "review",
    attachments: Iterable[Any] | None = None,
) -> list[RouteExplanation]:
    requirements = infer_task_requirements(task, mode, attachments)
    desired: set[str] = set(requirements.desired_capabilities)
    required_modalities: set[str] = set(requirements.required_modalities)
    explanations: list[RouteExplanation] = []
    for alias in aliases:
        profile = build_model_profile(config, alias)
        capabilities = set(profile.capabilities)
        modalities = set(profile.modalities)
        matched = sorted(desired & capabilities)
        missing = sorted(required_modalities - modalities)
        reasons: list[str] = []
        warnings: list[str] = []
        score = len(matched) * 2
        if matched:
            reasons.append("Matches task capabilities: " + ", ".join(matched) + ".")
        else:
            warnings.append("No explicit capability match for this task yet.")
        if not missing:
            reasons.append("Supports required modalities: " + ", ".join(requirements.required_modalities) + ".")
            score += 2
        else:
            warnings.append("Missing required modalities: " + ", ".join(missing) + ".")
            score -= len(missing) * 3
        if profile.roles:
            reasons.append("Assigned roles: " + ", ".join(profile.roles) + ".")
            score += 1
        if profile.tags:
            reasons.append("Focus tags: " + ", ".join(profile.tags) + ".")
            score += 1
        if profile.context_limit:
            reasons.append(f"Declared context limit: {profile.context_limit}.")
        else:
            warnings.append("No declared model context limit; using global context budget only.")
        if profile.cost_posture:
            reasons.append("Cost posture: " + profile.cost_posture + ".")
            if "remote" in profile.cost_posture.lower() or "cost" in profile.cost_posture.lower():
                warnings.append("Remote or billable provider; confirm permission/cost posture before large runs.")
        if profile.reliability and profile.reliability != "unmeasured":
            reasons.append("Reliability: " + profile.reliability + ".")
        else:
            warnings.append("Reliability history is not measured yet.")
        explanations.append(
            RouteExplanation(
                alias=alias,
                provider_id=profile.provider_id,
                model_id=profile.model_id,
                score=score,
                matched_capabilities=matched,
                missing_requirements=missing,
                reasons=reasons,
                warnings=warnings,
                profile=profile,
            )
        )
    return explanations


def recommend_model_aliases(
    config: dict[str, Any],
    task: str = "",
    mode: str = "review",
    attachments: Iterable[Any] | None = None,
    candidate_aliases: Iterable[str] | None = None,
    max_models: int = 4,
) -> list[RouteExplanation]:
    model_map = _dict(config.get("models", {}))
    aliases = list(candidate_aliases) if candidate_aliases is not None else sorted(model_map)
    explanations = explain_model_selection(config, aliases, task, mode, attachments)
    eligible = [item for item in explanations if not item.missing_requirements]
    pool = eligible or explanations
    ranked = sorted(
        pool,
        key=lambda item: (
            item.score,
            len(item.matched_capabilities),
            -len(item.warnings),
            item.alias,
        ),
        reverse=True,
    )
    limit = max(1, int(max_models or 1))
    return ranked[:limit]


def format_routing_markdown(explanations: Iterable[RouteExplanation]) -> str:
    items = list(explanations)
    if not items:
        return "No model routing explanation available."
    lines = ["## Routing Decision"]
    for item in items:
        lines.append(f"- `{item.alias}` -> `{item.provider_id}` / `{item.model_id}`; score `{item.score}`")
        if item.matched_capabilities:
            lines.append(f"  - Matched: {', '.join(item.matched_capabilities)}")
        if item.missing_requirements:
            lines.append(f"  - Missing: {', '.join(item.missing_requirements)}")
        if item.reasons:
            lines.append(f"  - Why: {' '.join(item.reasons)}")
        if item.warnings:
            lines.append(f"  - Warnings: {' '.join(item.warnings)}")
    return "\n".join(lines)


def profile_summary(profile: ModelProfile) -> str:
    context = str(profile.context_limit) if profile.context_limit else "not declared"
    lines = [
        f"Alias: {profile.alias}",
        f"Provider: {profile.provider_id}",
        f"Model ID: {profile.model_id}",
        f"Modalities: {', '.join(profile.modalities) or 'none'}",
        f"Capabilities: {', '.join(profile.capabilities) or 'none'}",
        f"Roles: {', '.join(profile.roles) or 'none'}",
        f"Tags: {', '.join(profile.tags) or 'none'}",
        f"Context limit: {context}",
        f"Cost posture: {profile.cost_posture or 'not declared'}",
        f"Reliability: {profile.reliability or 'unmeasured'}",
    ]
    if profile.instructions:
        lines.append(f"Human guidance: {profile.instructions}")
    return "\n".join(lines)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in re.split(r"[,;]", value) if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _ordered_unique(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for value in values:
        item = str(value).strip().lower()
        if not item or item in seen:
            continue
        seen.add(item)
        output.append(item)
    return output


def _first_int(*values: Any) -> int | None:
    for value in values:
        try:
            if value is None or value == "":
                continue
            parsed = int(value)
            if parsed > 0:
                return parsed
        except (TypeError, ValueError):
            continue
    return None


def _attachment_kind(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("kind") or "").strip().lower()
    if isinstance(item, str):
        suffix = Path(item).suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            return "image"
        if suffix in AUDIO_SUFFIXES:
            return "audio"
        return "text" if suffix else ""
    return str(getattr(item, "kind", "") or "").strip().lower()


def _contains_any(text: str, needles: Iterable[str]) -> bool:
    return any(needle.lower() in text for needle in needles)
