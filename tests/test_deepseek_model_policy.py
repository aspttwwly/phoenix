import json
import unittest
from unittest.mock import patch

from deepseek_model_policy import (
    DEEPSEEK_FLASH_MODEL_ID,
    assert_deepseek_model_allowed,
    deepseek_model_block_reason,
)
from providers.anthropic_client import AnthropicClient


class DeepSeekModelPolicyTests(unittest.TestCase):
    def test_current_exact_flash_id_is_not_silently_rewritten_or_guessed(self):
        self.assertEqual(DEEPSEEK_FLASH_MODEL_ID, "deepseek-flash")
        self.assertIsNone(
            assert_deepseek_model_allowed(
                DEEPSEEK_FLASH_MODEL_ID, provider_name="deepseek_main", base_url="https://api.deepseek.com/v1"
            )
        )

    def test_old_frozen_pro_ids_and_aliases_are_blocked_at_remote_dispatch(self):
        for model in (
            "deepseek-pro",
            "deepseek-v4-pro",
            "deepseek-v4.1-pro",
            "deepseek_v4_pro_remote",
            "DeepSeekV4Pro",
            "DeepSeekPro",
            "deepseek-ai/DeepSeek-V4-Pro:latest",
            "deepseek/deepseek-pro",
            "pro",
            "v4.1-pro",
        ):
            with self.subTest(model=model):
                with self.assertRaises(ValueError):
                    assert_deepseek_model_allowed(
                        model, provider_name="deepseek_main", base_url="https://api.deepseek.com"
                    )

    def test_generic_compatible_or_qwen_route_does_not_bypass_remote_pro_policy(self):
        for provider, endpoint in (
            ("openai_compatible", "https://api.deepseek.com/v1"),
            ("openai", "https://gateway.example/v1"),
            ("qwen_code", "https://api.deepseek.com"),
            ("deepseek_main", "http://127.0.0.1:43123/v1"),
            ("openai_compatible", "http://127.0.0.1:43123/v1"),
            ("openai", "http://localhost:43123/v1"),
            ("openai", "http://[::1]:43123/v1"),
        ):
            self.assertIsNotNone(
                deepseek_model_block_reason("deepseek-v4-pro", provider_name=provider, base_url=endpoint)
            )

    def test_unrelated_pro_models_prover_and_actual_local_ollama_are_unaffected(self):
        for model, provider, endpoint in (
            ("qwen3.8-max", "openai", "https://qwen.example/v1"),
            ("gpt-6-pro", "openai", "https://api.openai.com/v1"),
            ("deepseek-prover-v2", "external", "https://gateway.example/v1"),
            # The retired reasoner alias previously pointed to Flash thinking,
            # not Pro. This narrow policy does not assert it is still available.
            ("deepseek-reasoner", "deepseek_main", "https://api.deepseek.com"),
            ("deepseek-v4-pro", "ollama_local", "http://127.0.0.1:11434"),
            ("deepseek-v4-pro:latest", "ollama_local", "http://[::1]:11434/v1"),
            ("deepseek-v4-pro", "ollama_local", ""),
            ("pro", "unrelated_provider", "https://gateway.example/v1"),
        ):
            self.assertIsNone(deepseek_model_block_reason(model, provider_name=provider, base_url=endpoint))

    def test_bailian_token_plan_allows_deepseek_v4_pro_while_official_deepseek_remains_blocked(self):
        for model in ("deepseek-v4-pro", "deepseek-v4-pro-0813"):
            with self.subTest(model=model):
                self.assertIsNone(
                    deepseek_model_block_reason(
                        model,
                        provider_name="bailian_token_plan",
                        base_url="https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                    )
                )
                self.assertIsNone(
                    deepseek_model_block_reason(
                        model,
                        provider_name="openai",
                        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
                    )
                )
                self.assertIsNotNone(
                    deepseek_model_block_reason(
                        model,
                        provider_name="deepseek_main",
                        base_url="https://api.deepseek.com",
                    )
                )

    def test_remote_deepseek_endpoint_cannot_be_exempted_by_a_local_provider_label(self):
        with self.assertRaises(ValueError):
            assert_deepseek_model_allowed(
                "deepseek-v4-pro", provider_name="ollama_local", base_url="https://api.deepseek.com"
            )
        with self.assertRaises(ValueError):
            assert_deepseek_model_allowed(
                "deepseek-pro", provider_name="local", base_url="https://localhost.evil.example/v1"
            )
        with self.assertRaises(ValueError):
            assert_deepseek_model_allowed("deepseek-v4-pro", provider_name="ollama_cloud", base_url="")

    def test_diagnostics_do_not_echo_url_credentials_provider_or_model_values(self):
        secret = "fixture-do-not-display"
        reason = deepseek_model_block_reason(
            "deepseek-pro",
            provider_name="deepseek_" + secret,
            base_url="https://user:" + secret + "@api.deepseek.com/v1?api_key=" + secret,
        )
        self.assertIsNotNone(reason)
        self.assertNotIn(secret, reason)
        self.assertNotIn("api.deepseek.com", reason)

    def test_anthropic_deepseek_pro_is_blocked_before_key_resolution_and_network(self):
        client = AnthropicClient("deepseek_main", {"base_url": "https://api.deepseek.com/anthropic"})
        with (
            patch.object(client, "_api_key") as credentials,
            patch("providers.anthropic_client.urllib.request.urlopen") as network,
        ):
            with self.assertRaises(ValueError):
                client.chat("deepseek-v4-pro", [{"role": "user", "content": "No call expected."}])
            credentials.assert_not_called()
            network.assert_not_called()

    def test_anthropic_final_payload_and_loopback_proxy_cannot_bypass_policy(self):
        client = AnthropicClient("compatible_proxy", {"base_url": "http://127.0.0.1:43123"})
        with (
            patch.object(client, "_api_key") as credentials,
            patch("providers.anthropic_client.urllib.request.urlopen") as network,
        ):
            with self.assertRaises(ValueError):
                client._request("http://127.0.0.1:43123/v1/messages", {"model": "deepseek_v4_pro_remote"})
            credentials.assert_not_called()
            network.assert_not_called()

    def test_anthropic_flash_payload_stays_exact_and_extra_body_does_not_override_model(self):
        class FixtureResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def read(self):
                return json.dumps({"content": [{"type": "text", "text": "fixture response"}], "usage": {}}).encode()

        client = AnthropicClient("deepseek_main", {"base_url": "https://api.deepseek.com/anthropic"})
        with (
            patch.object(client, "_api_key", return_value="fixture-key"),
            patch("providers.anthropic_client.urllib.request.urlopen", return_value=FixtureResponse()) as network,
        ):
            response, _ = client.chat(
                DEEPSEEK_FLASH_MODEL_ID,
                [{"role": "user", "content": "Fixture only."}],
                extra_body={"model": "deepseek-v4-pro"},
            )
            self.assertEqual(response, "fixture response")
            outgoing = network.call_args.args[0]
            self.assertEqual(json.loads(outgoing.data)["model"], DEEPSEEK_FLASH_MODEL_ID)


if __name__ == "__main__":
    unittest.main()
