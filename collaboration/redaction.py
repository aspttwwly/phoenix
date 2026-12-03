"""Redact common credential forms before persistence and handoff export."""

from __future__ import annotations

import re
from typing import Any

_BEARER = re.compile(r"(?i)\b(?:Bearer|Basic|Digest|Token)\s+[A-Za-z0-9._~+/\-=]+")
_KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b")
_ASSIGNMENT = re.compile(
    r"""(?ix)(["']?(?:[a-z0-9_]*api[_ -]?key|[a-z0-9_]*token|[a-z0-9_]*password|"""
    r"""[a-z0-9_]*secret|authorization)["']?\s*[:=]\s*)"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;]+)"""
)
_PRIVATE_FIELD = re.compile(r"(?i)(?:api[_-]?key|token|secret|password|authorization)$")


def redact(value: Any) -> Any:
    if isinstance(value, str):
        value = _BEARER.sub("Bearer [REDACTED]", value)
        value = _KEY.sub("[REDACTED]", value)
        return _ASSIGNMENT.sub(r"\1[REDACTED]", value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if _PRIVATE_FIELD.search(str(key)) else redact(item)
            for key, item in value.items()
        }
    return value
