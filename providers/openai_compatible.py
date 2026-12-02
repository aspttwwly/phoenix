"""OpenAI-compatible provider client.

Works with any service that exposes the ``/v1/chat/completions`` endpoint:
OpenAI, DeepSeek, Azure OpenAI, Together AI, Groq, Fireworks, etc.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from deepseek_model_policy import assert_deepseek_model_allowed


class OpenAICompatibleClient:
    """Client for providers that implement the OpenAI chat-completions API."""

    def __init__(self, provider_name: str, provider: dict[str, Any]) -> None:
        self.provider_name = provider_name
        self.provider = provider
        self.base_url = str(provider.get("base_url", "")).rstrip("/")
        self.timeout = int(provider.get("timeout_seconds") or 120)
        self.last_response_meta: dict[str, Any] = {}

    # ── API key resolution ───────────────────────────────────────────

    def _api_key(self) -> str:
        explicit_value = str(self.provider.get("api_key") or "").strip()
        if explicit_value:
            return explicit_value
        key_file = str(self.provider.get("api_key_file") or "").strip()
        if key_file:
            path = Path(key_file).expanduser()
            if path.exists():
                file_value = path.read_text(encoding="utf-8", errors="replace").strip()
                if file_value:
                    return file_value
        env_name = str(self.provider.get("api_key_env") or "").strip()
        if env_name:
            env_value = os.environ.get(env_name, "")
            if env_value:
                return env_value.strip()
        return ""

    # ── HTTP helpers ─────────────────────────────────────────────────

    def _request_json_url(
        self,
        url: str,
        payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if payload is not None and "model" in payload:
            # Validate the final merged payload, including extra_body overrides.
            assert_deepseek_model_allowed(payload["model"], provider_name=self.provider_name, base_url=self.base_url)
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers: dict[str, str] = {"Content-Type": "application/json"}
        api_key = self._api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(
            url,
            data=body,
            headers=headers,
            method="GET" if payload is None else "POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach {url}: {exc.reason}") from exc
        except OSError as exc:
            raise RuntimeError(f"Connection failed while calling {url}: {exc}") from exc
        if not data:
            return {}
        return json.loads(data)

    def _request_json(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if not self.base_url:
            raise ValueError(f"Provider {self.provider_name} has no base_url.")
        url = f"{self.base_url}/{path.lstrip('/')}"
        return self._request_json_url(url, payload, extra_headers=extra_headers)

    # ── Public API ───────────────────────────────────────────────────

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.2,
        max_tokens: int = 2048,
        extra_body: dict[str, Any] | None = None,
        seed: int | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Send a ``/chat/completions`` request and return ``(text, usage)``.

        Handles DeepSeek ``reasoning`` / ``reasoning_content`` fields as a
        fallback when ``content`` is empty.
        """
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if seed is not None:
            payload["seed"] = int(seed)
        if extra_body:
            payload.update(extra_body)
        started = time.monotonic()
        data = self._request_json("/chat/completions", payload)
        elapsed_ms = max(0, int(round((time.monotonic() - started) * 1000)))
        self.last_response_meta = {
            "model": data.get("model"),
            "system_fingerprint": data.get("system_fingerprint"),
            "elapsed_ms": elapsed_ms,
        }
        text = self._parse_chat_response(data)
        usage = data.get("usage") or {}
        return text, usage

    def list_models(self) -> list[str]:
        """Return sorted model IDs from the ``/models`` endpoint."""
        data = self._request_json("/models")
        models = data.get("data", [])
        if isinstance(models, list):
            return sorted(str(item.get("id", item)) for item in models)
        return []

    # ── Auth detection ───────────────────────────────────────────────

    def is_auth_failure(self, error: str) -> bool:
        """Return True if the error string looks like an authentication failure."""
        text = str(error or "").lower()
        return "http 401" in text or "authentication" in text or "invalid api key" in text

    # ── Response parsing ─────────────────────────────────────────────

    @staticmethod
    def _parse_chat_response(data: dict[str, Any]) -> str:
        """Extract text from an OpenAI-format chat response with DeepSeek fallbacks."""
        choices = data.get("choices") or []
        if not choices:
            return json.dumps(data, ensure_ascii=False, indent=2)
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content
        reasoning = message.get("reasoning")
        if isinstance(reasoning, str) and reasoning.strip():
            return reasoning
        reasoning_content = message.get("reasoning_content")
        if isinstance(reasoning_content, str) and reasoning_content.strip():
            return reasoning_content
        return json.dumps(message, ensure_ascii=False, indent=2)
