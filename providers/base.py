"""ProviderClient protocol — the contract every AI provider must satisfy."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ProviderClient(Protocol):
    """Minimal interface that ``CommitteeRunner`` requires from a provider.

    Every provider adapter must implement at least :meth:`chat` and
    :meth:`list_models`.  Providers may expose additional optional methods
    (e.g. ``chat_with_images``, ``list_model_details``) that callers can
    probe via ``hasattr``.
    """

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.2,
        max_tokens: int = 2048,
        extra_body: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Send a chat completion request and return ``(text, usage)``.

        ``usage`` is a dict that may contain ``prompt_tokens``,
        ``completion_tokens``, and ``total_tokens``.  Providers that do not
        report usage should return an empty dict.
        """
        ...

    def list_models(self) -> list[str]:
        """Return a sorted list of model IDs available from this provider."""
        ...
