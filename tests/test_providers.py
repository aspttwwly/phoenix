"""Tests for the providers/ abstraction layer."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from providers.anthropic_client import AnthropicClient
from providers.base import ProviderClient
from providers.gemini_client import GeminiClient
from providers.ollama_native import OllamaNativeClient
from providers.openai_compatible import OpenAICompatibleClient
from providers.registry import (
    create_provider_client,
    register_provider_type,
    supported_provider_types,
)


class ProviderProtocolTests(unittest.TestCase):
    def test_openai_client_satisfies_protocol(self):
        client = OpenAICompatibleClient("test", {"base_url": "http://localhost:11434/v1"})
        self.assertIsInstance(client, ProviderClient)

    def test_ollama_client_satisfies_protocol(self):
        client = OllamaNativeClient("test", {"base_url": "http://localhost:11434/v1"})
        self.assertIsInstance(client, ProviderClient)

    def test_anthropic_client_satisfies_protocol(self):
        client = AnthropicClient("test", {"api_key": "sk-test"})
        self.assertIsInstance(client, ProviderClient)

    def test_gemini_client_satisfies_protocol(self):
        client = GeminiClient("test", {"api_key": "test-key"})
        self.assertIsInstance(client, ProviderClient)


class RegistryTests(unittest.TestCase):
    def test_create_openai_compatible_client(self):
        client = create_provider_client("my_provider", {"type": "openai_compatible", "base_url": "http://x/v1"})
        self.assertIsInstance(client, OpenAICompatibleClient)

    def test_create_ollama_client(self):
        client = create_provider_client("my_ollama", {"type": "ollama", "base_url": "http://localhost:11434/v1"})
        self.assertIsInstance(client, OllamaNativeClient)

    def test_create_anthropic_client(self):
        client = create_provider_client("my_anthropic", {"type": "anthropic", "api_key": "sk-test"})
        self.assertIsInstance(client, AnthropicClient)

    def test_create_gemini_client(self):
        client = create_provider_client("my_gemini", {"type": "gemini", "api_key": "test-key"})
        self.assertIsInstance(client, GeminiClient)

    def test_default_type_is_openai_compatible(self):
        client = create_provider_client("default", {"base_url": "http://x/v1"})
        self.assertIsInstance(client, OpenAICompatibleClient)

    def test_unknown_type_raises_value_error(self):
        with self.assertRaises(ValueError) as ctx:
            create_provider_client("bad", {"type": "nonexistent_provider"})
        self.assertIn("nonexistent_provider", str(ctx.exception))

    def test_supported_types_includes_builtins(self):
        types = supported_provider_types()
        for expected in ("openai_compatible", "ollama", "anthropic", "gemini"):
            self.assertIn(expected, types)

    def test_register_custom_provider_type(self):
        class CustomClient(OpenAICompatibleClient):
            pass

        register_provider_type("custom_test", CustomClient)
        self.assertIn("custom_test", supported_provider_types())
        client = create_provider_client("c", {"type": "custom_test", "base_url": "http://x"})
        self.assertIsInstance(client, CustomClient)


class OpenAICompatibleResponseParsingTests(unittest.TestCase):
    def test_parse_normal_content(self):
        data = {"choices": [{"message": {"content": "Hello world"}}]}
        self.assertEqual(OpenAICompatibleClient._parse_chat_response(data), "Hello world")

    def test_parse_deepseek_reasoning_fallback(self):
        data = {"choices": [{"message": {"content": "", "reasoning": "I think..."}}]}
        self.assertEqual(OpenAICompatibleClient._parse_chat_response(data), "I think...")

    def test_parse_empty_choices_returns_json(self):
        data = {"id": "test", "choices": []}
        result = OpenAICompatibleClient._parse_chat_response(data)
        self.assertIn("test", result)

    def test_parse_reasoning_content_fallback(self):
        data = {"choices": [{"message": {"content": None, "reasoning_content": "Deep thought"}}]}
        self.assertEqual(OpenAICompatibleClient._parse_chat_response(data), "Deep thought")


class OllamaNativeResponseParsingTests(unittest.TestCase):
    def test_parse_message_content(self):
        data = {"message": {"content": "Ollama says hi"}}
        self.assertEqual(OllamaNativeClient._parse_ollama_response(data), "Ollama says hi")

    def test_parse_thinking_fallback(self):
        data = {"message": {"content": "", "thinking": "Let me think..."}}
        self.assertEqual(OllamaNativeClient._parse_ollama_response(data), "Let me think...")

    def test_parse_response_field_fallback(self):
        data = {"response": "Direct response"}
        self.assertEqual(OllamaNativeClient._parse_ollama_response(data), "Direct response")

    def test_split_extra_body_options(self):
        client = OllamaNativeClient("test", {"base_url": "http://localhost:11434/v1"})
        options, extra = client._split_ollama_extra_body({"num_ctx": 4096, "keep_alive": "5m", "options": {"seed": 42}})
        self.assertEqual(options["num_ctx"], 4096)
        self.assertEqual(options["seed"], 42)
        self.assertEqual(extra["keep_alive"], "5m")

    def test_split_extra_body_none(self):
        client = OllamaNativeClient("test", {"base_url": "http://localhost:11434/v1"})
        options, extra = client._split_ollama_extra_body(None)
        self.assertEqual(options, {})
        self.assertEqual(extra, {})

    def test_ollama_base_strips_v1(self):
        client = OllamaNativeClient("test", {"base_url": "http://localhost:11434/v1"})
        self.assertEqual(client._ollama_base(), "http://localhost:11434")

    def test_ollama_chat_url(self):
        client = OllamaNativeClient("test", {"base_url": "http://localhost:11434/v1"})
        self.assertEqual(client._ollama_chat_url(), "http://localhost:11434/api/chat")


class AnthropicMessageConversionTests(unittest.TestCase):
    def test_system_role_extracted(self):
        messages = [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Hello"},
        ]
        system, converted = AnthropicClient._convert_messages(messages)
        self.assertEqual(system, "You are helpful.")
        self.assertEqual(len(converted), 1)
        self.assertEqual(converted[0]["role"], "user")

    def test_parse_text_content(self):
        data = {"content": [{"type": "text", "text": "Claude says hello"}]}
        self.assertEqual(AnthropicClient._parse_response(data), "Claude says hello")

    def test_parse_thinking_block(self):
        data = {"content": [{"type": "thinking", "thinking": "Let me reason..."}, {"type": "text", "text": ""}]}
        result = AnthropicClient._parse_response(data)
        # Empty text should be skipped, thinking should be returned
        self.assertEqual(result, "Let me reason...")

    def test_image_url_conversion(self):
        url = "data:image/jpeg;base64,/9j/4AAQ"
        result = AnthropicClient._convert_image_url_to_anthropic(url)
        self.assertIsNotNone(result)
        self.assertEqual(result["type"], "image")
        self.assertEqual(result["source"]["type"], "base64")
        self.assertEqual(result["source"]["media_type"], "image/jpeg")


class GeminiMessageConversionTests(unittest.TestCase):
    def test_system_role_extracted(self):
        messages = [
            {"role": "system", "content": "Be concise."},
            {"role": "user", "content": "Hi"},
        ]
        system, contents = GeminiClient._convert_messages(messages)
        self.assertEqual(system, "Be concise.")
        self.assertEqual(len(contents), 1)
        self.assertEqual(contents[0]["role"], "user")

    def test_assistant_maps_to_model(self):
        messages = [{"role": "assistant", "content": "I am the model."}]
        _, contents = GeminiClient._convert_messages(messages)
        self.assertEqual(contents[0]["role"], "model")

    def test_parse_candidate_text(self):
        data = {"candidates": [{"content": {"parts": [{"text": "Gemini response"}]}}]}
        self.assertEqual(GeminiClient._parse_response(data), "Gemini response")

    def test_parse_empty_candidates(self):
        data = {"error": "something"}
        result = GeminiClient._parse_response(data)
        self.assertIn("something", result)


class APIKeyResolutionTests(unittest.TestCase):
    def test_explicit_key_wins(self):
        client = OpenAICompatibleClient("t", {"api_key": "explicit", "api_key_env": "NONEXISTENT_VAR_12345"})
        self.assertEqual(client._api_key(), "explicit")

    def test_env_key_fallback(self):
        with patch.dict("os.environ", {"TEST_PHOENIX_KEY": "env-value"}):
            client = OpenAICompatibleClient("t", {"api_key_env": "TEST_PHOENIX_KEY"})
            self.assertEqual(client._api_key(), "env-value")

    def test_empty_when_no_key(self):
        client = OpenAICompatibleClient("t", {})
        self.assertEqual(client._api_key(), "")

    def test_anthropic_env_key(self):
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-ant-test"}):
            client = AnthropicClient("t", {"api_key_env": "ANTHROPIC_API_KEY"})
            self.assertEqual(client._api_key(), "sk-ant-test")

    def test_gemini_env_key(self):
        with patch.dict("os.environ", {"GEMINI_API_KEY": "gem-test"}):
            client = GeminiClient("t", {"api_key_env": "GEMINI_API_KEY"})
            self.assertEqual(client._api_key(), "gem-test")


if __name__ == "__main__":
    unittest.main()
