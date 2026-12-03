"""Pinned, noninteractive Codex and Qwen discussion adapters."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from deepseek_model_policy import assert_deepseek_model_allowed

from .base import (
    DISCUSSION_INSTRUCTION,
    NATIVE_ID_PATTERN,
    RunnerRequest,
    RunnerResult,
    clean_text,
    observed_model,
    usage_values,
    validate_request,
)
from .process import run_process
from .profiles import CODEX_CONFIG, DSH_DISABLED_PLUGINS, QWEN_EXCLUDED_TOOLS, resolve_credential, safe_endpoint

ENVIRONMENT_NAMES = {
    "PATH",
    "SystemRoot",
    "SYSTEMROOT",
    "WINDIR",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "PATHEXT",
    "COMSPEC",
    "LANG",
    "LC_ALL",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "CODEX_HOME",
    "QWEN_HOME",
    "DSH_HOME",
}


def dsh_patch_yaml() -> str:
    return "\n".join(f"- op: patch\n  id: {plugin_id}\n  disabled: true" for plugin_id in DSH_DISABLED_PLUGINS) + "\n"


def runtime_environment(
    profile: dict,
    source_root: Path,
    *,
    credential: str | None = None,
    work_dir: Path | None = None,
    fixture_url: str | None = None,
) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key in ENVIRONMENT_NAMES}
    env.update(
        {
            "NO_COLOR": "1",
            "CI": "1",
            "QWEN_CODE_SAFE_MODE": "true",
            "QWEN_CODE_UNATTENDED_RETRY": "0",
            "QWEN_TELEMETRY_ENABLED": "false",
            "QWEN_CODE_DISABLE_AUTO_UPDATE": "1",
            "DSH_TELEMETRY_MODE": "OFF",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    if profile["runner"] == "qwen_headless":
        secret = credential if credential is not None else resolve_credential(profile, source_root)
        if secret:
            env["OPENAI_API_KEY"] = secret
        env["OPENAI_BASE_URL"] = profile["base_url"]
        env["OPENAI_MODEL"] = profile["model"]
    elif profile["runner"] == "dsh_headless":
        env["ELECTRON_RUN_AS_NODE"] = "1"
        secret = credential if credential is not None else resolve_credential(profile, source_root)
        if secret:
            env["DEEPSEEK_API_KEY"] = secret
        if work_dir is not None:
            # Keep DSH_HOME inside the isolated data root with a short path so Windows MAX_PATH is never exceeded.
            base = work_dir.parents[2] if len(work_dir.parents) >= 3 and work_dir.parent.name == "agent_workspaces" else work_dir
            dsh_home = base / ".dsh"
            dsh_home.mkdir(parents=True, exist_ok=True)
            env["DSH_HOME"] = str(dsh_home)
        if fixture_url:
            endpoint = safe_endpoint(fixture_url)
            if not endpoint or not endpoint.startswith("http://127.0.0.1:"):
                raise ValueError("Fixture endpoint must be literal IPv4 loopback.")
            env["DEEPSEEK_BASE_URL"] = endpoint[:-3] if endpoint.endswith("/v1") else endpoint
    elif credential is not None:
        env["PHOENIX_RUNNER_FIXTURE_KEY"] = credential
    elif os.environ.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
    return env


def codex_command(profile: dict, request: RunnerRequest, *, fixture_url: str | None = None) -> list[str]:
    arguments = [
        profile["executable"],
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--strict-config",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--color",
        "never",
    ]
    config = list(CODEX_CONFIG)
    proxy_enabled = profile.get("codex_network_policy", {}).get("respect_system_proxy") is True
    config.append("features.respect_system_proxy=" + ("true" if proxy_enabled else "false"))
    if fixture_url:
        endpoint = safe_endpoint(fixture_url)
        if not endpoint or not endpoint.startswith("http://127.0.0.1:"):
            raise ValueError("Fixture endpoint must be literal IPv4 loopback.")
        config.extend(
            [
                'model_provider="phoenix_fixture"',
                'model_providers.phoenix_fixture={name="Phoenix fixture",base_url='
                + json.dumps(endpoint)
                + ',env_key="PHOENIX_RUNNER_FIXTURE_KEY",wire_api="responses",requires_openai_auth=false}',
                "model_providers.phoenix_fixture.request_max_retries=0",
                "model_providers.phoenix_fixture.stream_max_retries=0",
            ]
        )
    for item in config:
        arguments.extend(["-c", item])
    if request.native_session_id:
        arguments.extend(
            [
                "resume",
                "--ignore-user-config",
                "--ignore-rules",
                "--json",
                "--model",
                profile["model"],
                request.native_session_id,
                "-",
            ]
        )
    else:
        arguments.extend(["--json", "--model", profile["model"], "-"])
    return arguments


def qwen_command(profile: dict, request: RunnerRequest) -> list[str]:
    assert_deepseek_model_allowed(
        profile.get("model"),
        provider_name=str(profile.get("provider") or ""),
        base_url=str(profile.get("base_url") or ""),
    )
    if profile.get("protocol") not in {"openai", "openai-responses"}:
        raise ValueError("Only explicitly configured OpenAI-compatible Qwen routes are supported.")
    arguments = [
        profile["executable"],
        profile["entry"],
        "--bare",
        "--safe-mode",
        "--approval-mode",
        "plan",
        "--auth-type",
        profile["protocol"],
        "--model",
        profile["model"],
        "--output-format",
        "stream-json",
        "--chat-recording",
        "--max-tool-calls",
        "0",
        "--max-session-turns",
        "8",
        "--max-wall-time",
        f"{request.timeout_seconds}s",
    ]
    # In Qwen 0.23.4 safe/bare ignore --core-tools. Explicit exclusions survive.
    for name in QWEN_EXCLUDED_TOOLS:
        arguments.extend(["--exclude-tools", name])
    if request.native_session_id:
        arguments.extend(["--resume", request.native_session_id])
    return arguments


def dsh_command(profile: dict, request: RunnerRequest, *, patch_path: Path) -> list[str]:
    assert_deepseek_model_allowed(
        profile.get("model"),
        provider_name=str(profile.get("provider") or ""),
        base_url=str(profile.get("base_url") or ""),
    )
    if not profile.get("executable") or not profile.get("entry"):
        raise ValueError("DeepSeek Harness runtime paths are unavailable.")
    arguments = [
        profile["executable"],
        "--expose-internals",
        profile["entry"],
        "--profile",
        "headless",
        "--patch",
        str(patch_path),
        "--json",
        "--permission-mode",
        "read-only",
        "--approval-policy",
        "never",
    ]
    if request.native_session_id:
        arguments.extend(["--session-id", request.native_session_id])
    arguments.append("-")
    return arguments


class CliOutput:
    def __init__(
        self,
        kind: str,
        emit,
        *,
        secrets: tuple[str, ...] = (),
        expected_native_id: str | None = None,
        started_at: float | None = None,
    ):
        self.kind, self.emit, self.secrets = kind, emit, secrets
        self.native_session_id = None
        self.actual_model = None
        self.system_fingerprint = None
        self.usage = None
        self.parts = {}
        self.partial = ""
        self.final_text = None
        self.completed = False
        self.accepted = False
        self.failed_event = False
        self.expected_native_id = expected_native_id
        self.started_at = started_at
        self.ttft_ms: int | None = None

    @property
    def text(self):
        value = self.final_text if self.final_text is not None else "\n\n".join(self.parts.values()) or self.partial
        return clean_text(value, self.secrets)

    def _assistant(self, text: str):
        if text:
            if not self.accepted:
                self.accepted = True
                if self.started_at is not None and self.ttft_ms is None:
                    self.ttft_ms = max(0, int(round((time.monotonic() - self.started_at) * 1000)))
                self.emit({"type": "run.started", "reason": "assistant_output_observed"})
            self.emit({"type": "assistant_delta", "text": clean_text(text, self.secrets)})

    def consume(self, line: str) -> bool:
        try:
            event = json.loads(line)
        except ValueError:
            return True  # A warning is not an assistant reply or proof of completion.
        if not isinstance(event, dict):
            return True
        sid = event.get("session_id") or event.get("thread_id") or event.get("sessionId")
        if sid is not None and (not isinstance(sid, str) or not NATIVE_ID_PATTERN.fullmatch(sid)):
            return False
        if isinstance(sid, str) and self.expected_native_id and sid != self.expected_native_id:
            return False
        if isinstance(sid, str) and sid and sid != self.native_session_id:
            self.native_session_id = sid
            self.emit({"type": "native_session", "native_session_id": sid})
        model = observed_model(event.get("model") or event.get("actual_model"))
        if model:
            self.actual_model = model
        fp = event.get("system_fingerprint") or event.get("systemFingerprint")
        if isinstance(fp, str) and fp.strip() and len(fp.strip()) <= 128:
            self.system_fingerprint = fp.strip()
        kind = event.get("type")
        if self.kind == "codex_exec":
            item = event.get("item") or {}
            if not isinstance(item, dict):
                return False
            # Codex emits startup warnings as item.completed/type=error too.
            # Only a failed turn, nonzero exit, or missing final reply is fatal.
            if isinstance(item, dict) and item.get("type") not in {None, "agent_message", "reasoning", "error"}:
                return False
            if kind == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text")
                if isinstance(text, str):
                    self.parts[str(item.get("id") or len(self.parts))] = text
                    self._assistant(text)
            if kind == "turn.completed":
                self.completed = True
                self.usage = usage_values(event.get("usage"))
                if self.usage:
                    self.emit({"type": "usage.updated", "usage": self.usage})
            if kind in {"turn.failed", "error"}:
                self.failed_event = True
        elif self.kind == "dsh_headless":
            if kind in {"tool_call", "tool_use", "tool_result", "tool_start", "tool_end", "permission_request"}:
                return False
            if kind == "text" and isinstance(event.get("text"), str):
                self.partial += event["text"]
                self._assistant(event["text"])
            if kind == "status":
                raw_usage = event.get("usage")
                if isinstance(raw_usage, dict):
                    parsed_usage = usage_values(raw_usage)
                    if parsed_usage:
                        self.usage = parsed_usage
                        self.emit({"type": "usage.updated", "usage": self.usage})
                reason = event.get("reason")
                if event.get("phase") == "turn_end" and isinstance(reason, dict) and reason.get("kind") == "error":
                    self.failed_event = True
            if kind == "final":
                reason = event.get("reason") if isinstance(event.get("reason"), dict) else {}
                self.completed = reason.get("kind") == "completed"
                raw_usage = event.get("usage")
                if isinstance(raw_usage, dict):
                    parsed_usage = usage_values(raw_usage)
                    if parsed_usage:
                        self.usage = parsed_usage
                        self.emit({"type": "usage.updated", "usage": self.usage})
                if isinstance(event.get("text"), str):
                    self.final_text = event["text"]
                    if self.final_text and not self.accepted:
                        self._assistant(self.final_text)
                self.failed_event = not self.completed
        else:
            if kind == "system" and event.get("tools"):
                return False
            nested = event.get("event") or {}
            if kind == "stream_event" and isinstance(nested, dict):
                if (nested.get("content_block") or {}).get("type") == "tool_use":
                    return False
                delta = nested.get("delta") or {}
                if not isinstance(delta, dict):
                    return False
                if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                    self.partial += delta["text"]
                    self._assistant(delta["text"])
            if kind == "assistant":
                message = event.get("message") or {}
                if not isinstance(message, dict):
                    return False
                content = message.get("content") or []
                if not isinstance(content, list):
                    return False
                if any(isinstance(part, dict) and part.get("type") == "tool_use" for part in content):
                    return False
                text = "".join(
                    part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
                )
                if text:
                    self.parts[str(event.get("uuid") or len(self.parts))] = text
                    if not self.partial:
                        self._assistant(text)
                self.usage = usage_values(message.get("usage")) or self.usage
                self.actual_model = observed_model(message.get("model")) or self.actual_model
            if kind == "result":
                self.completed = event.get("subtype") == "success" and event.get("is_error") is not True
                if isinstance(event.get("result"), str):
                    self.final_text = event["result"]
                    if self.final_text and not self.accepted:
                        self._assistant(self.final_text)
                self.usage = usage_values(event.get("usage")) or self.usage
                if self.usage:
                    self.emit({"type": "usage.updated", "usage": self.usage})
                self.failed_event = not self.completed
        return True


class DiscussionCliRunner:
    kind = ""

    def __init__(self, profile: dict, source_root: str | Path):
        self.profile = dict(profile)
        self.source_root = Path(source_root).resolve()

    def run(self, request: RunnerRequest, emit, cancelled) -> RunnerResult:
        error = validate_request(request, self.source_root, self.profile)
        if error:
            return RunnerResult("failed", error=error, provider=self.profile.get("provider"))
        credential = (
            resolve_credential(self.profile, self.source_root)
            if self.kind in {"qwen_headless", "dsh_headless"}
            else None
        )
        if self.kind in {"qwen_headless", "dsh_headless"} and not credential:
            return RunnerResult(
                "failed", error="此配置的凭据引用当前不可用，未替换其他凭据。", provider=self.profile.get("provider")
            )
        started_at = time.monotonic()
        output = CliOutput(
            self.kind,
            emit,
            secrets=(credential,) if credential else (),
            expected_native_id=request.native_session_id,
            started_at=started_at,
        )
        try:
            if self.kind == "codex_exec":
                command = codex_command(self.profile, request)
            elif self.kind == "dsh_headless":
                request.work_dir.mkdir(parents=True, exist_ok=True)
                patch_path = request.work_dir / ".phoenix_dsh_readonly_patch.yaml"
                patch_path.write_text(dsh_patch_yaml(), encoding="utf-8")
                command = dsh_command(self.profile, request, patch_path=patch_path)
            else:
                command = qwen_command(self.profile, request)
            outcome = run_process(
                command,
                runtime_environment(self.profile, self.source_root, credential=credential, work_dir=request.work_dir),
                request,
                DISCUSSION_INSTRUCTION + request.prompt,
                output.consume,
                emit,
                cancelled,
            )
        except (ValueError, OSError):
            return RunnerResult(
                "failed", error="讨论程序配置无效，未使用备用模型或其他权限。", provider=self.profile.get("provider")
            )
        elapsed_ms = max(0, int(round((time.monotonic() - started_at) * 1000)))
        status = outcome["status"]
        error = outcome.get("reason", "")
        if status == "exited":
            if outcome["exit_code"] == 0 and output.completed and output.text.strip() and not output.failed_event:
                status = "completed"
            else:
                status = (
                    "failed" if outcome["exit_code"] not in {0, None} or output.failed_event else "dispatch_unknown"
                )
                # Do not persist native stderr: it can echo credential material or URLs.
                error = "原生讨论未返回有效完整回复，请核查鉴权、精确模型与额度；未自动重试。"
        return RunnerResult(
            status,
            text=output.text,
            native_session_id=output.native_session_id or request.native_session_id,
            actual_model=output.actual_model,
            provider=self.profile.get("provider"),
            usage=output.usage,
            error=error,
            exit_code=outcome.get("exit_code"),
            ttft_ms=output.ttft_ms,
            elapsed_ms=elapsed_ms,
            system_fingerprint=output.system_fingerprint,
        )


class CodexExecRunner(DiscussionCliRunner):
    kind = "codex_exec"


class QwenHeadlessRunner(DiscussionCliRunner):
    kind = "qwen_headless"


class DshHeadlessRunner(DiscussionCliRunner):
    kind = "dsh_headless"
