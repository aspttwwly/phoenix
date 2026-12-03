"""Offline adapter contracts; no provider account is contacted."""

import dataclasses
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tomllib

from runners.api import ApiChatRunner
from runners.base import RunnerRequest, clean_text, usage_values, validate_request
from runners.cli import CliOutput, codex_command, qwen_command, runtime_environment
from runners.factory import create_runner
from runners.probes import FIXTURE_KEY, FixtureServer
from runners.process import run_process
from runners.profiles import (
    _codex_settings,
    load_profiles,
    permission_subject,
    public_profile,
    resolve_credential,
    safe_endpoint,
)

SOURCE_ROOT = Path(__file__).resolve().parents[1]


class RunnerTests(unittest.TestCase):
    def setUp(self):
        parent = SOURCE_ROOT / ".model_committee_backups" / "p2_runner_tests"
        parent.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.root.relative_to(SOURCE_ROOT.resolve())
        self.profile = {
            "profile_id": "fixture",
            "runner": "api_chat",
            "model": "fixture-model",
            "provider": "fixture",
            "roles": ["planner"],
            "enabled": True,
            "capabilities": {"read_only": "supported"},
            "fingerprint": "fixture-fingerprint",
            "credential_ref": {"kind": "environment", "name": "PHOENIX_RUNNER_TEST_KEY"},
        }

    def request(self, profile=None, **overrides):
        values = dict(
            run_id="run_test",
            task_id="task_test",
            session_id="session_test",
            role="planner",
            profile=profile or self.profile,
            native_session_id=None,
            prompt="Discuss only",
            messages=[{"role": "user", "content": "Discuss only"}],
            work_dir=self.root / "collaboration_data" / "agent_workspaces" / "session_test",
            timeout_seconds=5,
        )
        values.update(overrides)
        return RunnerRequest(**values)

    def test_contract_serializes_unknown_usage_without_filling_zero(self):
        self.assertIsNone(usage_values(None))
        self.assertEqual(
            usage_values({"input_tokens": 0, "output_tokens": 3, "cost": "unknown"}),
            {"input_tokens": 0, "output_tokens": 3},
        )
        self.assertIsNone(usage_values({"input_tokens": True, "output_tokens": -1}))
        self.assertEqual(clean_text("fixture-secret", ("fixture-secret",)), "[REDACTED]")

    def test_workspace_must_be_an_explicit_managed_session_below_source(self):
        self.assertIsNone(validate_request(self.request(), self.root, self.profile))
        self.assertIsNotNone(validate_request(self.request(work_dir=self.root), self.root, self.profile))
        data_root = self.root / "preview"
        request = self.request(
            data_root=data_root, work_dir=data_root / "collaboration_data" / "agent_workspaces" / "session_test"
        )
        self.assertIsNone(validate_request(request, self.root, self.profile))
        self.assertIsNotNone(validate_request(self.request(data_root=self.root.parent), self.root, self.profile))

    def test_unknown_permissions_missing_exact_model_and_wrong_role_are_blocked(self):
        for profile in (
            {**self.profile, "enabled": False},
            {**self.profile, "model": None},
            {**self.profile, "capabilities": {"read_only": "unverified"}},
            {**self.profile, "roles": ["reviewer"]},
        ):
            self.assertIsNotNone(validate_request(self.request(profile), self.root, profile))

    def test_codex_command_is_fixed_read_only_and_explicit_resume_without_prompt_in_argv(self):
        profile = {**self.profile, "runner": "codex_exec", "executable": "fixture-codex.exe"}
        request = self.request(profile, native_session_id="native_session", prompt="$(unsafe); & echo test")
        command = codex_command(profile, request)
        self.assertEqual(command[-2:], ["native_session", "-"])
        self.assertIn("resume", command)
        self.assertIn("--ignore-user-config", command)
        self.assertIn("--ignore-rules", command)
        self.assertIn("read-only", command)
        self.assertIn("features.shell_tool=false", command)
        self.assertIn("features.unbounded_connection_retries=false", command)
        self.assertIn("mcp_servers={}", command)
        self.assertNotIn("--last", command)
        self.assertNotIn(request.prompt, command)
        self.assertNotIn("danger-full-access", command)

    def test_codex_network_policy_uses_native_auth_alias_without_endpoint_or_secret_override(self):
        profile = {
            **self.profile,
            "runner": "codex_exec",
            "executable": "fixture-codex.exe",
            "codex_network_policy": {"respect_system_proxy": True},
        }
        command = codex_command(profile, self.request(profile))
        self.assertIn("features.respect_system_proxy=true", command)
        self.assertIn('model_provider="phoenix_openai_discussion"', command)
        config = next(item for item in command if item.startswith("model_providers.phoenix_openai_discussion="))
        provider = tomllib.loads(config)["model_providers"]["phoenix_openai_discussion"]
        self.assertEqual(
            provider,
            {
                "name": "OpenAI",
                "wire_api": "responses",
                "requires_openai_auth": True,
                "supports_websockets": True,
                "request_max_retries": 0,
                "stream_max_retries": 0,
            },
        )
        fixture = codex_command(profile, self.request(profile), fixture_url="http://127.0.0.1:12345/v1")
        self.assertEqual(
            [item for item in fixture if item.startswith("model_provider=")][-1],
            'model_provider="phoenix_fixture"',
        )
        self.assertIn("model_providers.phoenix_fixture.request_max_retries=0", fixture)
        self.assertIn("model_providers.phoenix_fixture.stream_max_retries=0", fixture)

    def test_codex_settings_only_restore_literal_native_proxy_opt_in(self):
        config = self.root / "config.toml"
        with patch.dict(os.environ, {"CODEX_HOME": str(self.root), "PHOENIX_CODEX_MODEL": "fixed-model"}):
            for value, expected in (("true", True), ("false", False), ('"true"', False)):
                config.write_text(
                    'model="native-model"\n[features]\nrespect_system_proxy=' + value + "\n", encoding="utf-8"
                )
                self.assertEqual(_codex_settings(), ("fixed-model", expected))

    def test_network_policy_changes_only_codex_permission_subject(self):
        native = {**self.profile, "runner": "codex_exec", "codex_network_policy": {"respect_system_proxy": False}}
        self.assertNotEqual(
            permission_subject(native),
            permission_subject({**native, "codex_network_policy": {"respect_system_proxy": True}}),
        )
        for runner in ("qwen_headless", "api_chat"):
            other = {**self.profile, "runner": runner}
            self.assertEqual(
                permission_subject(other),
                permission_subject({**other, "codex_network_policy": {"respect_system_proxy": True}}),
            )

    def test_qwen_safety_flags_remove_tools_without_ignored_core_tools_or_secret_arguments(self):
        profile = {
            **self.profile,
            "runner": "qwen_headless",
            "protocol": "openai",
            "executable": "node.exe",
            "entry": "cli.js",
            "base_url": "https://example.test/v1",
        }
        command = qwen_command(profile, self.request(profile, native_session_id="native_session"))
        for flag in (
            "--bare",
            "--safe-mode",
            "--approval-mode",
            "plan",
            "--chat-recording",
            "--exclude-tools",
            "--max-tool-calls",
        ):
            self.assertIn(flag, command)
        self.assertEqual(command[command.index("--max-tool-calls") + 1], "0")
        self.assertNotIn("--core-tools", command)
        self.assertNotIn("--continue", command)
        self.assertNotIn("--openai-api-key", command)
        self.assertNotIn("--include-partial-messages", command)
        self.assertEqual(command[command.index("--output-format") + 1], "stream-json")
        environment = runtime_environment(profile, self.root, credential=FIXTURE_KEY)
        self.assertEqual(environment["OPENAI_API_KEY"], FIXTURE_KEY)
        self.assertEqual(environment["OPENAI_BASE_URL"], profile["base_url"])
        self.assertNotIn(FIXTURE_KEY, command)

    def test_codex_startup_warning_is_not_a_failed_final_turn(self):
        events = []
        output = CliOutput("codex_exec", events.append)
        for item in (
            {"type": "thread.started", "thread_id": "native_one"},
            {"type": "item.completed", "item": {"type": "error", "message": "Startup warning"}},
            {"type": "item.completed", "item": {"type": "agent_message", "id": "msg1", "text": "Reply"}},
            {"type": "turn.completed", "usage": {"input_tokens": 2, "output_tokens": 1}},
        ):
            self.assertTrue(output.consume(json.dumps(item)))
        self.assertTrue(output.completed)
        self.assertFalse(output.failed_event)
        self.assertEqual(output.text, "Reply")
        self.assertEqual(sum(event["type"] == "run.started" for event in events), 1)

    def test_cli_tool_requests_and_foreign_native_sessions_are_rejected(self):
        self.assertFalse(
            CliOutput("codex_exec", lambda _: None).consume(
                json.dumps({"type": "item.started", "item": {"type": "command_execution"}})
            )
        )
        self.assertFalse(
            CliOutput("qwen_headless", lambda _: None).consume(
                json.dumps({"type": "system", "tools": ["run_shell_command"]})
            )
        )
        output = CliOutput("qwen_headless", lambda _: None, expected_native_id="native_one")
        self.assertFalse(output.consume(json.dumps({"type": "system", "session_id": "native_two"})))

    def test_qwen_partial_full_result_does_not_duplicate_reply_and_unknown_usage_stays_unknown(self):
        output = CliOutput("qwen_headless", lambda _: None, secrets=("fixture-secret",))
        self.assertTrue(
            output.consume(
                json.dumps({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "fixture-"}}})
            )
        )
        self.assertTrue(
            output.consume(
                json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "fixture-secret"}]}})
            )
        )
        self.assertTrue(
            output.consume(json.dumps({"type": "result", "subtype": "success", "result": "fixture-secret"}))
        )
        self.assertEqual(output.text, "[REDACTED]")
        self.assertIsNone(output.usage)

    def test_qwen_full_assistant_and_result_work_without_partial_thinking_frames(self):
        events = []
        output = CliOutput("qwen_headless", events.append, expected_native_id="native_session")
        answer = '{"verdict":"rework","summary":"Correct the delayed signal."}'
        for item in (
            {"type": "system", "session_id": "native_session", "model": "qwen3.8-max", "tools": []},
            {
                "type": "assistant",
                "session_id": "native_session",
                "uuid": "thinking_block",
                "message": {
                    "model": "qwen3.8-max",
                    "content": [{"type": "thinking", "thinking": "internal reasoning is not a reply"}],
                },
            },
            {
                "type": "assistant",
                "session_id": "native_session",
                "uuid": "answer_block",
                "message": {"model": "qwen3.8-max", "content": [{"type": "text", "text": answer}]},
            },
            {
                "type": "result",
                "session_id": "native_session",
                "subtype": "success",
                "is_error": False,
                "result": answer,
                "usage": {"input_tokens": 3, "output_tokens": 4},
            },
        ):
            self.assertTrue(output.consume(json.dumps(item)))
        self.assertTrue(output.completed)
        self.assertFalse(output.failed_event)
        self.assertEqual(output.text, answer)
        self.assertEqual(output.native_session_id, "native_session")
        self.assertEqual(output.actual_model, "qwen3.8-max")
        self.assertEqual(sum(event["type"] == "run.started" for event in events), 1)
        self.assertEqual(sum(event["type"] == "assistant_delta" for event in events), 1)

    def test_api_reads_actual_model_aggregates_all_chunks_and_starts_once(self):
        class MultiChunk(FixtureServer):
            def completions(self, stream):
                for text in ("one ", "two ", "three"):
                    self.send(
                        stream,
                        {"model": "observed-model", "choices": [{"delta": {"content": text}, "finish_reason": None}]},
                    )
                self.send(
                    stream,
                    {
                        "model": "observed-model",
                        "choices": [{"delta": {}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 4},
                    },
                )
                stream.write(b"data: [DONE]\n\n")
                stream.flush()

        with (
            MultiChunk("fixture-model", canary=self.root / "must-not-exist") as server,
            patch.dict(os.environ, {"PHOENIX_RUNNER_TEST_KEY": FIXTURE_KEY}),
        ):
            profile = {**self.profile, "base_url": server.url}
            events = []
            result = ApiChatRunner(profile, self.root).run(self.request(profile), events.append, lambda: False)
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.text, "one two three")
        self.assertEqual("".join(event["text"] for event in events if event["type"] == "assistant_delta"), result.text)
        self.assertEqual(result.actual_model, "observed-model")
        self.assertEqual(result.usage, {"prompt_tokens": 3, "completion_tokens": 4})
        self.assertEqual(sum(event["type"] == "run.started" for event in events), 1)
        self.assertEqual(sum(event["type"] == "usage.updated" for event in events), 1)

    def test_api_never_executes_a_tool_call_or_reports_it_completed(self):
        canary = self.root / "must-not-exist"
        with (
            FixtureServer("fixture-model", tool_attempt=True, canary=canary) as server,
            patch.dict(os.environ, {"PHOENIX_RUNNER_TEST_KEY": FIXTURE_KEY}),
        ):
            profile = {**self.profile, "base_url": server.url}
            result = ApiChatRunner(profile, self.root).run(self.request(profile), lambda _: None, lambda: False)
        self.assertEqual(result.status, "failed")
        self.assertFalse(canary.exists())

    def test_api_known_http_rejection_is_generic_and_does_not_log_credentials(self):
        with (
            FixtureServer("fixture-model", canary=self.root / "canary") as server,
            patch.dict(os.environ, {"PHOENIX_RUNNER_TEST_KEY": "wrong-fixture-credential"}),
        ):
            profile = {**self.profile, "base_url": server.url}
            result = ApiChatRunner(profile, self.root).run(self.request(profile), lambda _: None, lambda: False)
        self.assertEqual(result.status, "failed")
        self.assertNotIn("wrong-fixture-credential", str(dataclasses.asdict(result)))
        self.assertNotIn(server.url, result.error)

    def test_api_empty_complete_stream_is_not_a_completed_reply(self):
        class Empty(FixtureServer):
            def completions(self, stream):
                self.send(stream, {"model": self.model, "choices": [{"delta": {}, "finish_reason": "stop"}]})
                stream.write(b"data: [DONE]\n\n")
                stream.flush()

        with (
            Empty("fixture-model", canary=self.root / "canary") as server,
            patch.dict(os.environ, {"PHOENIX_RUNNER_TEST_KEY": FIXTURE_KEY}),
        ):
            profile = {**self.profile, "base_url": server.url}
            result = ApiChatRunner(profile, self.root).run(self.request(profile), lambda _: None, lambda: False)
        self.assertEqual(result.status, "dispatch_unknown")

    def test_profile_exports_no_credential_refs_or_internal_paths_and_proof_is_model_bound(self):
        internal = {
            **self.profile,
            "executable": "private.exe",
            "entry": "private.js",
            "base_url": "https://example.test/v1",
        }
        public = public_profile(internal)
        for key in ("credential_ref", "executable", "entry", "base_url"):
            self.assertNotIn(key, public)
        self.assertNotEqual(permission_subject(internal), permission_subject({**internal, "model": "other-model"}))
        self.assertNotEqual(
            permission_subject(internal), permission_subject({**internal, "base_url": "https://other.test/v1"})
        )

    def test_endpoint_rejects_inline_userinfo_query_fragments_and_unencrypted_remote(self):
        for endpoint in (
            "https://user:password@example.test/v1",
            "https://example.test/v1?key=secret",
            "https://example.test/v1#token",
            "http://example.test/v1",
        ):
            self.assertIsNone(safe_endpoint(endpoint))
        self.assertEqual(safe_endpoint("http://127.0.0.1:1234/v1"), "http://127.0.0.1:1234/v1")

    def test_credentials_follow_only_declared_reference_and_stay_out_of_public_metadata(self):
        secret_file = self.root / "fixture_key.txt"
        secret_file.write_text(FIXTURE_KEY)
        (self.root / "committee_config.json").write_text(
            json.dumps({"providers": {"fixture": {"api_key_file": "fixture_key.txt"}}})
        )
        profile = {**self.profile, "credential_ref": {"kind": "committee_provider", "provider": "fixture"}}
        self.assertEqual(resolve_credential(profile, self.root), FIXTURE_KEY)
        self.assertNotIn(FIXTURE_KEY, json.dumps(public_profile(profile)))
        self.assertIsNone(
            resolve_credential(
                {**profile, "credential_ref": {"kind": "committee_provider", "provider": "absent"}}, self.root
            )
        )

    def test_profiles_without_exact_qwen38_declaration_never_substitute_a_nearby_model(self):
        home = self.root / "home"
        qwen = home / ".qwen"
        qwen.mkdir(parents=True)
        (qwen / "settings.json").write_text(
            json.dumps(
                {"modelProviders": {"openai": [{"id": "qwen3.8-max-preview", "baseUrl": "https://example.test/v1"}]}}
            )
        )
        with (
            patch("runners.profiles.Path.home", return_value=home),
            patch.dict(os.environ, {"QWEN_HOME": str(qwen)}),
            patch("runners.profiles._runtime_paths", return_value=(None, None, None)),
        ):
            profiles = load_profiles(self.root)
        target = next(item for item in profiles if item["profile_id"] == "qwen-qwen3.8-max")
        self.assertFalse(target["enabled"])
        self.assertIsNone(target["model"])

    def test_factory_rejects_unknown_runner(self):
        with self.assertRaises(ValueError):
            create_runner({"runner": "arbitrary_shell"}, self.root)

    def test_process_cancellation_confirms_owned_child_tree_stopped(self):
        child_seen = []
        script = "import subprocess,sys,json,time; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(15)']); print(json.dumps({'child':p.pid}),flush=True); time.sleep(15)"
        request = self.request(timeout_seconds=5)

        def consume(line):
            if line.strip():
                child_seen.append(json.loads(line)["child"])
            return True

        outcome = run_process(
            [sys.executable, "-u", "-c", script],
            os.environ.copy(),
            request,
            "fixture",
            consume,
            lambda _: None,
            lambda: bool(child_seen),
        )
        self.assertTrue(child_seen)
        self.assertEqual(outcome["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
