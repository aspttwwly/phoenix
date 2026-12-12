"""Official Google Antigravity CLI (agy) headless runner for Gemini models.

Uses the user's sanctioned Antigravity CLI OAuth session (`agy.exe`) in sandboxed
plan mode (`--mode plan --sandbox --output-format json`) with stdin piping so
large multi-file research prompts work reliably on Windows without shell length limits.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .base import (
    DISCUSSION_INSTRUCTION,
    RunnerRequest,
    RunnerResult,
    clean_text,
    observed_model,
    usage_values,
    validate_request,
)
from .cli import _REASONING_OPTION_META, normalize_reasoning_effort
from .process import run_process

_EFFORT_SUFFIX_RE = re.compile(r"^(?P<base>.+)-(?P<effort>minimal|low|medium|high|xhigh|max)$", re.I)

_GEMINI_FAMILY_ORDER = {
    "neon": 0,
    "hydrogen": 1,
    "carbon": 2,
    "pro": 3,
    "flash": 4,
}

_DEFAULT_GEMINI_SPECS: list[dict[str, Any]] = [
    {
        "base_id": "gemini-4-neon",
        "display_name": "Gemini 4 Neon",
        "efforts": ["low", "medium", "high", "xhigh"],
        "effort_slugs": {
            "low": "gemini-4-neon-low",
            "medium": "gemini-4-neon-medium",
            "high": "gemini-4-neon-high",
            "xhigh": "gemini-4-neon-xhigh",
        },
    },
    {
        "base_id": "gemini-4-hydrogen",
        "display_name": "Gemini 4 Hydrogen",
        "efforts": ["low", "medium", "high", "xhigh"],
        "effort_slugs": {
            "low": "gemini-4-hydrogen-low",
            "medium": "gemini-4-hydrogen-medium",
            "high": "gemini-4-hydrogen-high",
            "xhigh": "gemini-4-hydrogen-xhigh",
        },
    },
    {
        "base_id": "gemini-4-carbon",
        "display_name": "Gemini 4 Carbon",
        "efforts": ["low", "medium", "high"],
        "effort_slugs": {
            "low": "gemini-4-carbon-low",
            "medium": "gemini-4-carbon-medium",
            "high": "gemini-4-carbon-high",
        },
    },
]


def find_agy_binary() -> str | None:
    """Locate the official Antigravity CLI binary (`agy` / `agy.exe`)."""
    on_path = shutil.which("agy")
    if on_path and Path(on_path).is_file():
        return str(Path(on_path).resolve())
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe",
            Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
            Path.home() / ".local" / "bin" / "agy.exe",
        ]
        for cand in candidates:
            if cand.is_file():
                return str(cand.resolve())
    else:
        for cand in (Path.home() / ".local" / "bin" / "agy", Path("/usr/local/bin/agy")):
            if cand.is_file():
                return str(cand.resolve())
    return None


def _version_tuple(text: str) -> tuple[int, ...]:
    nums = [int(m) for m in re.findall(r"\d+", str(text or ""))]
    return tuple((nums + [0, 0, 0, 0])[:4])


def _gemini_sort_key(base_id: str) -> tuple[tuple[int, ...], int, str]:
    low = base_id.lower()
    neg_ver = tuple(-v for v in _version_tuple(low))
    fam = 9
    for tok, rank in _GEMINI_FAMILY_ORDER.items():
        if tok in low:
            fam = rank
            break
    return (neg_ver, fam, low)


def parse_agy_models_output(raw_stdout: str) -> list[dict[str, Any]]:
    """Parse `agy models` TSV output into grouped Gemini models with per-effort slug maps.

    Strictly includes Gemini models only (excludes Claude and internal orchestrator aliases).
    """
    grouped: dict[str, dict[str, Any]] = {}
    effort_order = ["low", "medium", "high", "xhigh", "max"]
    for raw_line in (raw_stdout or "").splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("fetching ") or "\t" not in line:
            continue
        slug, label = line.split("\t", 1)
        slug = slug.strip()
        label = label.strip()
        low = slug.lower()
        if not low.startswith("gemini-"):
            continue
        if "orchestrator" in low:
            continue
        match = _EFFORT_SUFFIX_RE.match(slug)
        if match:
            base_id = match.group("base")
            eff = match.group("effort").lower()
            clean_label = re.sub(r"\s*\((?:Minimal|Low|Medium|High|XHigh|Max)\)\s*$", "", label, flags=re.I).strip() or base_id
            entry = grouped.setdefault(
                base_id,
                {"base_id": base_id, "display_name": clean_label, "effort_slugs": {}},
            )
            if eff in _REASONING_OPTION_META:
                entry["effort_slugs"][eff] = slug
        else:
            entry = grouped.setdefault(
                slug,
                {"base_id": slug, "display_name": label or slug, "effort_slugs": {}},
            )
            entry.setdefault("direct_slug", slug)

    results: list[dict[str, Any]] = []
    for base_id in sorted(grouped.keys(), key=_gemini_sort_key):
        entry = grouped[base_id]
        eslugs = entry["effort_slugs"]
        effs = [e for e in effort_order if e in eslugs]
        if not effs:
            effs = ["low", "medium", "high", "xhigh"]
        results.append(
            {
                "base_id": base_id,
                "display_name": entry["display_name"],
                "efforts": effs,
                "effort_slugs": eslugs,
            }
        )
    return results


def list_agy_gemini_models(agy_exe: str | None, *, timeout_seconds: float = 8.0) -> tuple[list[dict[str, Any]] | None, int]:
    """Run zero-token `agy models` to fetch currently available Antigravity Gemini models."""
    if not agy_exe or not Path(agy_exe).is_file():
        return None, 0
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [agy_exe, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        dt = int(round((time.perf_counter() - t0) * 1000))
        if proc.returncode != 0:
            return None, dt
        parsed = parse_agy_models_output(proc.stdout or "")
        return (parsed if parsed else None), dt
    except Exception:
        dt = int(round((time.perf_counter() - t0) * 1000))
        return None, dt


def default_agy_gemini_specs() -> list[dict[str, Any]]:
    return [dict(item, effort_slugs=dict(item["effort_slugs"]), efforts=list(item["efforts"])) for item in _DEFAULT_GEMINI_SPECS]


def _resolve_agy_model_slug(profile: dict, reasoning_effort: str | None) -> tuple[str, str]:
    base_model = str(profile.get("model") or "gemini-4-neon").strip()
    effort_slugs = profile.get("agy_effort_slugs") if isinstance(profile.get("agy_effort_slugs"), dict) else {}
    allowed = list(profile.get("reasoning_efforts") or list(effort_slugs.keys()) or ["low", "medium", "high", "xhigh"])
    default_eff = str(profile.get("default_reasoning_effort") or ("xhigh" if "xhigh" in allowed else allowed[-1]))
    resolved_eff = normalize_reasoning_effort(reasoning_effort, allowed=allowed, default=default_eff)
    target_slug = str(effort_slugs.get(resolved_eff) or base_model)
    return target_slug, resolved_eff


def agy_command(profile: dict, request: RunnerRequest) -> tuple[list[str], str, str]:
    target_slug, resolved_eff = _resolve_agy_model_slug(profile, request.reasoning_effort)
    exe = str(profile.get("executable") or find_agy_binary() or "")
    if not exe:
        raise ValueError("未检测到本机 Antigravity CLI（agy.exe）。")
    cmd = [
        exe,
        "--model",
        target_slug,
        "--mode",
        "plan",
        "--sandbox",
        "--output-format",
        "json",
        "--print-timeout",
        f"{max(30, int(request.timeout_seconds))}s",
    ]
    # Pass --effort explicitly when the target model doesn't already encode the effort suffix
    if not _EFFORT_SUFFIX_RE.match(target_slug):
        cmd.extend(["--effort", resolved_eff])
    return cmd, target_slug, resolved_eff


def _format_agy_prompt(request: RunnerRequest) -> str:
    if request.messages and len(request.messages) > 1:
        chunks = []
        for msg in request.messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "user").upper()
            content = str(msg.get("content") or "").strip()
            if content:
                chunks.append(f"[{role}]\n{content}")
        body = "\n\n".join(chunks)
    else:
        body = request.prompt
    return DISCUSSION_INSTRUCTION + body + "\n"


def _agy_environment() -> dict[str, str]:
    keep = {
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
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    }
    env = {k: v for k, v in os.environ.items() if k in keep}
    env.update({"NO_COLOR": "1", "CI": "1", "PYTHONIOENCODING": "utf-8"})
    return env


def _parse_agy_usage(raw_usage: Any) -> dict[str, int] | None:
    if not isinstance(raw_usage, dict):
        return None
    mapped: dict[str, int] = {}
    if isinstance(raw_usage.get("input_tokens"), int):
        mapped["input_tokens"] = raw_usage["input_tokens"]
    if isinstance(raw_usage.get("output_tokens"), int):
        mapped["output_tokens"] = raw_usage["output_tokens"]
    if isinstance(raw_usage.get("thinking_tokens"), int):
        mapped["reasoning_tokens"] = raw_usage["thinking_tokens"]
    if isinstance(raw_usage.get("cache_read_tokens"), int):
        mapped["cached_input_tokens"] = raw_usage["cache_read_tokens"]
    if isinstance(raw_usage.get("total_tokens"), int):
        mapped["total_tokens"] = raw_usage["total_tokens"]
    return usage_values(mapped) or (mapped or None)


class AgyCliRunner:
    """Headless discussion-only runner for Google Antigravity CLI (`agy.exe`) Gemini models."""

    def __init__(self, profile: dict, source_root: str | Path):
        self.profile = dict(profile)
        self.source_root = Path(source_root).resolve()

    def run(self, request: RunnerRequest, emit, cancelled) -> RunnerResult:
        error = validate_request(request, self.source_root, self.profile)
        if error:
            return RunnerResult("failed", error=error, provider=self.profile.get("provider"))
        try:
            command, target_slug, _resolved_eff = agy_command(self.profile, request)
        except ValueError as exc:
            return RunnerResult("failed", error=str(exc), provider=self.profile.get("provider"))

        started = time.monotonic()
        stdout_lines: list[str] = []

        def on_line(line: str) -> bool:
            stdout_lines.append(line)
            return True

        outcome = run_process(
            command,
            _agy_environment(),
            request,
            _format_agy_prompt(request),
            on_line,
            emit,
            cancelled,
        )
        elapsed_ms = max(0, int(round((time.monotonic() - started) * 1000)))
        if outcome["status"] in {"cancelled", "dispatch_unknown"}:
            return RunnerResult(
                outcome["status"],
                error=outcome.get("reason") or "Antigravity CLI 执行中断。",
                provider=self.profile.get("provider"),
                exit_code=outcome.get("exit_code"),
                elapsed_ms=elapsed_ms,
            )

        raw_out = "\n".join(stdout_lines).strip()
        payload: dict[str, Any] | None = None
        # Extract the final JSON object emitted by `agy --output-format json`
        if raw_out:
            try:
                cand = json.loads(raw_out)
                if isinstance(cand, dict):
                    payload = cand
            except ValueError:
                for line in reversed(stdout_lines):
                    s = line.strip()
                    if s.startswith("{") and s.endswith("}"):
                        try:
                            cand = json.loads(s)
                            if isinstance(cand, dict):
                                payload = cand
                                break
                        except ValueError:
                            continue

        if payload is None:
            err_diag = clean_text(outcome.get("stderr", b"").decode("utf-8", errors="replace"))[:400]
            return RunnerResult(
                "failed",
                error=err_diag or "Antigravity CLI 未返回可解析的 JSON 结果。",
                provider=self.profile.get("provider"),
                exit_code=outcome.get("exit_code"),
                elapsed_ms=elapsed_ms,
            )

        status = str(payload.get("status") or "").upper()
        response_text = str(payload.get("response") or "").strip()
        usage = _parse_agy_usage(payload.get("usage"))
        conv_id = str(payload.get("conversation_id") or "").strip() or None
        if status != "SUCCESS" or not response_text:
            err_msg = str(payload.get("error") or "").strip() or clean_text(
                outcome.get("stderr", b"").decode("utf-8", errors="replace")
            )[:400]
            return RunnerResult(
                "failed",
                error=err_msg or f"Antigravity CLI 返回异常状态：{status or 'UNKNOWN'}",
                native_session_id=conv_id,
                actual_model=observed_model(target_slug),
                usage=usage,
                provider=self.profile.get("provider"),
                exit_code=outcome.get("exit_code"),
                elapsed_ms=elapsed_ms,
            )

        emit({"type": "assistant.delta", "text": response_text})
        if usage:
            emit({"type": "usage.updated", "usage": usage})
        return RunnerResult(
            "completed",
            text=clean_text(response_text),
            native_session_id=conv_id,
            actual_model=observed_model(target_slug),
            usage=usage,
            provider=self.profile.get("provider"),
            exit_code=outcome.get("exit_code"),
            elapsed_ms=elapsed_ms,
        )
