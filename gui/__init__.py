"""Phoenix GUI package.

Import ``CommitteeApp`` and ``main`` from here to launch the application.
"""

from __future__ import annotations

try:
    from .app import CommitteeApp, main
except ImportError:  # pragma: no cover
    from gui.app import CommitteeApp, main  # type: ignore[no-redef]

__all__ = ["CommitteeApp", "main"]
