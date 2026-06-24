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
    ) -> str:
        """Send a chat completion request and return the model's text output."""
        ...

    def list_models(self) -> list[str]:
        """Return a sorted list of model IDs available from this provider."""
        ...
