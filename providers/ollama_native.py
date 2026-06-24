"""Ollama native provider client.

Uses Ollama's native ``/api/chat`` endpoint with support for:
- Ollama-specific option keys (num_ctx, top_k, seed, etc.)
- Native image handling via base64-encoded payloads
- Model detail listing via ``/api/tags``
"""

from __future__ import annotations

import json
from typing import Any

try:
    from .openai_compatible import OpenAICompatibleClient
except ImportError:  # pragma: no cover
    from providers.openai_compatible import OpenAICompatibleClient  # type: ignore[no-redef]


class OllamaNativeClient(OpenAICompatibleClient):
    """Client for local Ollama instances using the native API."""

    # ── Ollama URL helpers ───────────────────────────────────────────

    def _ollama_base(self) -> str:
        """Return the Ollama base URL without the ``/v1`` suffix."""
        if not self.base_url:
            raise ValueError(f"Provider {self.provider_name} has no base_url.")
        base = self.base_url
        if base.endswith("/v1"):
            base = base[:-3]
        return base.rstrip("/")

    def _ollama_chat_url(self) -> str:
        return f"{self._ollama_base()}/api/chat"

    def _ollama_tags_url(self) -> str:
        return f"{self._ollama_base()}/api/tags"

    # ── Option splitting ─────────────────────────────────────────────

    _OLLAMA_OPTION_KEYS = frozenset(
        {
            "mirostat",
            "mirostat_eta",
            "mirostat_tau",
            "num_ctx",
            "num_keep",
            "repeat_last_n",
            "repeat_penalty",
            "seed",
            "stop",
            "tfs_z",
            "top_k",
            "top_p",
        }
    )

    def _split_ollama_extra_body(self, extra_body: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        options: dict[str, Any] = {}
        payload_extra: dict[str, Any] = {}
        if not extra_body:
            return options, payload_extra
        for key, value in extra_body.items():
            if key == "options" and isinstance(value, dict):
                options.update(value)
            elif key in self._OLLAMA_OPTION_KEYS:
                options[key] = value
            else:
                payload_extra[key] = value
        return options, payload_extra

    # ── Chat: text ───────────────────────────────────────────────────

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.2,
        max_tokens: int = 2048,
        extra_body: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Use the Ollama native ``/api/chat`` endpoint for text conversations."""
        option_extra, payload_extra = self._split_ollama_extra_body(extra_body)
        options: dict[str, Any] = {"temperature": temperature, "num_predict": max_tokens}
        options.update(option_extra)
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        payload.update(payload_extra)
        data = self._request_json_url(self._ollama_chat_url(), payload)
        text = self._parse_ollama_response(data)
        usage: dict[str, Any] = {}
        if "prompt_eval_count" in data:
            usage["prompt_tokens"] = data["prompt_eval_count"]
        if "eval_count" in data:
            usage["completion_tokens"] = data["eval_count"]
        usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
        return text, usage

    def chat_with_images(
        self,
        model: str,
        prompt: str,
        image_paths: list[str],
        temperature: float = 0.2,
        max_tokens: int = 2048,
        extra_body: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Send a chat request with base64-encoded images via Ollama native API."""
        # Import here to avoid hard dependency on PIL at module level
        try:
            from model_committee import image_payload_base64
        except ImportError:
            try:
                # Fallback: read raw file as base64
                import base64

                def image_payload_base64(path: str) -> str:
                    return base64.b64encode(open(path, "rb").read()).decode("ascii")
            except Exception:
                import base64

                def image_payload_base64(path: str) -> str:
                    return base64.b64encode(open(path, "rb").read()).decode("ascii")

        options: dict[str, Any] = {"temperature": temperature, "num_predict": max_tokens}
        option_extra, payload_extra = self._split_ollama_extra_body(extra_body)
        options.update(option_extra)
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are one member of a multi-model committee. "
                        "Stay within your assigned role and be explicit about uncertainty."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                    "images": [image_payload_base64(path) for path in image_paths],
                },
            ],
            "stream": False,
            "options": options,
        }
        payload.update(payload_extra)
        data = self._request_json_url(self._ollama_chat_url(), payload)
        text = self._parse_ollama_response(data)
        usage: dict[str, Any] = {}
        if "prompt_eval_count" in data:
            usage["prompt_tokens"] = data["prompt_eval_count"]
        if "eval_count" in data:
            usage["completion_tokens"] = data["eval_count"]
        usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
        return text, usage

    # ── Model listing ────────────────────────────────────────────────

    def list_model_details(self) -> list[dict[str, Any]]:
        """Return detailed model info from Ollama's ``/api/tags`` endpoint."""
        data = self._request_json_url(self._ollama_tags_url())
        models = data.get("models", [])
        if isinstance(models, list):
            return [item for item in models if isinstance(item, dict)]
        return []

    # Keep backward-compatible alias for CommitteeRunner
    list_ollama_model_details = list_model_details

    # ── Response parsing ─────────────────────────────────────────────

    @staticmethod
    def _parse_ollama_response(data: dict[str, Any]) -> str:
        """Extract text from an Ollama native API response."""
        message = data.get("message") or {}
        for key in ("content", "thinking", "reasoning", "reasoning_content"):
            value = message.get(key)
            if isinstance(value, str) and value.strip():
                return value
        response = data.get("response")
        if isinstance(response, str) and response.strip():
            return response
        return json.dumps(message or data, ensure_ascii=False, indent=2)
