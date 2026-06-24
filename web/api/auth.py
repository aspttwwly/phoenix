"""API key authentication for Phoenix Web.

Set the ``PHOENIX_API_KEY`` environment variable to enable authentication.
If not set, all requests are allowed (development mode).
"""

from __future__ import annotations

import os

from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_security = HTTPBearer(auto_error=False)


def _expected_key() -> str:
    return os.environ.get("PHOENIX_API_KEY", "").strip()


async def verify_api_key(
    credentials: HTTPAuthorizationCredentials | None = Security(_security),
) -> str | None:
    """Verify the API key from the Authorization header.

    Returns the key string on success.  When ``PHOENIX_API_KEY`` is not set,
    authentication is disabled and this always succeeds.

    Raises ``HTTPException(401)`` when a key is configured but the request
    does not provide a matching one.
    """
    expected = _expected_key()
    if not expected:
        # Dev mode — no authentication required
        return None
    if credentials is None or credentials.credentials != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    return credentials.credentials
