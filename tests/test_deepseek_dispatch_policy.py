import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from model_committee import CommitteeRunner, ModelCallResult
from providers.openai_compatible import OpenAICompatibleClient
from runners.api import ApiChatRunner
from runners.base import RunnerRequest
from runners.cli import QwenHeadlessRunner, qwen_command
from runners.profiles import _finish, load_profiles

ROOT = Path(__file__).resolve().parents[1]


class DeepSeekDispatchPolicyTests(unittest.TestCase):
    def test_custom_provider_and_connectivity_test_cannot_bypass_pro_policy(self):
        for model, extra in (("deepseek-v4-pro", {}), ("deepseek-flash", {"model": "deepseek-v4-pro"})):
            runner = CommitteeRunner(
                {
                    "providers": {
                        "deepseek_plugin": {"type": "custom_plugin", "base_url": "https://api.deepseek.com/anthropic"}
                    },
                    "models": {"old": {"provider": "deepseek_plugin", "model": model, "extra_body": extra}},
                }
            )
            invocation = ModelCallResult(
                "old", "deepseek_plugin", model, "debugger", "Debugger", "No dispatch", "", False
            )
            with (
                self.subTest(model=model),
                patch.object(runner, "client_for_provider", side_effect=AssertionError("No client construction")),
            ):
                with self.assertRaisesRegex(ValueError, "deepseek-flash"):
                    runner.test_model("old")
                outcome = runner._execute_invocation(invocation)
                self.assertFalse(outcome.ok)
                self.assertIn("deepseek-flash", outcome.error)

    def test_committee_checks_final_model_before_credentials_or_network(self):
        client = OpenAICompatibleClient("deepseek_main", {"base_url": "https://api.deepseek.com"})
        with (
            patch.object(client, "_api_key", side_effect=AssertionError("Credentials must not be read")),
            patch("urllib.request.urlopen", side_effect=AssertionError("Network must not be opened")),
        ):
            for model, extra in (("deepseek-v4-pro", None), ("deepseek-flash", {"model": "deepseek-v4-pro"})):
                with self.subTest(model=model, extra=extra), self.assertRaisesRegex(ValueError, "deepseek-flash"):
                    client.chat(model, [{"role": "user", "content": "No dispatch"}], extra_body=extra)

    def test_frozen_pro_snapshot_cannot_dispatch_via_api_or_qwen(self):
        profile = {
            "profile_id": "old-pro",
            "runner": "api_chat",
            "provider": "deepseek_main",
            "model": "deepseek-v4-pro",
            "roles": ["implementer"],
            "enabled": True,
            "fingerprint": "old-frozen-fingerprint",
            "base_url": "https://api.deepseek.com",
            "capabilities": {"read_only": "supported"},
        }
        request = RunnerRequest(
            "run", "task", "session", "implementer", profile, None, "Do not dispatch Pro", [], ROOT / "unused"
        )
        with (
            patch("runners.api.resolve_credential", side_effect=AssertionError("No credential access")),
            patch("runners.cli.resolve_credential", side_effect=AssertionError("No credential access")),
        ):
            self.assertEqual(ApiChatRunner(profile, ROOT).run(request, lambda _: None, lambda: False).status, "failed")
            qwen = {**profile, "runner": "qwen_headless"}
            self.assertEqual(
                QwenHeadlessRunner(qwen, ROOT).run(request, lambda _: None, lambda: False).status, "failed"
            )
            with self.assertRaisesRegex(ValueError, "deepseek-flash"):
                qwen_command(qwen, request)

    def test_profile_loader_builds_explicit_flash_bridge_and_disables_old_pro(self):
        parent = ROOT / ".model_committee_backups" / "deepseek_flash_verification" / "tmp"
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent) as directory:
            source = Path(directory)
            (source / "committee_config.json").write_text(
                json.dumps(
                    {
                        "providers": {
                            "deepseek_fixture": {"type": "openai_compatible", "base_url": "https://api.deepseek.com"}
                        },
                        "models": {
                            "deepseek_flash_remote": {"provider": "deepseek_fixture", "model": "deepseek-flash"}
                        },
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch("runners.profiles.resolve_credential", return_value="fixture-only"),
                patch("runners.profiles._runtime_paths", return_value=(None, "fixture-node", "fixture-qwen")),
            ):
                profiles = load_profiles(source)
                api = next(item for item in profiles if item["profile_id"] == "api-deepseek_flash_remote")
                bridge = next(item for item in profiles if item["profile_id"] == "qwen-deepseek-flash-committee")
                self.assertEqual(api["model"], "deepseek-flash")
                self.assertTrue(api["enabled"])
                self.assertEqual(bridge["model"], "deepseek-flash")
                self.assertIn("1017", bridge["label"])
                self.assertFalse(bridge["enabled"])  # Requires a new model-specific native permission proof.
                old = _finish(
                    {
                        "profile_id": "old-pro",
                        "runner": "api_chat",
                        "model": "deepseek-v4-pro",
                        "provider": "deepseek_fixture",
                        "roles": ["implementer"],
                        "base_url": "https://api.deepseek.com",
                    },
                    source,
                )
                self.assertFalse(old["enabled"])
                self.assertTrue(any("禁止" in reason for reason in old["blocked_reasons"]))


if __name__ == "__main__":
    unittest.main()
