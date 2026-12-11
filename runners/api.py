"""A text-only Chat Completions transport with no tool execution path."""

from __future__ import annotations

import json
import queue
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .base import RunnerRequest, RunnerResult, clean_text, observed_model, usage_values, validate_request
from .profiles import resolve_credential, safe_endpoint

HTTP_ERRORS = {
    400: "供应商拒绝了讨论请求，请检查精确模型与上下文大小。",
    401: "讨论服务鉴权未通过。",
    402: "讨论服务账户余额或额度不足。",
    403: "当前凭据无权访问所选模型。",
    404: "精确模型或服务接口不可用，未自动替换模型。",
    429: "讨论服务限流或额度不足，未自动重试。",
}


def _request_options(profile: dict, *, reasoning_effort: str | None = None) -> dict:
    """Copy only explicitly frozen text-generation controls, never tool policy."""
    selected = {}
    if "request_options" in profile:
        options = profile["request_options"]
        if not isinstance(options, dict) or set(options) - {"thinking", "reasoning_effort", "max_tokens"}:
            raise ValueError("API request_options 仅允许 thinking、reasoning_effort 和 max_tokens。")
        if "thinking" in options:
            thinking = options["thinking"]
            if (not isinstance(thinking, dict) or set(thinking) != {"type"}
                    or not isinstance(thinking["type"], str) or thinking["type"] not in {"enabled", "disabled"}):
                raise ValueError("API thinking 必须是仅包含 type=enabled 或 disabled 的对象。")
            selected["thinking"] = {"type": thinking["type"]}
        if "reasoning_effort" in options:
            effort = options["reasoning_effort"]
            if not isinstance(effort, str) or effort not in {"none", "low", "high", "max"}:
                raise ValueError("API reasoning_effort 必须是 none、low、high 或 max。")
            selected["reasoning_effort"] = effort
        if "max_tokens" in options:
            limit = options["max_tokens"]
            if type(limit) is not int or not 1 <= limit <= 32768:
                raise ValueError("API max_tokens 必须是 1 到 32768 的整数。")
            selected["max_tokens"] = limit
        if (selected.get("thinking", {}).get("type") == "disabled"
                and selected.get("reasoning_effort") in {"low", "high", "max"}):
            raise ValueError("API thinking=disabled 与指定思考强度冲突。")
    if reasoning_effort is not None:
        raw_eff = str(reasoning_effort).strip().lower().replace("-", "_").replace(" ", "_")
        raw_eff = {
            "extra_high": "xhigh",
            "extrahigh": "xhigh",
            "med": "medium",
            "thinking_on": "on",
            "thinking_off": "off",
        }.get(raw_eff, raw_eff)
        reasoning_mode = str(profile.get("reasoning_mode") or "").strip().lower()
        disable_field = str(profile.get("disable_field") or "").strip().lower()
        is_bailian = str(profile.get("provider") or "").strip().lower() == "bailian_token_plan" or (
            ".maas.aliyuncs.com" in str(profile.get("base_url") or "").lower()
            or "dashscope.aliyuncs.com" in str(profile.get("base_url") or "").lower()
        )
        is_deepseek = "deepseek" in str(profile.get("provider") or "").lower() or "deepseek" in str(profile.get("model") or "").lower()
        if reasoning_mode in {"toggle", "toggle_locked"} or raw_eff in {"on", "off"}:
            if raw_eff == "off":
                if profile.get("can_disable_thinking") is False:
                    selected["enable_thinking"] = True
                else:
                    selected["enable_thinking"] = False
            elif raw_eff == "on":
                selected["enable_thinking"] = True
            else:
                # Graceful mapping if caller passed a tier label to a toggle-only model
                selected["enable_thinking"] = True
        elif is_bailian:
            if raw_eff not in {"low", "medium", "high", "xhigh", "max", "ultra", "persistent"}:
                raise ValueError("思考强度仅支持 low、medium、high、xhigh、max、ultra 或 persistent。")
            allowed_effs = profile.get("reasoning_efforts")
            mapped_eff = raw_eff
            if isinstance(allowed_effs, list) and allowed_effs:
                if mapped_eff not in allowed_effs:
                    if mapped_eff == "xhigh" and "max" in allowed_effs:
                        mapped_eff = "max"
                    elif mapped_eff == "max" and "xhigh" in allowed_effs:
                        mapped_eff = "xhigh"
            if profile.get("enable_thinking_extra") is True or disable_field == "enable_thinking":
                selected["enable_thinking"] = True
            if selected.get("thinking", {}).get("type") != "disabled":
                selected["reasoning_effort"] = mapped_eff
        elif is_deepseek:
            if raw_eff == "xhigh":
                mapped_eff = "max"
            elif raw_eff in {"low", "high", "max"}:
                mapped_eff = raw_eff
            else:
                raise ValueError("DeepSeek 思考强度仅支持 low、high 或 max。")
            if selected.get("thinking", {}).get("type") != "disabled":
                selected.setdefault("thinking", {"type": "enabled"})
                selected["reasoning_effort"] = mapped_eff
        else:
            if raw_eff not in {"low", "medium", "high", "xhigh", "max", "ultra", "persistent"}:
                raise ValueError("思考强度仅支持 low、medium、high、xhigh、max、ultra 或 persistent。")
            if selected.get("thinking", {}).get("type") != "disabled":
                selected["reasoning_effort"] = raw_eff
    return selected


class ApiChatRunner:
    def __init__(self, profile: dict, source_root: str | Path):
        self.profile = dict(profile)
        self.source_root = Path(source_root).resolve()

    def run(self, request: RunnerRequest, emit, cancelled) -> RunnerResult:
        error = validate_request(request, self.source_root, self.profile)
        if error:
            return RunnerResult("failed", error=error, provider=self.profile.get("provider"))
        try:
            options = _request_options(self.profile, reasoning_effort=request.reasoning_effort)
        except ValueError as failure:
            return RunnerResult("failed", error=str(failure), provider=self.profile.get("provider"))
        endpoint = safe_endpoint(self.profile.get("base_url"))
        credential = resolve_credential(self.profile, self.source_root)
        if not endpoint or not credential:
            return RunnerResult(
                "failed", error="服务地址或该配置的凭据引用不可用。", provider=self.profile.get("provider")
            )
        if cancelled():
            return RunnerResult("cancelled", error="请求发送前已取消。", provider=self.profile.get("provider"))
        messages = request.messages or [{"role": "user", "content": request.prompt}]
        if any(
            not isinstance(item, dict)
            or item.get("role") not in {"system", "user", "assistant"}
            or not isinstance(item.get("content"), str)
            or item.get("tool_calls")
            or item.get("function_call")
            for item in messages
        ):
            return RunnerResult(
                "failed", error="P2 仅允许纯文本讨论消息，不接受工具调用历史。", provider=self.profile.get("provider")
            )
        messages = [{"role": item["role"], "content": item["content"]} for item in messages]
        events = queue.Queue(maxsize=64)
        stopped = threading.Event()
        holder = {}
        request_started = time.monotonic()
        deadline = request_started + request.timeout_seconds
        deterministic_controls: dict[str, object] = {}
        if request.deterministic or request.seed is not None:
            deterministic_controls["temperature"] = 0
            if request.seed is not None and type(request.seed) is int:
                deterministic_controls["seed"] = request.seed
            elif request.deterministic:
                deterministic_controls["seed"] = 42
        # The public output limit bounds assistant text, not repeated SSE JSON
        # envelopes, reasoning or metadata. Those still have their own finite
        # transport budget and the existing per-line allocation limit.
        wire_limit = min(8 * 1024 * 1024, request.max_output_bytes * 16)

        def put(kind, value=None):
            while not stopped.is_set():
                try:
                    events.put((kind, value), timeout=0.05)
                    return
                except queue.Full:
                    pass

        def network():
            try:

                class NoRedirect(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self, *_args, **_kwargs):
                        return None

                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({}),
                    NoRedirect(),
                    urllib.request.HTTPSHandler(context=ssl.create_default_context()),
                )
                body = json.dumps(
                    {
                        "model": self.profile["model"],
                        "messages": messages,
                        "stream": True,
                        "stream_options": {"include_usage": True},
                        **options,
                        **deterministic_controls,
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                outgoing = urllib.request.Request(
                    endpoint + "/chat/completions",
                    data=body,
                    method="POST",
                    headers={
                        "Authorization": "Bearer " + credential,
                        "Content-Type": "application/json",
                        "Accept": "text/event-stream",
                    },
                )
                with opener.open(outgoing, timeout=min(request.timeout_seconds, 15)) as response:
                    holder["response"] = response
                    if response.status != 200:
                        put("http_error", response.status)
                        return
                    if "text/event-stream" not in response.headers.get("content-type", ""):
                        put("invalid_response")
                        return
                    wire_size = 0
                    while not stopped.is_set():
                        line = response.readline(request.max_output_bytes + 1)
                        if not line:
                            break
                        if len(line) > request.max_output_bytes:
                            put("line_limit")
                            return
                        wire_size += len(line)
                        if wire_size > wire_limit:
                            put("wire_limit")
                            return
                        put("line", line.decode("utf-8", errors="replace").rstrip("\r\n"))
                    put("eof")
            except urllib.error.HTTPError as failure:
                put("http_error", failure.code)
                failure.close()
            except Exception:
                # Native exceptions can contain URLs, headers, or vendor response bodies.
                put("network_unknown")

        def close_network():
            try:
                if holder.get("response"):
                    holder["response"].close()
                if holder.get("client"):
                    holder["client"].close()
            except Exception:
                pass

        threading.Thread(target=network, daemon=True).start()
        text_parts = []
        model = None
        usage = None
        system_fingerprint = None
        ttft_ms = None
        accepted = False
        done = False
        finished = False
        text_size = 0
        progress_parts = []
        progress_chars = 0
        last_progress_at = time.monotonic()

        def flush_progress(*, force=False):
            nonlocal progress_chars, last_progress_at
            current_time = time.monotonic()
            if not progress_parts or not (force or progress_chars >= 128 or current_time - last_progress_at >= 0.25):
                return
            body = "".join(progress_parts)
            progress_parts.clear()
            progress_chars = 0
            emit({"type": "assistant_delta", "text": clean_text(body, (credential,))})
            # Callback latency must not itself force the next tiny delta to
            # flush immediately; measure the next interval after persistence.
            last_progress_at = time.monotonic()

        status, error = "dispatch_unknown", "讨论请求的远端结果未知，未自动重试。"
        try:
            while True:
                if cancelled():
                    error = "已停止本地接收；供应商是否已停止未知。"
                    break
                if time.monotonic() >= deadline:
                    error = "讨论超时，供应商是否完成未知，未自动重试。"
                    break
                # Persist bounded progress rather than one synchronous database
                # write per tiny provider delta. Final response assembly remains
                # independent and retains every accepted byte in original order.
                flush_progress()
                try:
                    kind, value = events.get(timeout=0.05)
                except queue.Empty:
                    continue
                if kind == "http_error":
                    status = "failed" if value < 500 else "dispatch_unknown"
                    error = HTTP_ERRORS.get(value, "供应商未返回可用讨论结果，未自动重试。")
                    break
                if kind in {"invalid_response", "network_unknown"}:
                    error = "未取得有效完整讨论响应，供应商处理状态未知。"
                    break
                if kind == "line_limit":
                    error = "讨论传输单行达到上限，远端结果未知。"
                    break
                if kind == "wire_limit":
                    error = "讨论传输累计达到上限，远端结果未知。"
                    break
                if kind == "eof":
                    status = "completed" if done and finished and text_parts else "dispatch_unknown"
                    error = "" if status == "completed" else "讨论响应中断或内容为空，不能标记完成。"
                    break
                if not value.startswith("data:"):
                    continue
                payload = value[5:].strip()
                if payload == "[DONE]":
                    done = True
                    continue
                try:
                    data = json.loads(payload)
                except (ValueError, TypeError):
                    error = "讨论流格式无效，远端结果未知。"
                    break
                if not isinstance(data, dict) or data.get("error"):
                    error = "供应商返回讨论错误，未将其正文写入日志。"
                    status = "failed"
                    break
                model = observed_model(data.get("model")) or model
                fp_raw = data.get("system_fingerprint")
                if isinstance(fp_raw, str) and fp_raw.strip() and len(fp_raw) <= 128 and not system_fingerprint:
                    system_fingerprint = clean_text(fp_raw.strip(), (credential,))
                observed_usage = usage_values(data.get("usage"))
                if observed_usage:
                    usage = observed_usage
                    emit({"type": "usage.updated", "usage": usage})
                choices = data.get("choices") or []
                if not isinstance(choices, list):
                    break
                stream_invalid = False
                for choice in choices:
                    if not isinstance(choice, dict):
                        status, error = "dispatch_unknown", "讨论流结构无效，远端处理结果未知。"
                        stream_invalid = True
                        break
                    delta = choice.get("delta") or {}
                    if not isinstance(delta, dict):
                        status, error = "dispatch_unknown", "讨论流结构无效，远端处理结果未知。"
                        stream_invalid = True
                        break
                    if (
                        delta.get("tool_calls")
                        or delta.get("function_call")
                        or choice.get("finish_reason") in {"tool_calls", "function_call"}
                    ):
                        status, error = "failed", "供应商返回工具调用；P2 不执行工具，已终止本轮。"
                        stream_invalid = True
                        break
                    if ttft_ms is None and any(
                        isinstance(delta.get(k), str) and delta.get(k)
                        for k in ("content", "reasoning_content", "reasoning")
                    ):
                        ttft_ms = max(0, int(round((time.monotonic() - request_started) * 1000)))
                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        content_size = len(content.encode("utf-8"))
                        if text_size + content_size > request.max_output_bytes:
                            error = "讨论正文达到上限，远端结果未知。"
                            stream_invalid = True
                            break
                        text_size += content_size
                        text_parts.append(content)
                        if not accepted:
                            accepted = True
                            emit({"type": "run.started", "reason": "assistant_output_observed"})
                        progress_parts.append(content)
                        progress_chars += len(content)
                        flush_progress()
                    if choice.get("finish_reason") == "stop":
                        finished = True
                if stream_invalid:
                    break
        finally:
            stopped.set()
            threading.Thread(target=close_network, daemon=True).start()
            # Preserve the last legal partial observation on EOF, limit, tool
            # rejection or cancellation without treating it as a completion.
            flush_progress(force=True)
        elapsed_ms = max(0, int(round((time.monotonic() - request_started) * 1000)))
        return RunnerResult(
            status,
            text=clean_text("".join(text_parts), (credential,)),
            actual_model=model,
            provider=self.profile.get("provider"),
            usage=usage,
            error=error,
            ttft_ms=ttft_ms,
            elapsed_ms=elapsed_ms,
            system_fingerprint=system_fingerprint,
        )
