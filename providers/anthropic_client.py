"""Anthropic Claude provider client.

Implements the Anthropic Messages API (``/v1/messages``).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from deepseek_model_policy import assert_deepseek_model_allowed

ANTHROPIC_VERSION = "2023-06-01"


class AnthropicClient:
    """Client for Anthropic's Claude models via the Messages API."""

    def __init__(self, provider_name: str, provider: dict[str, Any]) -> None:
        self.provider_name = provider_name
        self.provider = provider
        self.base_url = str(provider.get("base_url") or "https://api.anthropic.com").rstrip("/")
        self.timeout = int(provider.get("timeout_seconds") or 120)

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

    # ── HTTP helper ──────────────────────────────────────────────────

    def _request(
        self,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if isinstance(payload, dict) and "model" in payload:
            assert_deepseek_model_allowed(payload["model"], provider_name=self.provider_name, base_url=url)
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        api_key = self._api_key()
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }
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

    # ── Message conversion ───────────────────────────────────────────

    @staticmethod
    def _convert_messages(
        messages: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]]]:
        """Split OpenAI-format messages into Anthropic system + messages.

        Anthropic requires ``system`` as a top-level parameter, not a message role.
        """
        system_text = ""
        converted: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "")
            if role == "system":
                content = msg.get("content", "")
                if isinstance(content, str):
                    system_text = content
                elif isinstance(content, list):
                    parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
                    system_text = "\n".join(parts)
            else:
                converted.append(msg)
        return system_text, converted

    @staticmethod
    def _convert_image_url_to_anthropic(image_url: str) -> dict[str, Any] | None:
        """Convert an OpenAI-format ``image_url`` to Anthropic image source format."""
        if not image_url.startswith("data:"):
            return None
        # data:image/jpeg;base64,<data>
        try:
            header, encoded = image_url.split(",", 1)
            media_type = header.split(":")[1].split(";")[0]
            return {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": encoded,
                },
            }
        except (ValueError, IndexError):
            return None

    # ── Public API ───────────────────────────────────────────────────

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.2,
        max_tokens: int = 2048,
        extra_body: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Send a Messages API request and return ``(text, usage)``."""
        system_text, user_messages = self._convert_messages(messages)

        # Convert OpenAI-format image content to Anthropic format
        for msg in user_messages:
            content = msg.get("content")
            if isinstance(content, list):
                new_content: list[dict[str, Any]] = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        url = part.get("image_url", {}).get("url", "")
                        converted = self._convert_image_url_to_anthropic(url)
                        if converted:
                            new_content.append(converted)
                    elif isinstance(part, dict) and part.get("type") == "text":
                        new_content.append({"type": "text", "text": part.get("text", "")})
                    else:
                        new_content.append(part)
                msg["content"] = new_content

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": user_messages,
        }
        if system_text:
            payload["system"] = system_text
        if extra_body:
            # Pass through Anthropic-specific extras like thinking, top_k, top_p
            for key in ("thinking", "top_k", "top_p", "stop_sequences", "metadata"):
                if key in extra_body:
                    payload[key] = extra_body[key]

        data = self._request(f"{self.base_url}/v1/messages", payload)
        text = self._parse_response(data)
        # Anthropic usage: {"input_tokens": N, "output_tokens": N}
        raw_usage = data.get("usage") or {}
        usage: dict[str, Any] = {
            "prompt_tokens": raw_usage.get("input_tokens", 0),
            "completion_tokens": raw_usage.get("output_tokens", 0),
            "total_tokens": raw_usage.get("input_tokens", 0) + raw_usage.get("output_tokens", 0),
        }
        return text, usage

    def list_models(self) -> list[str]:
        """Return known Claude model IDs.

        Anthropic does not expose a ``/models`` endpoint in the same way as
        OpenAI, so we return a curated list that can be extended via config.
        """
        configured = self.provider.get("known_models")
        if isinstance(configured, list) and configured:
            return sorted(str(m) for m in configured)
        return [
            "claude-sonnet-4-20250514",
            "claude-3-5-haiku-20241022",
            "claude-3-5-sonnet-20241022",
            "claude-3-opus-20240229",
        ]

    def is_auth_failure(self, error: str) -> bool:
        text = str(error or "").lower()
        return "http 401" in text or "authentication" in text or "invalid api key" in text

    # ── Response parsing ─────────────────────────────────────────────

    @staticmethod
    def _parse_response(data: dict[str, Any]) -> str:
        """Extract text from an Anthropic Messages API response."""
        content = data.get("content")
        if isinstance(content, list):
            text_parts: list[str] = []
            thinking_parts: list[str] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")
                if block_type == "text":
                    t = block.get("text", "")
                    if isinstance(t, str) and t.strip():
                        text_parts.append(t)
                elif block_type == "thinking":
                    t = block.get("thinking", "")
                    if isinstance(t, str) and t.strip():
                        thinking_parts.append(t)
            if text_parts:
                return "\n".join(text_parts)
            if thinking_parts:
                return "\n".join(thinking_parts)
        # Fallback
        return json.dumps(data, ensure_ascii=False, indent=2)
