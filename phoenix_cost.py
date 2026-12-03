"""Cost tracking for Phoenix model calls.

Provides a price table for common models and functions to calculate
dollar costs from token counts.  ``CommitteeRunner`` calls
:func:`calculate_cost` after each invocation and :func:`format_cost_summary`
to summarise a full run.
"""

from __future__ import annotations

from typing import Any

# ── Price table (USD per 1 000 000 tokens) ────────────────────────────
# Prices are approximate and may change.  Override via the
# ``price_overrides`` parameter or by editing this table.

PRICE_TABLE: dict[str, dict[str, float]] = {
    # DeepSeek (cache_hit_input reflects DeepSeek prefix-cache discount tier)
    "deepseek-flash": {"input": 0.14, "cache_hit_input": 0.014, "output": 0.42, "off_peak_ratio": 0.50},
    "deepseek-v4.1-flash": {"input": 0.14, "cache_hit_input": 0.014, "output": 0.42, "off_peak_ratio": 0.50},
    "deepseek-chat": {"input": 0.27, "cache_hit_input": 0.07, "output": 1.10, "off_peak_ratio": 0.50},
    "deepseek-reasoner": {"input": 0.55, "cache_hit_input": 0.14, "output": 2.19, "off_peak_ratio": 0.25},
    # OpenAI
    "gpt-4o": {"input": 2.50, "cache_hit_input": 1.25, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "cache_hit_input": 0.075, "output": 0.60},
    "gpt-4.1": {"input": 2.00, "cache_hit_input": 0.50, "output": 8.00},
    "gpt-4.1-mini": {"input": 0.40, "cache_hit_input": 0.10, "output": 1.60},
    "gpt-4.1-nano": {"input": 0.10, "cache_hit_input": 0.025, "output": 0.40},
    "o3-mini": {"input": 1.10, "cache_hit_input": 0.55, "output": 4.40},
    # Anthropic
    "claude-sonnet-4-20250514": {"input": 3.00, "cache_hit_input": 0.30, "output": 15.00},
    "claude-3-5-haiku-20241022": {"input": 0.80, "cache_hit_input": 0.08, "output": 4.00},
    "claude-3-5-sonnet-20241022": {"input": 3.00, "cache_hit_input": 0.30, "output": 15.00},
    "claude-3-opus-20240229": {"input": 15.00, "cache_hit_input": 1.50, "output": 75.00},
    # Google Gemini
    "gemini-2.0-flash": {"input": 0.10, "cache_hit_input": 0.025, "output": 0.40},
    "gemini-2.5-pro": {"input": 1.25, "cache_hit_input": 0.31, "output": 10.00},
    "gemini-2.5-flash": {"input": 0.15, "cache_hit_input": 0.0375, "output": 0.60},
    "gemini-1.5-pro": {"input": 1.25, "cache_hit_input": 0.31, "output": 5.00},
    "gemini-1.5-flash": {"input": 0.075, "cache_hit_input": 0.01875, "output": 0.30},
}


def _nonneg_int(value: Any) -> int | None:
    if type(value) is int and value >= 0:
        return value
    return None


def extract_cache_stats(usage: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize DeepSeek / OpenAI / Anthropic prompt-cache token counts from a usage dict."""
    if not isinstance(usage, dict) or not usage:
        return {
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "uncached_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cache_hit_rate": 0.0,
            "cache_reported": False,
        }
    prompt_tokens = _nonneg_int(usage.get("prompt_tokens"))
    if prompt_tokens is None:
        prompt_tokens = _nonneg_int(usage.get("input_tokens")) or 0
    completion_tokens = _nonneg_int(usage.get("completion_tokens"))
    if completion_tokens is None:
        completion_tokens = _nonneg_int(usage.get("output_tokens")) or 0
    total_tokens = _nonneg_int(usage.get("total_tokens"))
    if total_tokens is None:
        total_tokens = prompt_tokens + completion_tokens

    # DeepSeek native fields: prompt_cache_hit_tokens + prompt_cache_miss_tokens
    hit = _nonneg_int(usage.get("prompt_cache_hit_tokens"))
    miss = _nonneg_int(usage.get("prompt_cache_miss_tokens"))
    cache_reported = (hit is not None) or (miss is not None)

    if hit is None:
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            nested = _nonneg_int(details.get("cached_tokens"))
            if nested is not None:
                hit = nested
                cache_reported = True
    if hit is None:
        flat_cached = _nonneg_int(usage.get("cached_input_tokens"))
        if flat_cached is None:
            flat_cached = _nonneg_int(usage.get("cache_read_input_tokens"))
        if flat_cached is not None:
            hit = flat_cached
            cache_reported = True

    if prompt_tokens == 0 and (hit is not None or miss is not None):
        prompt_tokens = (hit or 0) + (miss or 0)
    elif hit is not None and hit > 0:
        # Some providers/harnesses report input_tokens as uncached-only while total_tokens includes cached reads.
        if total_tokens > 0 and (prompt_tokens + hit + completion_tokens == total_tokens):
            prompt_tokens = prompt_tokens + hit
        elif hit > prompt_tokens and miss is None:
            prompt_tokens = prompt_tokens + hit
    cached_tokens = min(prompt_tokens, hit or 0)
    uncached_tokens = max(0, miss if (miss is not None and (hit or 0) + miss == prompt_tokens) else (prompt_tokens - cached_tokens))
    hit_rate = round(cached_tokens / prompt_tokens, 4) if prompt_tokens > 0 else 0.0
    return {
        "prompt_tokens": prompt_tokens,
        "cached_tokens": cached_tokens,
        "uncached_tokens": uncached_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cache_hit_rate": hit_rate,
        "cache_reported": cache_reported,
    }


def _find_price(model: str, overrides: dict[str, dict[str, float]] | None = None) -> dict[str, float] | None:
    """Look up a model in the overrides table, then the built-in table.

    Supports partial matching: ``"deepseek-chat"`` matches
    ``"deepseek-v3-0324:671b"`` when the model string starts with the key.
    """
    tables = []
    if overrides:
        tables.append(overrides)
    tables.append(PRICE_TABLE)

    lower_model = model.lower()
    for table in tables:
        # Exact match first
        if model in table:
            return table[model]
        if lower_model in {k.lower(): k for k in table}:
            return table.get(model) or table.get(lower_model)
        # Prefix match (e.g. "deepseek-chat" matches "deepseek-chat:latest")
        for key, price in table.items():
            if lower_model.startswith(key.lower()):
                return price
    return None


def calculate_cost(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    price_overrides: dict[str, dict[str, float]] | None = None,
    *,
    cached_prompt_tokens: int = 0,
    off_peak: bool = False,
) -> float:
    """Calculate cost in USD for a single model call (prefix-cache & off-peak aware).

    Returns 0.0 if the model is not in the price table (e.g. local Ollama
    models with no direct API cost).
    """
    price = _find_price(model, price_overrides)
    if not price:
        return 0.0
    total_prompt = max(0, int(prompt_tokens or 0))
    cached = min(total_prompt, max(0, int(cached_prompt_tokens or 0)))
    uncached = max(0, total_prompt - cached)
    input_rate = float(price.get("input", 0.0))
    cache_rate = float(price.get("cache_hit_input", input_rate))
    output_rate = float(price.get("output", 0.0))
    mult = float(price.get("off_peak_ratio", 1.0)) if off_peak else 1.0
    input_cost = ((uncached / 1_000_000) * input_rate + (cached / 1_000_000) * cache_rate) * mult
    output_cost = (max(0, int(completion_tokens or 0)) / 1_000_000) * output_rate * mult
    return input_cost + output_cost


def calculate_usage_cost(
    model: str,
    usage: dict[str, Any] | None,
    price_overrides: dict[str, dict[str, float]] | None = None,
    *,
    off_peak: bool = False,
) -> dict[str, Any]:
    """Compute cache-aware cost, uncached baseline cost, and prefix-cache savings from a raw usage dict."""
    stats = extract_cache_stats(usage)
    price = _find_price(model, price_overrides)
    actual_cost = calculate_cost(
        model,
        stats["prompt_tokens"],
        stats["completion_tokens"],
        price_overrides,
        cached_prompt_tokens=stats["cached_tokens"],
        off_peak=off_peak,
    )
    uncached_cost = calculate_cost(
        model,
        stats["prompt_tokens"],
        stats["completion_tokens"],
        price_overrides,
        cached_prompt_tokens=0,
        off_peak=off_peak,
    )
    savings = max(0.0, uncached_cost - actual_cost)
    return {
        **stats,
        "price_found": price is not None,
        "cost_usd": round(actual_cost, 6),
        "uncached_cost_usd": round(uncached_cost, 6),
        "savings_usd": round(savings, 6),
    }


def format_cost_summary(results: list[Any]) -> dict[str, Any]:
    """Aggregate token counts, prefix-cache hits, savings, and costs across ModelCallResult objects."""
    total_prompt = 0
    total_cached = 0
    total_completion = 0
    total_cost = 0.0
    total_savings = 0.0
    per_model: dict[str, dict[str, Any]] = {}

    for result in results:
        pt = getattr(result, "prompt_tokens", 0) or 0
        cached = getattr(result, "cached_prompt_tokens", 0) or 0
        ct = getattr(result, "completion_tokens", 0) or 0
        cost = getattr(result, "cost_usd", 0.0) or 0.0
        savings = getattr(result, "savings_usd", 0.0) or 0.0
        alias = getattr(result, "alias", "unknown")

        total_prompt += pt
        total_cached += min(pt, max(0, cached))
        total_completion += ct
        total_cost += cost
        total_savings += savings

        if alias not in per_model:
            per_model[alias] = {
                "prompt_tokens": 0,
                "cached_prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "savings_usd": 0.0,
                "call_count": 0,
            }
        per_model[alias]["prompt_tokens"] += pt
        per_model[alias]["cached_prompt_tokens"] += min(pt, max(0, cached))
        per_model[alias]["completion_tokens"] += ct
        per_model[alias]["total_tokens"] += pt + ct
        per_model[alias]["cost_usd"] += cost
        per_model[alias]["savings_usd"] += savings
        per_model[alias]["call_count"] += 1

    return {
        "total_prompt_tokens": total_prompt,
        "total_cached_tokens": total_cached,
        "overall_cache_hit_rate": round(total_cached / total_prompt, 4) if total_prompt > 0 else 0.0,
        "total_completion_tokens": total_completion,
        "total_tokens": total_prompt + total_completion,
        "total_cost_usd": round(total_cost, 6),
        "total_savings_usd": round(total_savings, 6),
        "per_model": {
            k: {
                **v,
                "cache_hit_rate": round(v["cached_prompt_tokens"] / v["prompt_tokens"], 4) if v["prompt_tokens"] > 0 else 0.0,
                "cost_usd": round(v["cost_usd"], 6),
                "savings_usd": round(v["savings_usd"], 6),
            }
            for k, v in per_model.items()
        },
    }
