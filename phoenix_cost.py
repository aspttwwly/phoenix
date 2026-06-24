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
    # DeepSeek
    "deepseek-chat": {"input": 0.27, "output": 1.10},
    "deepseek-reasoner": {"input": 0.55, "output": 2.19},
    # OpenAI
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4.1": {"input": 2.00, "output": 8.00},
    "gpt-4.1-mini": {"input": 0.40, "output": 1.60},
    "gpt-4.1-nano": {"input": 0.10, "output": 0.40},
    "o3-mini": {"input": 1.10, "output": 4.40},
    # Anthropic
    "claude-sonnet-4-20250514": {"input": 3.00, "output": 15.00},
    "claude-3-5-haiku-20241022": {"input": 0.80, "output": 4.00},
    "claude-3-5-sonnet-20241022": {"input": 3.00, "output": 15.00},
    "claude-3-opus-20240229": {"input": 15.00, "output": 75.00},
    # Google Gemini
    "gemini-2.0-flash": {"input": 0.10, "output": 0.40},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60},
    "gemini-1.5-pro": {"input": 1.25, "output": 5.00},
    "gemini-1.5-flash": {"input": 0.075, "output": 0.30},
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
) -> float:
    """Calculate cost in USD for a single model call.

    Returns 0.0 if the model is not in the price table (e.g. local Ollama
    models with no direct API cost).
    """
    price = _find_price(model, price_overrides)
    if not price:
        return 0.0
    input_cost = (prompt_tokens / 1_000_000) * price.get("input", 0.0)
    output_cost = (completion_tokens / 1_000_000) * price.get("output", 0.0)
    return input_cost + output_cost


def format_cost_summary(results: list[Any]) -> dict[str, Any]:
    """Aggregate token counts and costs across a list of ModelCallResult objects.

    Returns a dict with:
    - ``total_prompt_tokens``, ``total_completion_tokens``, ``total_tokens``
    - ``total_cost_usd``
    - ``per_model``: breakdown by model alias
    """
    total_prompt = 0
    total_completion = 0
    total_cost = 0.0
    per_model: dict[str, dict[str, Any]] = {}

    for result in results:
        pt = getattr(result, "prompt_tokens", 0)
        ct = getattr(result, "completion_tokens", 0)
        cost = getattr(result, "cost_usd", 0.0)
        alias = getattr(result, "alias", "unknown")

        total_prompt += pt
        total_completion += ct
        total_cost += cost

        if alias not in per_model:
            per_model[alias] = {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "call_count": 0,
            }
        per_model[alias]["prompt_tokens"] += pt
        per_model[alias]["completion_tokens"] += ct
        per_model[alias]["total_tokens"] += pt + ct
        per_model[alias]["cost_usd"] += cost
        per_model[alias]["call_count"] += 1

    return {
        "total_prompt_tokens": total_prompt,
        "total_completion_tokens": total_completion,
        "total_tokens": total_prompt + total_completion,
        "total_cost_usd": round(total_cost, 6),
        "per_model": {k: {**v, "cost_usd": round(v["cost_usd"], 6)} for k, v in per_model.items()},
    }
