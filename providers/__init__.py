"""Phoenix provider abstraction layer.

All AI provider clients implement the ``ProviderClient`` protocol defined in
:mod:`providers.base`.  Use :func:`providers.registry.create_provider_client`
to instantiate the correct client from a provider config dict.
"""

from __future__ import annotations

try:
    from .base import ProviderClient
    from .registry import create_provider_client
except ImportError:  # pragma: no cover - supports running as script
    from providers.base import ProviderClient  # type: ignore[no-redef]
    from providers.registry import create_provider_client  # type: ignore[no-redef]

__all__ = ["ProviderClient", "create_provider_client"]
