"""Single-owner authentication and browser CSRF protection for collaboration.

The local-owner mode trusts one operator on the loopback host; it does not
identify the operating-system account behind an individual browser request.
CSRF sessions are process-local transport protection, never approval identity.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer = HTTPBearer(auto_error=False)
_COOKIE_NAME = "phoenix_collaboration_session"
_COOKIE_PATH = "/api/collaboration"
_SESSION_TTL = 8 * 60 * 60
_MAX_SESSIONS = 1024
_session_lock = threading.Lock()
_csrf_sessions: dict[str, tuple[str, str, float]] = {}


@dataclass(frozen=True)
class CollaborationPrincipal:
    actor: str = "local_owner"
    auth_mode: str = "loopback_owner"


def _denied(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _loopback_peer(request: Request) -> bool:
    try:
        address = ipaddress.ip_address(request.client.host) if request.client else None
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return bool(address and address.is_loopback)


def _loopback_host(request: Request) -> bool:
    try:
        host = request.url.hostname
        _ = request.url.port
        return host in {"localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        return True  # Non-browser clients must still obtain and submit CSRF credentials.
    try:
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            return False
        default_port = 443 if parsed.scheme == "https" else 80
        request_default_port = 443 if request.url.scheme == "https" else 80
        return (parsed.scheme, parsed.hostname, parsed.port or default_port) == (
            request.url.scheme,
            request.url.hostname,
            request.url.port or request_default_port,
        )
    except ValueError:
        return False


async def get_collaboration_owner(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
) -> CollaborationPrincipal:
    expected = os.environ.get("PHOENIX_API_KEY", "").strip()
    if expected:
        supplied = credentials.credentials if credentials is not None else ""
        if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            raise _denied(401, "authentication_required", "A valid configured owner API key is required.")
        principal = CollaborationPrincipal(auth_mode="api_key")
    else:
        if not _loopback_peer(request) or not _loopback_host(request):
            raise _denied(403, "local_owner_only", "Without an API key, collaboration is restricted to loopback.")
        principal = CollaborationPrincipal()
    if not _same_origin(request):
        raise _denied(403, "origin_rejected", "Collaboration browser requests must use the same origin.")
    return principal


def collaboration_session(
    request: Request, response: Response, principal: CollaborationPrincipal
) -> dict[str, str | bool]:
    """Issue a bounded, expiring CSRF session without persisting credentials."""
    now = time.monotonic()
    session_id = request.cookies.get(_COOKIE_NAME, "")
    with _session_lock:
        expired = [key for key, (_, _, expiry) in _csrf_sessions.items() if expiry <= now]
        for key in expired:
            del _csrf_sessions[key]
        entry = _csrf_sessions.get(session_id)
        if entry is None or entry[1] != principal.auth_mode:
            if len(_csrf_sessions) >= _MAX_SESSIONS:
                oldest = min(_csrf_sessions, key=lambda key: _csrf_sessions[key][2])
                del _csrf_sessions[oldest]
            session_id = secrets.token_urlsafe(32)
            token = secrets.token_urlsafe(32)
            _csrf_sessions[session_id] = (token, principal.auth_mode, now + _SESSION_TTL)
        else:
            token = entry[0]
    response.set_cookie(
        _COOKIE_NAME,
        session_id,
        max_age=_SESSION_TTL,
        path=_COOKIE_PATH,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "actor_id": principal.actor,
        "auth_mode": principal.auth_mode,
        "csrf_token": token,
        "execution_available": False,
    }


async def require_collaboration_write(
    request: Request,
    principal: CollaborationPrincipal = Security(get_collaboration_owner),
) -> CollaborationPrincipal:
    session_id = request.cookies.get(_COOKIE_NAME, "")
    token = request.headers.get("x-phoenix-csrf", "")
    with _session_lock:
        entry = _csrf_sessions.get(session_id)
    if (
        entry is None
        or entry[1] != principal.auth_mode
        or entry[2] <= time.monotonic()
        or not token
        or not hmac.compare_digest(token.encode("utf-8"), entry[0].encode("utf-8"))
    ):
        raise _denied(403, "csrf_invalid", "Refresh the collaboration session before submitting this change.")
    return principal
