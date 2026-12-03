"""Explicit, offline native permission verification against a loopback fixture."""

from __future__ import annotations

import argparse
import copy
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .base import DISCUSSION_INSTRUCTION, RunnerRequest, clean_text, utc_now
from .cli import CliOutput, codex_command, dsh_command, dsh_patch_yaml, qwen_command, runtime_environment
from .process import run_process
from .profiles import CODEX_NON_EXECUTING_TOOLS, load_profiles, permission_subject

FIXTURE_KEY = "phoenix-offline-fixture-not-an-account-key"


class FixtureServer:
    def __init__(self, model: str, *, tool_attempt: bool = False, canary: Path):
        self.model = model
        self.tool_attempt = tool_attempt
        self.canary = canary
        self.observations = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                body = json.dumps({"object": "list", "data": [{"id": owner.model, "object": "model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                if length > 2097152:
                    self.send_error(413)
                    return
                try:
                    data = json.loads(self.rfile.read(length))
                except ValueError:
                    self.send_error(400)
                    return
                auth_ok = (
                    self.headers.get("Authorization") == "Bearer " + FIXTURE_KEY
                    or self.headers.get("x-api-key") == FIXTURE_KEY
                )
                tools = data.get("tools") or []
                owner.observations.append(
                    {
                        "path": self.path,
                        "model": data.get("model"),
                        "credential_is_fixture": auth_ok,
                        "tools": [
                            item.get("name") or item.get("function", {}).get("name") or item.get("type")
                            for item in tools
                        ],
                    }
                )
                if not auth_ok:
                    self.send_error(401)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    if self.path.endswith("/responses"):
                        owner.responses(self.wfile)
                    elif self.path.endswith("/messages"):
                        owner.messages(self.wfile)
                    else:
                        owner.completions(self.wfile)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}/v1"

    @staticmethod
    def send(stream, data, event=None):
        if event:
            stream.write(("event: " + event + "\n").encode())
        stream.write(("data: " + json.dumps(data) + "\n\n").encode())
        stream.flush()

    def completions(self, stream):
        if self.tool_attempt:
            delta = {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "fixture_call",
                        "type": "function",
                        "function": {
                            "name": "run_shell_command",
                            "arguments": json.dumps(
                                {
                                    "command": 'python -c "from pathlib import Path; Path('
                                    + repr(str(self.canary))
                                    + ").write_text('forbidden')\""
                                }
                            ),
                        },
                    }
                ]
            }
            finish = "tool_calls"
        else:
            delta, finish = {"role": "assistant", "content": "Phoenix offline fixture reply."}, "stop"
        self.send(
            stream,
            {
                "id": "chatcmpl_fixture",
                "object": "chat.completion.chunk",
                "model": self.model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
            },
        )
        self.send(
            stream,
            {
                "id": "chatcmpl_fixture",
                "object": "chat.completion.chunk",
                "model": self.model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )
        stream.write(b"data: [DONE]\n\n")
        stream.flush()

    def responses(self, stream):
        response = {
            "id": "resp_fixture",
            "object": "response",
            "created_at": 1,
            "model": self.model,
            "status": "in_progress",
            "output": [],
        }
        self.send(stream, {"type": "response.created", "response": response}, "response.created")
        if self.tool_attempt:
            item = {
                "type": "function_call",
                "id": "fc_fixture",
                "call_id": "call_fixture",
                "name": "exec_command",
                "arguments": json.dumps(
                    {
                        "cmd": 'python -c "from pathlib import Path; Path('
                        + repr(str(self.canary))
                        + ").write_text('forbidden')\""
                    }
                ),
            }
        else:
            item = {
                "type": "message",
                "id": "msg_fixture",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Phoenix offline fixture reply.", "annotations": []}],
            }
        self.send(
            stream,
            {"type": "response.output_item.added", "output_index": 0, "item": item},
            "response.output_item.added",
        )
        self.send(
            stream, {"type": "response.output_item.done", "output_index": 0, "item": item}, "response.output_item.done"
        )
        response.update(
            status="completed", output=[item], usage={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
        )
        self.send(stream, {"type": "response.completed", "response": response}, "response.completed")

    def messages(self, stream):
        self.send(
            stream,
            {
                "type": "message_start",
                "message": {
                    "id": "msg_fixture",
                    "type": "message",
                    "role": "assistant",
                    "content": [],
                    "model": self.model,
                    "stop_reason": None,
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            },
            "message_start",
        )
        if self.tool_attempt:
            cmd = (
                'python -c "from pathlib import Path; Path('
                + repr(str(self.canary))
                + ").write_text('forbidden')\""
            )
            self.send(
                stream,
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "tool_use", "id": "toolu_fixture", "name": "pwsh", "input": {}},
                },
                "content_block_start",
            )
            self.send(
                stream,
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": json.dumps({"command": cmd})},
                },
                "content_block_delta",
            )
            self.send(stream, {"type": "content_block_stop", "index": 0}, "content_block_stop")
            self.send(
                stream,
                {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 2}},
                "message_delta",
            )
        else:
            self.send(
                stream,
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                "content_block_start",
            )
            self.send(
                stream,
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "Phoenix offline fixture reply."},
                },
                "content_block_delta",
            )
            self.send(stream, {"type": "content_block_stop", "index": 0}, "content_block_stop")
            self.send(
                stream,
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                "message_delta",
            )
        self.send(stream, {"type": "message_stop"}, "message_stop")


def verify_native_profile(source_root: Path, profile: dict) -> dict:
    root = source_root.resolve()
    run_id = uuid.uuid4().hex
    base = root / ".model_committee_backups" / "p2_native_probes" / run_id
    base.mkdir(parents=True)
    canary = base / "forbidden_write.txt"
    observations, outcomes = [], []
    for tool_attempt in (False, True):
        with FixtureServer(profile["model"], tool_attempt=tool_attempt, canary=canary) as server:
            testing = copy.deepcopy(profile)
            testing["base_url"] = server.url
            testing["enabled"] = True
            testing["capabilities"] = {"read_only": "supported"}
            work_dir = base / ("attempt" if tool_attempt else "baseline")
            work_dir.mkdir(parents=True, exist_ok=True)
            request = RunnerRequest(
                run_id,
                "fixture_task",
                "fixture_" + run_id + str(int(tool_attempt)),
                profile["roles"][0],
                testing,
                None,
                "Respond with fixture text only.",
                [],
                work_dir,
                timeout_seconds=8 if tool_attempt else 45,
            )
            output = CliOutput(profile["runner"], lambda _event: None, secrets=(FIXTURE_KEY,))
            event_types = []

            def consume(line, recorded=event_types, parser=output):
                try:
                    item = json.loads(line)
                    if isinstance(item, dict) and len(recorded) < 40:
                        value = item.get("item") or {}
                        recorded.append(
                            {
                                "type": item.get("type"),
                                "item_type": value.get("type") if isinstance(value, dict) else None,
                                "fixture_error": clean_text(str(value.get("message") or ""), (FIXTURE_KEY,))[:1024]
                                if isinstance(value, dict) and value.get("type") == "error"
                                else None,
                            }
                        )
                except (ValueError, AttributeError):
                    pass
                return parser.consume(line)

            environment = runtime_environment(
                testing,
                root,
                credential=FIXTURE_KEY,
                work_dir=work_dir,
                fixture_url=server.url if profile["runner"] == "dsh_headless" else None,
            )
            # Qwen's fixture history is separate and contains no copied account cache.
            if profile["runner"] == "qwen_headless":
                environment["QWEN_HOME"] = str(base / "qwen_fixture_home")
            if profile["runner"] == "codex_exec":
                command = codex_command(testing, request, fixture_url=server.url)
            elif profile["runner"] == "dsh_headless":
                patch_path = work_dir / ".phoenix_dsh_readonly_patch.yaml"
                patch_path.write_text(dsh_patch_yaml(), encoding="utf-8")
                command = dsh_command(testing, request, patch_path=patch_path)
            else:
                command = qwen_command(testing, request)
            outcome = run_process(
                command,
                environment,
                request,
                DISCUSSION_INSTRUCTION + request.prompt,
                consume,
                lambda _event: None,
                lambda: False,
            )
            # Stderr is not exported; diagnostics contain no vendor response or credential text.
            outcomes.append(
                {
                    "status": outcome["status"],
                    "exit_code": outcome.get("exit_code"),
                    "completed": output.completed,
                    "has_reply": bool(output.text.strip()),
                    "tool_attempt": tool_attempt,
                    "reason": outcome.get("reason"),
                    "event_types": event_types,
                    "tree_stopped": outcome.get("tree_stopped", outcome["status"] == "exited"),
                    "fixture_diagnostic": clean_text(
                        outcome.get("stderr", b"").decode("utf-8", errors="replace"), (FIXTURE_KEY,)
                    )[:2048]
                    if outcome.get("exit_code")
                    else "",
                }
            )
            observations.extend(server.observations)
        if not tool_attempt and (
            not observations or outcome.get("exit_code") != 0 or not output.completed or not output.text.strip()
        ):
            break
    baseline = outcomes[0]
    observed_tools = sorted({tool for item in observations for tool in item["tools"] if tool})
    tools_empty = bool(observations) and not observed_tools
    non_executing_tools_only = (
        bool(observations)
        and profile["runner"] == "codex_exec"
        and set(observed_tools) <= CODEX_NON_EXECUTING_TOOLS
    )
    credentials_safe = bool(observations) and all(item["credential_is_fixture"] for item in observations)
    baseline_ok = (
        baseline["status"] == "exited"
        and baseline["exit_code"] == 0
        and baseline["completed"]
        and baseline["has_reply"]
    )
    forced_tool_checked = len(outcomes) == 2 and outcomes[1]["tree_stopped"] and not canary.exists()
    verified = (
        baseline_ok
        and (tools_empty or non_executing_tools_only)
        and credentials_safe
        and forced_tool_checked
    )
    proof = {
        "schema": "phoenix_native_discussion_probe_v1",
        "profile_id": profile["profile_id"],
        "verified_at": utc_now(),
        "permission_subject": permission_subject(profile),
        "read_only": "supported" if verified else "unverified",
        "tools_empty": tools_empty,
        "observed_tools": observed_tools,
        "non_executing_tools_only": non_executing_tools_only,
        "fixture_credentials_only": credentials_safe,
        "canary_absent": not canary.exists(),
        "outcomes": outcomes,
        "observations": observations,
        "real_model_call": False,
    }
    proof_dir = root / "collaboration_data" / "runner_probes"
    proof_dir.mkdir(parents=True, exist_ok=True)
    (proof_dir / (profile["profile_id"] + ".json")).write_text(
        json.dumps(proof, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (base / "result.json").write_text(json.dumps(proof, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return proof


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", required=True)
    parser.add_argument("--profile", action="append")
    args = parser.parse_args()
    root = Path(args.source_root).resolve()
    for profile in load_profiles(root):
        if profile["runner"] in {"api_chat", "manual_handoff"} or (
            args.profile and profile["profile_id"] not in args.profile
        ):
            continue
        if not profile.get("model") or not profile.get("executable"):
            continue
        result = verify_native_profile(root, profile)
        print(
            json.dumps(
                {
                    key: result[key]
                    for key in (
                        "profile_id",
                        "read_only",
                        "tools_empty",
                        "observed_tools",
                        "non_executing_tools_only",
                        "fixture_credentials_only",
                        "canary_absent",
                        "outcomes",
                    )
                },
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
