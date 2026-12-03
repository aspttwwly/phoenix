import os
import unittest
from importlib.util import find_spec
from typing import Annotated
from unittest.mock import patch

WEB_AVAILABLE = find_spec("fastapi") is not None and find_spec("httpx") is not None
if WEB_AVAILABLE:
    from fastapi import Depends, FastAPI, Request, Response
    from fastapi.testclient import TestClient

    from web.api import collaboration_auth as auth


@unittest.skipUnless(WEB_AVAILABLE, "optional FastAPI/httpx dependencies are not installed")
class CollaborationAuthTests(unittest.TestCase):
    def setUp(self):
        self.key_patch = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)
        with auth._session_lock:
            auth._csrf_sessions.clear()
        self.app = FastAPI()

        @self.app.get("/api/collaboration/session")
        async def session(
            request: Request,
            response: Response,
            principal: Annotated[auth.CollaborationPrincipal, Depends(auth.get_collaboration_owner)],
        ):
            return auth.collaboration_session(request, response, principal)

        @self.app.post("/api/collaboration/change")
        async def change(principal: Annotated[auth.CollaborationPrincipal, Depends(auth.require_collaboration_write)]):
            return {"actor": principal.actor, "auth_mode": principal.auth_mode}

        self.client = self._client()

    def _client(self, *, peer="127.0.0.1", base_url="http://127.0.0.1:8000"):
        client = TestClient(self.app, base_url=base_url, client=(peer, 50000))
        self.addCleanup(client.close)
        return client

    def _session(self, client=None, headers=None):
        response = (client or self.client).get("/api/collaboration/session", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def test_local_owner_session_and_csrf_protected_write(self):
        session = self._session()
        token = session.json()["csrf_token"]
        self.assertEqual(session.json()["actor_id"], "local_owner")
        self.assertEqual(session.json()["auth_mode"], "loopback_owner")
        self.assertEqual(session.headers["cache-control"], "no-store")
        cookie = session.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertNotIn(token, session.headers["set-cookie"])

        response = self.client.post("/api/collaboration/change", headers={"X-Phoenix-CSRF": token})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"actor": "local_owner", "auth_mode": "loopback_owner"})
        self.assertNotIn(token, response.text)

    def test_header_without_matching_cookie_and_wrong_or_missing_token_are_rejected(self):
        token = self._session().json()["csrf_token"]
        other = self._client()
        cases = (
            self.client.post("/api/collaboration/change"),
            self.client.post("/api/collaboration/change", headers={"X-Phoenix-CSRF": "wrong"}),
            other.post("/api/collaboration/change", headers={"X-Phoenix-CSRF": token}),
        )
        for response in cases:
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["detail"]["code"], "csrf_invalid")

    def test_cross_origin_and_null_origin_are_rejected_even_with_csrf(self):
        token = self._session().json()["csrf_token"]
        for origin in ("http://evil.example", "null", "http://127.0.0.1:5173", "http://127.0.0.1:8000/path"):
            with self.subTest(origin=origin):
                response = self.client.get("/api/collaboration/session", headers={"Origin": origin})
                self.assertEqual(response.status_code, 403)
                response = self.client.post(
                    "/api/collaboration/change", headers={"Origin": origin, "X-Phoenix-CSRF": token}
                )
                self.assertEqual(response.status_code, 403)
        response = self.client.post(
            "/api/collaboration/change",
            headers={"Origin": "http://127.0.0.1:8000", "X-Phoenix-CSRF": token},
        )
        self.assertEqual(response.status_code, 200)

    def test_no_key_rejects_remote_peer_and_non_loopback_host(self):
        remote = self._client(peer="192.0.2.10")
        response = remote.get("/api/collaboration/session", headers={"X-Forwarded-For": "127.0.0.1"})
        self.assertEqual(response.status_code, 403)
        rebound = self._client(base_url="http://untrusted.example:8000")
        self.assertEqual(rebound.get("/api/collaboration/session").status_code, 403)

    def test_configured_key_is_required_even_for_loopback(self):
        os.environ["PHOENIX_API_KEY"] = "fixture-owner-key"
        self.assertEqual(self.client.get("/api/collaboration/session").status_code, 401)
        self.assertEqual(
            self.client.get("/api/collaboration/session", headers={"Authorization": "Bearer incorrect"}).status_code,
            401,
        )
        authorization = {"Authorization": "Bearer fixture-owner-key"}
        session = self._session(headers=authorization)
        self.assertEqual(session.json()["auth_mode"], "api_key")
        headers = {**authorization, "X-Phoenix-CSRF": session.json()["csrf_token"]}
        self.assertEqual(self.client.post("/api/collaboration/change", headers=headers).status_code, 200)
        headers.pop("Authorization")
        self.assertEqual(self.client.post("/api/collaboration/change", headers=headers).status_code, 401)

    def test_valid_key_maps_remote_caller_to_fixed_owner(self):
        os.environ["PHOENIX_API_KEY"] = "fixture-owner-key"
        remote = self._client(peer="192.0.2.10", base_url="http://phoenix.example:8000")
        authorization = {"Authorization": "Bearer fixture-owner-key"}
        session = self._session(client=remote, headers=authorization)
        self.assertEqual(session.json()["actor_id"], "local_owner")
        response = remote.post(
            "/api/collaboration/change", headers={**authorization, "X-Phoenix-CSRF": session.json()["csrf_token"]}
        )
        self.assertEqual(response.status_code, 200)

    def test_auth_mode_change_and_expired_session_need_new_csrf_session(self):
        old_token = self._session().json()["csrf_token"]
        os.environ["PHOENIX_API_KEY"] = "fixture-owner-key"
        authorization = {"Authorization": "Bearer fixture-owner-key"}
        response = self.client.post(
            "/api/collaboration/change", headers={**authorization, "X-Phoenix-CSRF": old_token}
        )
        self.assertEqual(response.status_code, 403)
        new_token = self._session(headers=authorization).json()["csrf_token"]
        now = auth.time.monotonic()
        with patch.object(auth.time, "monotonic", return_value=now + auth._SESSION_TTL + 1):
            response = self.client.post(
                "/api/collaboration/change", headers={**authorization, "X-Phoenix-CSRF": new_token}
            )
        self.assertEqual(response.status_code, 403)
