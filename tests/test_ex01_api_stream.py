"""Owned-loopback SSE limits; no real model requests or account credentials."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from runners.api import ApiChatRunner
from runners.base import RunnerRequest
from runners.probes import FIXTURE_KEY, FixtureServer

ROOT = Path(__file__).resolve().parents[1]


def frame(content=None, *, reasoning=None, finish=None):
    delta = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    return ("data: " + json.dumps({"id": "chatcmpl_owned_fixture", "model": "observed-fixture-model",
        "choices": [{"delta": delta, "finish_reason": finish}]}, ensure_ascii=False) + "\n\n").encode("utf-8")


DONE = b"data: [DONE]\n\n"


class Ex01ApiStreamTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".model_committee_backups" / "ex01_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def run_stream(self, chunks, *, output_limit=1024, emit_delay=0, cancel_on_started=False):
        wire_times = []

        class OwnedStream(FixtureServer):
            def completions(self, stream):
                for item in chunks:
                    if isinstance(item, tuple):
                        delay, item = item
                        time.sleep(delay)
                    wire_times.append(time.perf_counter())
                    stream.write(item)
                    stream.flush()

        with OwnedStream("fixture-model", canary=self.root / "never-created") as server, patch.dict(os.environ, {
            "PHOENIX_EX01_STREAM_FIXTURE_KEY": FIXTURE_KEY,
        }):
            profile = {"profile_id": "ex01-stream-fixture", "runner": "api_chat", "model": "fixture-model",
                "provider": "owned-fixture", "roles": ["implementer"], "enabled": True,
                "base_url": server.url, "fingerprint": "f" * 64,
                "capabilities": {"read_only": "supported"},
                "credential_ref": {"kind": "environment", "name": "PHOENIX_EX01_STREAM_FIXTURE_KEY"}}
            request = RunnerRequest("stream-run", "stream-task", "stream-session", "implementer", profile, None,
                "Offline fixture only", [{"role": "user", "content": "Offline fixture only"}],
                self.root / "collaboration_data" / "agent_workspaces" / "stream-session", timeout_seconds=10,
                max_output_bytes=output_limit)
            events = []
            event_times = []
            cancel_requested = False

            def emit(event):
                nonlocal cancel_requested
                events.append(event)
                event_times.append(time.perf_counter())
                if event["type"] == "run.started" and cancel_on_started:
                    cancel_requested = True
                if event["type"] == "assistant_delta" and emit_delay:
                    time.sleep(emit_delay)

            started = time.perf_counter()
            result = ApiChatRunner(profile, self.root).run(request, emit, lambda: cancel_requested)
            self.last_elapsed = time.perf_counter() - started
            self.last_event_times = event_times
            self.last_wire_times = wire_times
            self.assertEqual(len(server.observations), 1)
            self.assertTrue(server.observations[0]["credential_is_fixture"])
            self.assertEqual(server.observations[0]["tools"], [])
        self.assertFalse((self.root / "never-created").exists())
        self.assertNotIn(FIXTURE_KEY, str(result))
        return result, events

    def test_metadata_over_body_budget_does_not_truncate_small_complete_reply(self):
        chunks = [frame("x", reasoning="metadata-only-" * 12) for _ in range(16)]
        chunks.extend([frame(finish="stop"), DONE])
        self.assertGreater(sum(map(len, chunks)), 1024)
        self.assertLess(sum(map(len, chunks)), 1024 * 16)
        result, events = self.run_stream(chunks)
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.text, "x" * 16)
        self.assertEqual(result.actual_model, "observed-fixture-model")
        self.assertNotIn("metadata-only", result.text)
        self.assertEqual(sum(item["type"] == "run.started" for item in events), 1)

    def test_exact_body_byte_limit_completes_despite_sse_overhead(self):
        result, _ = self.run_stream([frame("x" * 512), frame("y" * 512), frame(finish="stop"), DONE])
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(len(result.text.encode("utf-8")), 1024)

    def test_body_over_limit_does_not_append_or_emit_the_overflow_chunk(self):
        result, events = self.run_stream([frame("x" * 512), frame("y" * 512), frame("overflow"),
                                         frame(finish="stop"), DONE])
        self.assertEqual(result.status, "dispatch_unknown")
        self.assertIn("正文", result.error)
        self.assertEqual(len(result.text.encode("utf-8")), 1024)
        self.assertNotIn("overflow", result.text)
        self.assertNotIn("overflow", "".join(item.get("text", "") for item in events))

    def test_body_limit_counts_utf8_bytes_instead_of_characters(self):
        result, _ = self.run_stream([frame("中" * 250), frame("文" * 92), frame(finish="stop"), DONE])
        self.assertEqual(result.status, "dispatch_unknown")
        self.assertIn("正文", result.error)
        self.assertEqual(result.text, "中" * 250)
        self.assertLessEqual(len(result.text.encode("utf-8")), 1024)

    def test_single_wire_line_limit_still_rejects_oversized_metadata(self):
        result, _ = self.run_stream([frame("small", reasoning="r" * 1024), frame(finish="stop"), DONE])
        self.assertEqual(result.status, "dispatch_unknown")
        self.assertIn("单行", result.error)
        self.assertEqual(result.text, "")

    def test_wire_budget_counts_comments_and_blank_lines_without_assistant_text(self):
        chunks = [b": metadata-only " + b"m" * 300 + b"\n\n"] * 60
        result, _ = self.run_stream([frame("valid-prefix"), *chunks, frame(finish="stop"), DONE])
        self.assertEqual(result.status, "dispatch_unknown")
        self.assertIn("传输", result.error)
        self.assertEqual(result.text, "valid-prefix")

    def test_wire_budget_has_absolute_eight_mib_ceiling_for_large_body_requests(self):
        comment = b": metadata " + b"m" * 65520 + b"\n\n"
        chunks = [comment] * 130
        self.assertGreater(sum(map(len, chunks)), 8 * 1024 * 1024)
        result, _ = self.run_stream([frame("bounded-prefix"), *chunks, frame(finish="stop"), DONE],
                                    output_limit=1024 * 1024)
        self.assertEqual(result.status, "dispatch_unknown")
        self.assertIn("传输", result.error)
        self.assertEqual(result.text, "bounded-prefix")

    def test_missing_stop_or_done_remains_unknown(self):
        for chunks in ([frame("partial"), DONE], [frame("partial"), frame(finish="stop")]):
            with self.subTest(chunks=len(chunks)):
                result, _ = self.run_stream(chunks)
                self.assertEqual(result.status, "dispatch_unknown")
                self.assertEqual(result.text, "partial")

    def test_tool_call_after_text_is_rejected_without_execution(self):
        tool = {"choices": [{"delta": {"tool_calls": [{"function": {
            "name": "write_file", "arguments": "forbidden fixture"}}]}, "finish_reason": "tool_calls"}]}
        result, events = self.run_stream([frame("prefix"), ("data: " + json.dumps(tool) + "\n\n").encode(),
                                    frame(finish="stop"), DONE])
        self.assertEqual(result.status, "failed")
        self.assertIn("工具调用", result.error)
        self.assertEqual("".join(event.get("text", "") for event in events if event["type"] == "assistant_delta"), "prefix")

    def test_tiny_chunks_with_slow_persistence_keep_exact_text_and_bounded_progress(self):
        body = "abc" * 600
        chunks = [frame("abc")] * 600 + [frame(finish="stop"), DONE]
        result, events = self.run_stream(chunks, output_limit=16384, emit_delay=0.01)
        progress = [item for item in events if item["type"] == "assistant_delta"]
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.text, body)
        self.assertEqual("".join(item["text"] for item in progress), body)
        self.assertLessEqual(len(progress), 16, f"{len(progress)} synchronous writes in {self.last_elapsed:.3f}s")
        self.assertEqual(events[0]["type"], "run.started")
        self.assertEqual(sum(item["type"] == "run.started" for item in events), 1)
        self.assertLess(self.last_elapsed, 3)

    def test_small_pending_progress_flushes_before_a_delayed_terminal(self):
        result, events = self.run_stream([frame("small-pending"), (0.8, frame(finish="stop")), DONE])
        self.assertEqual(result.status, "completed", result.error)
        progress_indices = [index for index, event in enumerate(events) if event["type"] == "assistant_delta"]
        self.assertEqual(len(progress_indices), 1)
        self.assertEqual(events[progress_indices[0]]["text"], "small-pending")
        self.assertLess(self.last_event_times[progress_indices[0]], self.last_wire_times[1])

    def test_slow_persistence_longer_than_flush_interval_does_not_restore_per_token_writes(self):
        body = "abc" * 128
        result, events = self.run_stream([frame("abc")] * 128 + [frame(finish="stop"), DONE],
                                         output_limit=8192, emit_delay=0.3)
        progress = [item for item in events if item["type"] == "assistant_delta"]
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.text, body)
        self.assertEqual("".join(item["text"] for item in progress), body)
        self.assertLessEqual(len(progress), 4)
        self.assertLess(self.last_elapsed, 3)

    def test_cancellation_flushes_only_received_legal_partial_text(self):
        result, events = self.run_stream([frame("received"), frame("not-yet-consumed"), frame(finish="stop"), DONE],
                                         cancel_on_started=True)
        self.assertEqual(result.status, "dispatch_unknown")
        self.assertIn("停止本地接收", result.error)
        self.assertEqual(result.text, "received")
        progress = [item for item in events if item["type"] == "assistant_delta"]
        self.assertEqual([item["text"] for item in progress], ["received"])


if __name__ == "__main__":
    unittest.main()
