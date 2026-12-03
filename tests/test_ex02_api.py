"""Owned-loopback SSE proves frozen request options; never call a real API."""

import copy
import json
import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from runners.api import ApiChatRunner, _request_options
from runners.base import RunnerRequest
from runners.probes import FIXTURE_KEY, FixtureServer
from runners.profiles import _finish, load_profiles, public_profile

ROOT = Path(__file__).resolve().parents[1]
MISSING = object()


class Ex02ApiTests(unittest.TestCase):
    def test_ex02_route_has_distinct_option_bound_identity_and_preserves_legacy(self):
        config = self.root / "committee_config.json"
        config.write_text(json.dumps({"providers": {"owned": {"type": "openai_compatible", "base_url": "https://api.deepseek.com"}},
                                      "models": {"deepseek_flash_remote": {"provider": "owned", "model": "deepseek-flash"}}}), encoding="utf-8")
        before = config.read_bytes()
        with patch("runners.profiles.resolve_credential", return_value="owned-fixture"), \
                patch("runners.profiles._runtime_paths", return_value=(None, None, None)), \
                patch.dict(os.environ, {"CODEX_HOME": str(self.root / "native"), "QWEN_HOME": str(self.root / "qwen")}):
            profiles = {item["profile_id"]: item for item in load_profiles(self.root)}
            legacy, limited = profiles["api-deepseek_flash_remote"], profiles["api-deepseek_flash_remote-ex02"]
            self.assertNotIn("request_options", legacy)
            self.assertEqual(limited["model"], legacy["model"])
            self.assertEqual(limited["credential_ref"], legacy["credential_ref"])
            self.assertNotEqual(limited["fingerprint"], legacy["fingerprint"])
            self.assertEqual(public_profile(limited)["request_options"],
                             {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768})
            self.assertIn("low", limited["label"])
            self.assertIn("32768", limited["label"])
            self.assertEqual({key for key, item in profiles.items() if item["runner"] == "api_chat"},
                             {"api-deepseek_flash_remote", "api-deepseek_flash_remote-ex02", "api-deepseek_flash_remote-ex03"})
            ex03 = profiles["api-deepseek_flash_remote-ex03"]
            self.assertEqual(ex03["model"], "deepseek-flash")
            self.assertEqual(ex03["request_options"], limited["request_options"])
            self.assertEqual(ex03["credential_ref"], legacy["credential_ref"])
            self.assertIn("EX03", ex03["label"])
            historical = copy.deepcopy(limited)
            historical["label"] = "DeepSeek Flash 1017 · EX02 受控实施（无思考，最多16384 tokens）"
            historical["request_options"] = {"thinking": {"type": "disabled"}, "max_tokens": 16384}
            snapshot = copy.deepcopy(historical)
            self.assertNotEqual(_finish(copy.deepcopy(historical), self.root)["fingerprint"], limited["fingerprint"])
            self.assertEqual(historical, snapshot)
            previous_low = copy.deepcopy(limited)
            previous_low["label"] = "DeepSeek Flash 1017 · EX02 受控实施（思考low，最多16384 tokens）"
            previous_low["request_options"]["max_tokens"] = 16384
            previous_snapshot = copy.deepcopy(previous_low)
            self.assertNotEqual(_finish(copy.deepcopy(previous_low), self.root)["fingerprint"], limited["fingerprint"])
            self.assertEqual(previous_low, previous_snapshot)
            changed = copy.deepcopy(limited)
            changed["request_options"]["max_tokens"] = 8192
            self.assertNotEqual(_finish(changed, self.root)["fingerprint"], limited["fingerprint"])
            self.assertEqual(_finish(copy.deepcopy(legacy), self.root)["fingerprint"], legacy["fingerprint"])
        self.assertEqual(config.read_bytes(), before)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix=".ex02a_", dir=ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def profile(self, options=MISSING):
        result = {"profile_id": "owned-ex02", "runner": "api_chat", "model": "deepseek-flash",
                  "provider": "owned-fixture", "roles": ["implementer"], "enabled": True,
                  "base_url": "http://127.0.0.1:1/v1", "fingerprint": "f" * 64,
                  "capabilities": {"read_only": "supported"},
                  "credential_ref": {"kind": "environment", "name": "PHOENIX_EX02_API_FIXTURE_KEY"}}
        if options is not MISSING:
            result["request_options"] = copy.deepcopy(options)
        return result

    def request(self, profile):
        return RunnerRequest("owned-run", "owned-task", "owned-session", "implementer", profile, None,
                             "Offline fixture only", [{"role": "system", "content": "Owned local fixture"},
                                                      {"role": "user", "content": "Offline fixture only"}],
                             self.root / "collaboration_data/agent_workspaces/owned-session",
                             timeout_seconds=5, max_output_bytes=1024)

    def run_owned(self, options=MISSING, *, tool_attempt=False):
        outgoing = []
        original_build = urllib.request.build_opener

        def capture_opener(*handlers):
            opener = original_build(*handlers)
            original_open = opener.open

            def capture(request, timeout):
                outgoing.append(json.loads(request.data.decode("utf-8")))
                return original_open(request, timeout=timeout)
            opener.open = capture
            return opener

        with FixtureServer("deepseek-flash", tool_attempt=tool_attempt, canary=self.root / "never-created") as server, \
                patch.dict(os.environ, {"PHOENIX_EX02_API_FIXTURE_KEY": FIXTURE_KEY}), \
                patch("runners.api.urllib.request.build_opener", side_effect=capture_opener):
            profile = self.profile(options)
            profile["base_url"] = server.url
            before = copy.deepcopy(profile)
            request = self.request(profile)
            events = []
            result = ApiChatRunner(profile, self.root).run(request, events.append, lambda: False)
            self.assertEqual(profile, before)
            self.assertEqual(len(server.observations), 1)
            self.assertTrue(server.observations[0]["credential_is_fixture"])
            self.assertEqual(server.observations[0]["tools"], [])
        self.assertFalse((self.root / "never-created").exists())
        self.assertNotIn(FIXTURE_KEY, str(result))
        self.assertEqual(len(outgoing), 1)
        return result, outgoing[0], request

    def test_enabled_low_thinking_and_explicit_generation_cap_reach_owned_sse(self):
        options = {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768}
        result, body, request = self.run_owned(options)
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(body, {"model": "deepseek-flash", "messages": request.messages, "stream": True,
                                "stream_options": {"include_usage": True}, **options})
        self.assertEqual(result.actual_model, "deepseek-flash")
        self.assertEqual(result.usage["total_tokens"], 2)
        self.assertEqual(request.timeout_seconds, 5)
        self.assertEqual(request.max_output_bytes, 1024)

    def test_legacy_profile_without_options_has_the_exact_original_body(self):
        result, body, request = self.run_owned()
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(body, {"model": "deepseek-flash", "messages": request.messages, "stream": True,
                                "stream_options": {"include_usage": True}})
        self.assertNotIn("thinking", body)
        self.assertNotIn("max_tokens", body)
        self.assertNotIn("reasoning_effort", body)

    def test_enabled_low_effort_none_and_upper_token_boundary_are_permitted(self):
        for options in ({"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768},
                        {"thinking": {"type": "disabled"}, "reasoning_effort": "none", "max_tokens": 1}):
            with self.subTest(options=options):
                result, body, _ = self.run_owned(options)
                self.assertEqual(result.status, "completed", result.error)
                for name, value in options.items():
                    self.assertEqual(body[name], value)
                self.assertNotIn("tools", body)

    def test_options_are_copied_and_accept_only_the_four_documented_effort_values(self):
        original = {"thinking": {"type": "enabled"}, "max_tokens": 123}
        selected = _request_options({"request_options": original})
        original["thinking"]["type"] = "disabled"
        original["max_tokens"] = 321
        self.assertEqual(selected, {"thinking": {"type": "enabled"}, "max_tokens": 123})
        for effort in ("none", "low", "high", "max"):
            self.assertEqual(_request_options({"request_options": {"reasoning_effort": effort}}), {"reasoning_effort": effort})

    def test_all_invalid_options_fail_before_endpoint_credentials_or_network(self):
        invalid = [None, True, [], "disabled", {"temperature": 0}, {"tools": []}, {"tool_choice": "auto"},
                   {"model": "other"}, {"messages": []}, {"stream": False}, {"stream_options": {}},
                   {"thinking": True}, {"thinking": "disabled"}, {"thinking": {}}, {"thinking": {"type": True}},
                   {"thinking": {"type": "auto"}}, {"thinking": {"type": "disabled", "tools": []}},
                   {"reasoning_effort": True}, {"reasoning_effort": None}, {"reasoning_effort": []},
                   {"reasoning_effort": "medium"}, {"max_tokens": True}, {"max_tokens": False},
                   {"max_tokens": 0}, {"max_tokens": -1}, {"max_tokens": 32769}, {"max_tokens": 1.0},
                   {"max_tokens": "16384"}, {"max_tokens": None}]
        invalid.extend({"thinking": {"type": "disabled"}, "reasoning_effort": effort} for effort in ("low", "high", "max"))
        for options in invalid:
            with self.subTest(options=options), patch("runners.api.safe_endpoint") as endpoint, \
                    patch("runners.api.resolve_credential") as credential, \
                    patch("runners.api.urllib.request.build_opener") as network:
                profile = self.profile(options)
                events = []
                result = ApiChatRunner(profile, self.root).run(self.request(profile), events.append, lambda: False)
                self.assertEqual(result.status, "failed")
                self.assertEqual(result.text, "")
                self.assertTrue(result.error)
                self.assertEqual(events, [])
                endpoint.assert_not_called()
                credential.assert_not_called()
                network.assert_not_called()

    def test_server_tool_call_is_still_rejected_with_valid_generation_options(self):
        result, body, _ = self.run_owned({"thinking": {"type": "disabled"}, "max_tokens": 16384}, tool_attempt=True)
        self.assertEqual(result.status, "failed")
        self.assertIn("工具调用", result.error)
        self.assertNotIn("tools", body)

    def test_tool_history_is_still_rejected_before_network(self):
        profile = self.profile({"thinking": {"type": "disabled"}})
        request = self.request(profile)
        request.messages.append({"role": "assistant", "content": "x", "tool_calls": [{"id": "forbidden"}]})
        with patch("runners.api.safe_endpoint", return_value="http://127.0.0.1:1/v1"), \
                patch("runners.api.resolve_credential", return_value=FIXTURE_KEY), \
                patch("runners.api.urllib.request.build_opener") as network:
            result = ApiChatRunner(profile, self.root).run(request, lambda _event: None, lambda: False)
        self.assertEqual(result.status, "failed")
        network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
