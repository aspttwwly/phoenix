"""Whitelist local routing metadata; credentials are resolved only at dispatch."""

from __future__ import annotations

import functools
import hashlib
import importlib.util
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from deepseek_model_policy import DEEPSEEK_FLASH_MODEL_ID, deepseek_model_block_reason

from .base import MODEL_PATTERN

POLICY_VERSION = "phoenix_discussion_only_v1"
PUBLIC_FIELDS = {
    "profile_id",
    "label",
    "runner",
    "model",
    "provider",
    "roles",
    "enabled",
    "blocked_reasons",
    "capabilities",
    "fingerprint",
    "request_options",
    "client_name",
    "route_kind",
    "dispatch_mode",
    "manual_handoff_supported",
    "new_session_handoff",
    "resume_native_session",
    "actual_model_reporting",
}
CODEX_NON_EXECUTING_TOOLS = frozenset({"request_user_input", "message_user"})
DSH_DISABLED_PLUGINS = (
    "tool-bash",
    "tool-pwsh",
    "tool-jobs",
    "tool-fs",
    "tool-fs-search",
    "tool-working-directory",
    "tool-skill",
    "tool-agent-team",
    "tool-subagent-control",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-workflow",
    "tool-todo",
    "tool-goal",
    "tool-web",
    "session-title-llm",
    "otel",
    "session-telemetry-otel",
)
QWEN_EXCLUDED_TOOLS = (
    "read_file",
    "edit",
    "notebook_edit",
    "run_shell_command",
    "get_goal",
    "update_goal",
    "propose_goal",
    "exec",
    "write_file",
    "agent",
    "tool_search",
    "tool_call",
    "skill",
    "enter_plan_mode",
    "exit_plan_mode",
    "enter_worktree",
    "exit_worktree",
    "send_message",
    "list_agents",
    "task_stop",
    "structured_output",
    "record_source",
    "report_findings",
    "read_mcp_resource",
    "search_memory",
    "cron_list",
    "cron_delete",
    "autofix_pr",
    "web_fetch",
    "record_artifact",
    "cron_create",
    "loop_wakeup",
    "manage_memory",
)
CODEX_CONFIG = (
    # Built-in `openai` entries ignore overrides in 0.157. Use the same native
    # auth/backend semantics under an explicit alias so retry limits take effect.
    'model_provider="phoenix_openai_discussion"',
    'model_providers.phoenix_openai_discussion={name="OpenAI",wire_api="responses",'
    "requires_openai_auth=true,supports_websockets=true,request_max_retries=0,stream_max_retries=0}",
    'approval_policy="never"',
    'web_search="disabled"',
    "mcp_servers={}",
    "project_doc_max_bytes=0",
    "project_doc_fallback_filenames=[]",
    "notify=[]",
    "features.shell_tool=false",
    "features.apps=false",
    "features.plugins=false",
    "features.remote_plugin=false",
    "features.hooks=false",
    "features.multi_agent=false",
    "features.multi_agent_v2=false",
    "features.goals=false",
    "features.browser_use=false",
    "features.browser_use_external=false",
    "features.computer_use=false",
    "features.image_generation=false",
    "features.view_image=false",
    "features.workspace_dependencies=false",
    "features.skill_search=false",
    "features.skill_mcp_dependency_install=false",
    "features.skip_host_skill_discovery=true",
    "features.code_mode_host=false",
    "features.tool_suggest=false",
    "features.enable_request_compression=false",
    "features.unbounded_connection_retries=false",
)


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def safe_endpoint(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            return None
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        ):
            return None
        return value.rstrip("/")
    except ValueError:
        return None


def _env(name: object) -> str | None:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name):
        return None
    value = os.environ.get(name)
    if value:
        return value
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value, kind = winreg.QueryValueEx(key, name)
            if kind in {winreg.REG_SZ, winreg.REG_EXPAND_SZ} and isinstance(value, str) and value:
                return os.path.expandvars(value) if kind == winreg.REG_EXPAND_SZ else value
        except (OSError, ImportError):
            pass
    return None


def resolve_credential(profile: dict, source_root: Path) -> str | None:
    """Return an in-memory secret; callers must never persist this return value."""
    ref = profile.get("credential_ref") or {}
    kind = ref.get("kind")
    if kind == "environment":
        return _env(ref.get("name"))
    if kind == "committee_provider":
        data = _json(source_root / "committee_config.json")
        provider = data.get("providers", {}).get(ref.get("provider"), {})
        if not isinstance(provider, dict):
            return None
        value = _env(provider.get("api_key_env"))
        if value:
            return value
        source_file = provider.get("api_key_file")
        if isinstance(source_file, str) and source_file:
            path = Path(source_file)
            path = path if path.is_absolute() else source_root / path
            try:
                if path.stat().st_size <= 16384:
                    return path.read_text(encoding="utf-8-sig").strip() or None
            except (OSError, UnicodeError):
                pass
        value = provider.get("api_key")
        return value if isinstance(value, str) and value.strip() else None
    if kind == "qwen_model":
        data = _json(Path(ref["source"]))
        name = ref.get("env_key")
        value = _env(name)
        if value:
            return value
        configured_env = data.get("env", {})
        if isinstance(name, str) and isinstance(configured_env, dict):
            value = configured_env.get(name)
            if isinstance(value, str) and value:
                return value
        models = data.get("modelProviders", {}).get(ref.get("provider"), [])
        if isinstance(models, dict):
            models = models.get("models", [])
        model = next((item for item in models if isinstance(item, dict) and item.get("id") == ref.get("model")), {})
        value = model.get("apiKey")
        return value if isinstance(value, str) and value else None
    if kind == "agy_oauth":
        return "agy-oauth-session"
    if kind == "ollama_local":
        return "ollama-local"
    if kind == "bailian_token_plan":
        env_name = str(ref.get("env_key") or "BAILIAN_TOKEN_PLAN_API_KEY")
        value = _env(env_name)
        if value:
            return value
        qwen_home = Path(os.environ.get("QWEN_HOME") or (Path.home() / ".qwen"))
        for candidate_path in (qwen_home / "settings.json", source_root / ".qwen" / "settings.json"):
            data = _json(candidate_path)
            configured_env = data.get("env", {})
            if isinstance(configured_env, dict):
                v = configured_env.get(env_name)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        return None
    if kind == "dsh_native":
        value = _env("DEEPSEEK_API_KEY")
        if value:
            return value
        dsh_home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
        cred_file = dsh_home / ".credentials.yaml"
        try:
            if cred_file.is_file() and cred_file.stat().st_size <= 131072:
                in_refs = False
                for raw_line in cred_file.read_text(encoding="utf-8-sig").splitlines():
                    if raw_line.startswith("refs:"):
                        in_refs = True
                        continue
                    if in_refs:
                        if raw_line and not raw_line.startswith(" "):
                            break
                        match = re.match(r"^\s+DEEPSEEK_API_KEY:\s*(.+?)\s*$", raw_line)
                        if match:
                            candidate = match.group(1).strip().strip('"').strip("'")
                            if candidate:
                                return candidate
        except (OSError, UnicodeError):
            pass
        return None
    return None


@functools.lru_cache(maxsize=64)
def _installed_hash(path: str, size: int, mtime_ns: int) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_identity(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        item = Path(path)
        stat = item.stat()
        # Installed executables/entry points contain no account credentials.
        return {
            "path": str(item.resolve()),
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "sha256": _installed_hash(str(item.resolve()), stat.st_size, stat.st_mtime_ns),
        }
    except OSError:
        return None


def _codex_desktop_binary() -> str | None:
    """Locate the newest installed OpenAI Codex Desktop bundled codex.exe in <1ms via Windows registry."""
    if os.name != "nt":
        return None
    try:
        import winreg

        base = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
        candidates: list[tuple[tuple[int, ...], str]] = []
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as root:
            idx = 0
            while True:
                try:
                    pkg_name = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                if not pkg_name.startswith("OpenAI.Codex_"):
                    continue
                try:
                    with winreg.OpenKey(root, pkg_name) as sub:
                        loc, _ = winreg.QueryValueEx(sub, "PackageRootFolder")
                except OSError:
                    continue
                exe = Path(str(loc)) / "app" / "resources" / "codex.exe"
                if exe.is_file():
                    ver = tuple(int(n) for n in re.findall(r"\d+", pkg_name)[:4])
                    candidates.append((ver, str(exe)))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            return candidates[0][1]
    except (OSError, ImportError, ValueError):
        pass
    return None


def _runtime_paths() -> tuple[str | None, str | None, str | None]:
    if os.name == "nt":
        codex = _codex_desktop_binary()
        if not codex:
            npm = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@openai" / "codex"
            binaries = list(npm.glob("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"))
            codex = str(binaries[0]) if binaries else None
        qwen_root = Path(os.environ.get("LOCALAPPDATA", "")) / "qwen-code" / "qwen-code"
        node = qwen_root / "node" / "node.exe"
        entry = qwen_root / "lib" / "cli.js"
        if node.is_file() and entry.is_file():
            return codex, str(node), str(entry)
        npm_qwen_entry = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@qwen-code" / "qwen-code" / "cli.js"
        sys_node = shutil.which("node")
        return (
            codex,
            sys_node if sys_node and Path(sys_node).is_file() else None,
            str(npm_qwen_entry) if npm_qwen_entry.is_file() else None,
        )
    return shutil.which("codex"), shutil.which("node"), None


def _dsh_runtime_paths() -> tuple[str | None, str | None, str | None]:
    """Return (executable, entry_archive, entry_cli) for DeepSeek Harness headless CLI."""
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DeepSeek Harness"
        exe = root / "DeepSeek Harness.exe"
        asar = root / "resources" / "app.asar"
        cli = asar / "dsh" / "node_modules" / "@deepseek-ai" / "dsh-desktop-host" / "lib" / "cli.js"
        if exe.is_file() and asar.is_file():
            return str(exe), str(asar), str(cli)
    return None, None, None


def _antigravity_runtime_info() -> dict:
    """Factually check whether a supported external Antigravity CLI/SDK exists on this host."""
    agy_cli = shutil.which("agy")
    sdk_installed = importlib.util.find_spec("google.antigravity") is not None
    desktop_exe = None
    if os.name == "nt":
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "antigravity" / "Antigravity.exe"
        if candidate.is_file():
            desktop_exe = str(candidate)
    reasons = []
    if not agy_cli:
        reasons.append("本机未安装 Antigravity 命令行工具（agy），无受支持的无头外部派发入口")
    if not sdk_installed:
        reasons.append("本机未安装 google-antigravity Python SDK，无法从外部进程创建会话并收回模型正文")
    if desktop_exe:
        reasons.append("本机仅检测到桌面端 Antigravity.exe（内置 ConversationService 仅对活跃代理会话注入临时 CSRF，且不提供外部正文回收）；当前开放「人工接手 / 复制接手指令」")
    else:
        reasons.append("未检测到本机 Antigravity 客户端；当前仅支持「人工接手 / 复制接手指令」")
    return {
        "agy_cli": agy_cli,
        "sdk_installed": sdk_installed,
        "desktop_exe": desktop_exe,
        "external_dispatch_supported": False,
        "blocked_reasons": reasons,
    }


def permission_subject(profile: dict) -> str:
    subject = {
        key: profile.get(key)
        for key in (
            "runner",
            "model",
            "provider",
            "base_url",
            "protocol",
            "credential_ref",
            "runtime_identity",
            "permission_policy",
        )
    }
    # A Codex network change invalidates only its own permission proof/session.
    if profile.get("runner") == "codex_exec":
        subject["codex_network_policy"] = profile.get("codex_network_policy")
    if profile.get("runner") == "api_chat" and "request_options" in profile:
        subject["request_options"] = profile["request_options"]
    return _digest(subject)


def _codex_settings() -> tuple[str | None, bool]:
    """Read only the model and system-proxy opt-in from the native configuration."""
    model = _env("PHOENIX_CODEX_MODEL")
    respect_system_proxy = False
    try:
        import tomllib

        config_path = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) / "config.toml"
        with config_path.open("rb") as stream:
            config = tomllib.load(stream)
        if not model and isinstance(config.get("model"), str):
            model = config["model"]
        features = config.get("features", {})
        if isinstance(features, dict):
            respect_system_proxy = features.get("respect_system_proxy") is True
    except (OSError, ValueError, ImportError):
        pass
    return model, respect_system_proxy


def _finish(profile: dict, source_root: Path) -> dict:
    runner = profile["runner"]
    profile.setdefault(
        "client_name",
        {
            "codex_exec": "Codex",
            "qwen_headless": "Qwen Code",
            "dsh_headless": "DeepSeek Harness",
            "api_chat": "Direct API",
            "manual_handoff": "Antigravity",
        }.get(runner, runner),
    )
    profile.setdefault(
        "route_kind",
        "manual_handoff" if runner == "manual_handoff" else "direct_api" if runner == "api_chat" else "native_client",
    )
    profile.setdefault("dispatch_mode", "manual_handoff" if runner == "manual_handoff" else "automatic")
    profile.setdefault("manual_handoff_supported", runner == "manual_handoff")
    profile.setdefault("new_session_handoff", "manual_only" if runner == "manual_handoff" else "supported")
    profile.setdefault(
        "resume_native_session",
        "phoenix_created_headless_only"
        if runner in {"codex_exec", "qwen_headless", "dsh_headless"}
        else "unsupported",
    )
    profile.setdefault(
        "actual_model_reporting",
        "reported_by_client"
        if runner in {"qwen_headless", "api_chat"}
        else "unconfirmed_by_cli"
        if runner in {"codex_exec", "dsh_headless"}
        else "manual_report",
    )
    profile["permission_policy"] = POLICY_VERSION
    if runner == "manual_handoff":
        info = _antigravity_runtime_info()
        profile["runtime_identity"] = {
            "executable": _file_identity(info.get("desktop_exe")),
            "entry": None,
            "agy_cli": bool(info.get("agy_cli")),
            "python_sdk": bool(info.get("sdk_installed")),
        }
        subject = permission_subject(profile)
        profile["capabilities"] = {
            "read_only": "unsupported",
            "streaming": "unsupported",
            "live_input": "unsupported",
            "resume": "unsupported",
            "model_call": "unsupported",
            "authentication": "unverified",
            "execution": "unsupported",
            "message_ack": "unsupported",
        }
        profile["blocked_reasons"] = list(profile.get("blocked_reasons") or info["blocked_reasons"])
        profile["enabled"] = False
        profile["fingerprint"] = _digest(
            {"permission_subject": subject, "roles": profile["roles"], "credential_configured": False}
        )
        return profile

    entry_identity_path = profile.get("entry_archive") if runner == "dsh_headless" else profile.get("entry")
    profile["runtime_identity"] = {
        "executable": _file_identity(profile.get("executable")),
        "entry": _file_identity(entry_identity_path),
    }
    if runner == "qwen_headless" and profile.get("entry"):
        entry_dir = Path(profile["entry"]).parent
        package = entry_dir / "package.json"
        if not package.is_file():
            package = entry_dir.parent / "package.json"
        profile["runtime_identity"]["version"] = _json(package).get("version")
        # The entry point imports versioned chunks; include that inventory in the proof.
        chunks = entry_dir / "chunks"
        try:
            profile["runtime_identity"]["chunks"] = _digest(
                [(path.name, path.stat().st_size, path.stat().st_mtime_ns) for path in sorted(chunks.glob("*.js"))]
            )
        except OSError:
            profile["runtime_identity"]["chunks"] = None
    if runner == "codex_exec":
        policy = CODEX_CONFIG
    elif runner == "dsh_headless":
        policy = DSH_DISABLED_PLUGINS
    elif runner == "agy_cli":
        policy = ("--mode=plan", "--sandbox", "--output-format=json")
    else:
        policy = QWEN_EXCLUDED_TOOLS
    profile["runtime_identity"]["policy"] = _digest(list(policy))
    subject = permission_subject(profile)
    if runner == "api_chat":
        verified = True  # No tool executor is present; tool calls are rejected in the response parser.
    else:
        proof = _json(source_root / "collaboration_data" / "runner_probes" / (profile["profile_id"] + ".json"))
        tools_safe = proof.get("tools_empty") is True or (
            runner == "codex_exec"
            and proof.get("non_executing_tools_only") is True
            and set(proof.get("observed_tools") or []) <= CODEX_NON_EXECUTING_TOOLS
        )
        verified = (
            proof.get("permission_subject") == subject
            and proof.get("read_only") == "supported"
            and tools_safe
        )
    reasons = []
    model_block = deepseek_model_block_reason(
        profile.get("model"),
        provider_name=str(profile.get("provider") or ""),
        base_url=str(profile.get("base_url") or ""),
    )
    if model_block:
        reasons.append(model_block)
    if not MODEL_PATTERN.fullmatch(str(profile.get("model") or "")):
        reasons.append("未配置精确模型 ID；不会自动替换模型")
    if runner != "api_chat" and not profile["runtime_identity"]["executable"]:
        reasons.append("未发现可直接运行的原生程序")
    if runner == "qwen_headless" and not profile["runtime_identity"]["entry"]:
        reasons.append("未发现 Qwen Code 入口")
    if runner == "dsh_headless" and not profile["runtime_identity"]["entry"]:
        reasons.append("未发现 DeepSeek Harness CLI 入口")
    if runner not in {"codex_exec", "dsh_headless", "agy_cli"} and not safe_endpoint(profile.get("base_url")):
        reasons.append("服务地址未配置或包含不允许的凭据/查询参数")
    if not verified:
        reasons.append("讨论权限尚未通过当前模型与程序版本的本机离线核验")
    if runner == "codex_exec":
        auth_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        auth_present = (auth_home / "auth.json").is_file() or bool(_env("OPENAI_API_KEY"))
    else:
        auth_present = bool(resolve_credential(profile, source_root))
    if not auth_present:
        reasons.append("当前凭据引用未配置；未读取其他产品的凭据替代")
    profile["capabilities"] = {
        "read_only": "supported" if verified else "unverified",
        "streaming": "supported",
        "live_input": "unsupported",
        "resume": "supported" if runner != "api_chat" else "unsupported",
        "model_call": "unverified",
        "authentication": "unverified",
        "execution": "unsupported",
        "message_ack": "unsupported",
    }
    profile["blocked_reasons"] = reasons
    profile["enabled"] = not reasons
    profile["fingerprint"] = _digest(
        {"permission_subject": subject, "roles": profile["roles"], "credential_configured": auth_present}
    )
    return profile


def load_profiles(source_root: str | Path) -> list[dict]:
    root = Path(source_root).resolve()
    codex, qwen_node, qwen_entry = _runtime_paths()
    dsh_exe, dsh_asar, dsh_cli = _dsh_runtime_paths()
    model, respect_system_proxy = _codex_settings()
    profiles = [
        {
            "profile_id": "codex-discussion",
            "label": "Codex · 规划与验收讨论",
            "client_name": "Codex",
            "route_kind": "native_client",
            "runner": "codex_exec",
            "roles": ["planner", "acceptor"],
            "model": model,
            "provider": "codex",
            "executable": codex,
            "credential_ref": {"kind": "native_codex"},
            "codex_network_policy": {
                "respect_system_proxy": respect_system_proxy,
                "unbounded_connection_retries": False,
                "provider_alias": "phoenix_openai_discussion",
                "request_max_retries": 0,
                "stream_max_retries": 0,
            },
        }
    ]
    # The EX01 project explicitly selected GPT-6 Sol. Keep the native default
    # profile and existing sessions unchanged; a new profile has its own
    # model-bound permission proof and creates independent role sessions.
    profiles.append(
        {
            **profiles[0],
            "profile_id": "codex-sol-discussion",
            "label": "GPT-6 Sol · 设计、独立复核与验收",
            "roles": ["planner", "reviewer", "acceptor"],
            "model": "gpt-6-sol",
        }
    )
    profiles.append(
        {
            **profiles[0],
            "profile_id": "codex-astra-discussion",
            "label": "GPT 6.2 Astra · Codex",
            "client_name": "Codex",
            "route_kind": "native_client",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "model": "gpt-6.2-astra",
        }
    )
    qwen_sources = [
        Path(os.environ.get("QWEN_HOME") or (Path.home() / ".qwen")) / "settings.json",
        root / ".qwen" / "settings.json",
    ]
    found_qwen = set()
    for source in qwen_sources:
        data = _json(source)
        providers = data.get("modelProviders", {})
        for provider, models in providers.items() if isinstance(providers, dict) else []:
            if isinstance(models, dict):
                models = models.get("models", [])
            for item in models if isinstance(models, list) else []:
                if not isinstance(item, dict):
                    continue
                identifier = item.get("id")
                if identifier not in {
                    "qwen3.8-max",
                    "qwen4-max",
                    "deepseek-v4-pro",
                    "deepseek-v4-flash",
                    DEEPSEEK_FLASH_MODEL_ID,
                }:
                    continue
                if identifier in found_qwen:
                    continue
                found_qwen.add(identifier)
                is_qwen_native = identifier in {"qwen3.8-max", "qwen4-max"}
                cap_reasoning = (item.get("capabilities") or {}).get("reasoning") if isinstance(item.get("capabilities"), dict) else None
                raw_efforts = cap_reasoning.get("efforts") if isinstance(cap_reasoning, dict) and isinstance(cap_reasoning.get("efforts"), list) else None
                profiles.append(
                    {
                        "profile_id": "qwen-" + identifier,
                        "label": "Qwen 4 Max · Qwen Code" if identifier == "qwen4-max" else f"Qwen Code · {identifier}",
                        "client_name": "Qwen Code",
                        "route_kind": "native_client" if is_qwen_native else "alternate_client",
                        "runner": "qwen_headless",
                        "roles": (
                            ["planner", "implementer", "reviewer", "acceptor"]
                            if identifier == "qwen4-max"
                            else ["reviewer"]
                            if identifier == "qwen3.8-max"
                            else ["implementer"]
                        ),
                        "model": identifier,
                        "provider": provider,
                        "protocol": provider,
                        "base_url": safe_endpoint(item.get("baseUrl")),
                        "executable": qwen_node,
                        "entry": qwen_entry,
                        **({"reasoning_efforts": [str(e).strip().lower() for e in raw_efforts if str(e).strip()]} if raw_efforts else {}),
                        "credential_ref": {
                            "kind": "qwen_model",
                            "source": str(source),
                            "provider": provider,
                            "model": identifier,
                            "env_key": item.get("envKey"),
                        },
                    }
                )
    if "qwen3.8-max" not in found_qwen:
        profiles.append(
            {
                "profile_id": "qwen-qwen3.8-max",
                "label": "Qwen Code · Qwen 3.8 Max（未配置）",
                "client_name": "Qwen Code",
                "route_kind": "native_client",
                "runner": "qwen_headless",
                "roles": ["reviewer"],
                "model": None,
                "provider": None,
                "executable": qwen_node,
                "entry": qwen_entry,
                "credential_ref": {"kind": "unconfigured"},
            }
        )
    if "qwen4-max" not in found_qwen:
        profiles.append(
            {
                "profile_id": "qwen-qwen4-max",
                "label": "Qwen 4 Max · Qwen Code（未配置）",
                "client_name": "Qwen Code",
                "route_kind": "native_client",
                "runner": "qwen_headless",
                "roles": ["planner", "implementer", "reviewer", "acceptor"],
                "model": None,
                "provider": None,
                "executable": qwen_node,
                "entry": qwen_entry,
                "credential_ref": {"kind": "unconfigured"},
            }
        )
    profiles.append(
        {
            "profile_id": "dsh-deepseek-flash",
            "label": "DeepSeek V4.1 Flash · DeepSeek Harness",
            "client_name": "DeepSeek Harness",
            "route_kind": "native_client",
            "runner": "dsh_headless",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "model": DEEPSEEK_FLASH_MODEL_ID,
            "provider": "deepseek-official",
            "base_url": "https://api.deepseek.com",
            "executable": dsh_exe,
            "entry": dsh_cli,
            "entry_archive": dsh_asar,
            "credential_ref": {"kind": "dsh_native"},
        }
    )
    profiles.append(
        {
            "profile_id": "antigravity-gemini-4-neon",
            "label": "Gemini 4 Neon · Antigravity",
            "client_name": "Antigravity",
            "route_kind": "manual_handoff",
            "dispatch_mode": "manual_handoff",
            "manual_handoff_supported": True,
            "runner": "manual_handoff",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "model": "gemini-4-neon",
            "provider": "antigravity",
            "credential_ref": {"kind": "manual_handoff"},
        }
    )
    config = _json(root / "committee_config.json")
    for alias, item in config.get("models", {}).items():
        if not isinstance(item, dict) or not str(item.get("model") or "").startswith("deepseek-"):
            continue
        provider_name = item.get("provider")
        provider = config.get("providers", {}).get(provider_name, {})
        if not isinstance(provider, dict) or provider.get("type") != "openai_compatible":
            continue
        profiles.append(
            {
                "profile_id": "api-" + re.sub(r"[^A-Za-z0-9_-]", "-", alias),
                "label": "DeepSeek API · V4.1 Flash 1017（deepseek-flash）"
                if item["model"] == DEEPSEEK_FLASH_MODEL_ID
                else f"DeepSeek API · {item['model']}",
                "client_name": "Direct API",
                "route_kind": "direct_api",
                "runner": "api_chat",
                "roles": ["implementer"],
                "model": item["model"],
                "provider": provider_name,
                "base_url": safe_endpoint(provider.get("base_url")),
                "protocol": "openai",
                "credential_ref": {"kind": "committee_provider", "provider": provider_name},
            }
        )
        if item["model"] == DEEPSEEK_FLASH_MODEL_ID:
            # A separately identified bounded implementation route. Preserve
            # every existing profile/session and its original parameters.
            profiles.append(
                {
                    **profiles[-1],
                    "profile_id": "api-" + re.sub(r"[^A-Za-z0-9_-]", "-", alias) + "-ex02",
                    "label": "DeepSeek Flash 1017 · EX02 受控实施（思考low，最多32768 tokens）",
                    "request_options": {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768},
                }
            )
            profiles.append(
                {
                    **profiles[-1],
                    "profile_id": "api-" + re.sub(r"[^A-Za-z0-9_-]", "-", alias) + "-ex03",
                    "label": "DeepSeek Flash 1017 · EX03 受控实施（思考low，最多32768 tokens）",
                    "request_options": {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768},
                }
            )
            # Explicit project route; do not mutate the user's global Qwen model list.
            profiles.append(
                {
                    "profile_id": "qwen-deepseek-flash-committee",
                    "label": "DeepSeek V4.1 Flash 1017 经 Qwen Code",
                    "client_name": "Qwen Code",
                    "route_kind": "alternate_client",
                    "runner": "qwen_headless",
                    "roles": ["implementer"],
                    "model": DEEPSEEK_FLASH_MODEL_ID,
                    "provider": "openai",
                    "protocol": "openai",
                    "base_url": safe_endpoint(provider.get("base_url")),
                    "executable": qwen_node,
                    "entry": qwen_entry,
                    "credential_ref": {"kind": "committee_provider", "provider": provider_name},
                }
            )
    return [_finish(profile, root) for profile in profiles]


def public_profile(profile: dict) -> dict:
    return {key: profile[key] for key in PUBLIC_FIELDS if key in profile}
