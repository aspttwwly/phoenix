"""Provider client factory and registry.

Maps provider ``type`` strings to client classes.  ``CommitteeRunner``
calls :func:`create_provider_client` instead of hard-coding a single
client type.
"""

from __future__ import annotations

from typing import Any

try:
    from .anthropic_client import AnthropicClient
    from .base import ProviderClient
    from .gemini_client import GeminiClient
    from .ollama_native import OllamaNativeClient
    from .openai_compatible import OpenAICompatibleClient
except ImportError:  # pragma: no cover
    from providers.anthropic_client import AnthropicClient  # type: ignore[no-redef]
    from providers.base import ProviderClient  # type: ignore[no-redef]
    from providers.gemini_client import GeminiClient  # type: ignore[no-redef]
    from providers.ollama_native import OllamaNativeClient  # type: ignore[no-redef]
    from providers.openai_compatible import OpenAICompatibleClient  # type: ignore[no-redef]

_CLIENT_REGISTRY: dict[str, type[OpenAICompatibleClient | AnthropicClient | GeminiClient | OllamaNativeClient]] = {
    "openai_compatible": OpenAICompatibleClient,
    "ollama": OllamaNativeClient,
    "anthropic": AnthropicClient,
    "gemini": GeminiClient,
}


def register_provider_type(type_name: str, client_class: type) -> None:
    """Register a custom provider type at runtime (plugin hook)."""
    _CLIENT_REGISTRY[type_name] = client_class


def supported_provider_types() -> list[str]:
    """Return all registered provider type names."""
    return sorted(_CLIENT_REGISTRY.keys())


def create_provider_client(provider_name: str, provider_config: dict[str, Any]) -> ProviderClient:
    """Instantiate the correct provider client from a config dict.

    The ``type`` key in *provider_config* selects the client class.
    Defaults to ``"openai_compatible"`` when the key is absent.

    Raises ``ValueError`` for unregistered provider types.
    """
    provider_type = provider_config.get("type", "openai_compatible")
    client_class = _CLIENT_REGISTRY.get(provider_type)
    if client_class is None:
        raise ValueError(f"Unsupported provider type for {provider_name}: {provider_type}")
    return client_class(provider_name, provider_config)
