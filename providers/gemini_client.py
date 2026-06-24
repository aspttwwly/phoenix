"""Google Gemini provider client.

Implements the Gemini ``generateContent`` API.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


class GeminiClient:
    """Client for Google's Gemini models via the generateContent API."""

    DEFAULT_BASE = "https://generativelanguage.googleapis.com"

    def __init__(self, provider_name: str, provider: dict[str, Any]) -> None:
        self.provider_name = provider_name
        self.provider = provider
        self.base_url = str(provider.get("base_url") or self.DEFAULT_BASE).rstrip("/")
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

    def _request(self, url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers: dict[str, str] = {"Content-Type": "application/json"}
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
        """Convert OpenAI-format messages to Gemini ``contents`` format.

        Returns ``(system_instruction, contents)`` where contents use
        Gemini's ``role``/``parts`` structure.
        """
        system_text = ""
        contents: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            if role == "system":
                if isinstance(content, str):
                    system_text = content
                elif isinstance(content, list):
                    parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
                    system_text = "\n".join(parts)
                continue

            parts: list[dict[str, Any]] = []
            if isinstance(content, str):
                parts.append({"text": content})
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict):
                        if item.get("type") == "text":
                            parts.append({"text": item.get("text", "")})
                        elif item.get("type") == "image_url":
                            url = item.get("image_url", {}).get("url", "")
                            if url.startswith("data:"):
                                try:
                                    header, encoded = url.split(",", 1)
                                    media_type = header.split(":")[1].split(";")[0]
                                    parts.append(
                                        {
                                            "inline_data": {
                                                "mime_type": media_type,
                                                "data": encoded,
                                            }
                                        }
                                    )
                                except (ValueError, IndexError):
                                    pass
            gemini_role = "model" if role == "assistant" else "user"
            if parts:
                contents.append({"role": gemini_role, "parts": parts})
        return system_text, contents

    # ── Public API ───────────────────────────────────────────────────

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.2,
        max_tokens: int = 2048,
        extra_body: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Send a ``generateContent`` request and return ``(text, usage)``."""
        api_key = self._api_key()
        system_text, contents = self._convert_messages(messages)

        generation_config: dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if extra_body:
            for key in ("topP", "topK", "candidateCount", "stopSequences"):
                if key in extra_body:
                    generation_config[key] = extra_body[key]

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": generation_config,
        }
        if system_text:
            payload["systemInstruction"] = {
                "parts": [{"text": system_text}],
            }
        if extra_body and "safetySettings" in extra_body:
            payload["safetySettings"] = extra_body["safetySettings"]

        url = f"{self.base_url}/v1beta/models/{model}:generateContent?key={api_key}"
        data = self._request(url, payload)
        text = self._parse_response(data)
        # Gemini usage: usageMetadata.promptTokenCount, candidatesTokenCount, totalTokenCount
        meta = data.get("usageMetadata") or {}
        usage: dict[str, Any] = {
            "prompt_tokens": meta.get("promptTokenCount", 0),
            "completion_tokens": meta.get("candidatesTokenCount", 0),
            "total_tokens": meta.get("totalTokenCount", 0),
        }
        return text, usage

    def list_models(self) -> list[str]:
        """Query the Gemini ``/models`` endpoint for available models."""
        api_key = self._api_key()
        url = f"{self.base_url}/v1beta/models?key={api_key}"
        data = self._request(url)
        models = data.get("models", [])
        result = []
        for m in models:
            if not isinstance(m, dict):
                continue
            name = m.get("name", "")
            # Gemini model names look like "models/gemini-1.5-pro"
            if "/" in name:
                name = name.split("/", 1)[1]
            supported = m.get("supportedGenerationMethods", [])
            if "generateContent" in supported:
                result.append(name)
        return sorted(result) if result else self._fallback_models()

    def _fallback_models(self) -> list[str]:
        configured = self.provider.get("known_models")
        if isinstance(configured, list) and configured:
            return sorted(str(m) for m in configured)
        return ["gemini-1.5-flash", "gemini-1.5-pro", "gemini-2.0-flash"]

    def is_auth_failure(self, error: str) -> bool:
        text = str(error or "").lower()
        return "http 401" in text or "http 403" in text or "api key" in text

    # ── Response parsing ─────────────────────────────────────────────

    @staticmethod
    def _parse_response(data: dict[str, Any]) -> str:
        """Extract text from a Gemini ``generateContent`` response."""
        candidates = data.get("candidates") or []
        if not candidates:
            return json.dumps(data, ensure_ascii=False, indent=2)
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
        if text_parts:
            return "\n".join(t for t in text_parts if t.strip())
        return json.dumps(data, ensure_ascii=False, indent=2)
