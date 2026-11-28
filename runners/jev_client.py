"""TypeSafe AI JEV (System One) direct API client & secure Windows env key helper.

Connects to POST https://api.typesafe.ai/v1/systemone using TYPESAFE_API_KEY.
Secrets are read from/written to the user's environment (including Windows
HKCU\\Environment) in memory only — never written to SQLite, never logged,
and never returned in plaintext to the web UI.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

from collaboration.domain import CollaborationError
from runners.base import clean_text
from runners.profiles import safe_endpoint

JEV_ENV_VAR = "TYPESAFE_API_KEY"
JEV_DEFAULT_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
JEV_SUPPORTED_MODELS = ("jev-latest", "jev-1.14.0", "jev-1.13.0", "jev-preview")

_MODEL_RE = re.compile(r"^jev-[A-Za-z0-9._-]{1,40}$")
_QUESTION_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_ALLOWED_QUESTION_TYPES = frozenset({"choice", "score", "noul", "box"})

_HTTP_ERRORS = {
    400: "TypeSafe AI 拒绝了请求，请检查 model、state 与 questions 字段格式。",
    401: "TYPESAFE_API_KEY 鉴权未通过，请核对你的 TypeSafe AI 官方 API Key。",
    402: "TypeSafe AI 账户余额或额度不足。",
    403: "当前 TYPESAFE_API_KEY 无权访问所选 JEV 模型。",
    404: "JEV 接口或所选模型 ID 不存在。",
    422: "JEV 问题结构校验未通过，请检查 instructions / criteria 格式。",
    429: "TypeSafe AI 触发限流，请稍后再试。",
}


def _read_windows_user_env(name: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, kind = winreg.QueryValueEx(key, name)
        if kind in {winreg.REG_SZ, winreg.REG_EXPAND_SZ} and isinstance(value, str):
            resolved = os.path.expandvars(value) if kind == winreg.REG_EXPAND_SZ else value
            cleaned = resolved.strip()
            return cleaned or None
    except (OSError, ImportError):
        pass
    return None


def _broadcast_windows_env_change() -> None:
    if os.name != "nt":
        return
    try:
        hwnd_broadcast = 0xFFFF
        wm_settingchange = 0x001A
        smto_abortifhung = 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(
            hwnd_broadcast,
            wm_settingchange,
            0,
            "Environment",
            smto_abortifhung,
            200,
            None,
        )
    except Exception:
        # Notification failure never invalidates the saved registry value.
        pass


def read_jev_api_key() -> tuple[str | None, str]:
    """Return (secret_or_none, source_tag) without exposing or logging the secret."""
    proc_val = (os.environ.get(JEV_ENV_VAR) or "").strip()
    win_val = _read_windows_user_env(JEV_ENV_VAR)
    if proc_val:
        if win_val and win_val == proc_val:
            return proc_val, "windows_user_env"
        return proc_val, "process_env"
    if win_val:
        return win_val, "windows_user_env"
    return None, "none"


def mask_secret(secret: str | None) -> str:
    """Return a non-reversible display mask for UI status verification."""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "•" * max(6, len(secret))
    return f"{secret[:3]}••••••{secret[-4:]}"


def jev_status() -> dict[str, Any]:
    """Safe public status snapshot (never includes plaintext key)."""
    key, source = read_jev_api_key()
    return {
        "configured": bool(key),
        "env_var": JEV_ENV_VAR,
        "source": source,
        "masked_key": mask_secret(key),
        "endpoint": JEV_DEFAULT_ENDPOINT,
        "default_model": JEV_SUPPORTED_MODELS[0],
        "models": list(JEV_SUPPORTED_MODELS),
        "windows_env_supported": os.name == "nt",
    }


def save_jev_api_key(api_key: str, *, persist_windows_env: bool = True) -> dict[str, Any]:
    """Validate and save TYPESAFE_API_KEY to current process + Windows HKCU\\Environment."""
    if not isinstance(api_key, str):
        raise CollaborationError("invalid_jev_key", "API Key 必须是文本字符串。", 422)
    cleaned = api_key.strip()
    if len(cleaned) < 8 or len(cleaned) > 512 or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise CollaborationError(
            "invalid_jev_key",
            "API Key 格式无效（需 8~512 个非空白可见字符，不能包含空格或换行）。",
            422,
        )
    os.environ[JEV_ENV_VAR] = cleaned
    if persist_windows_env and os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                "Environment",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.SetValueEx(key, JEV_ENV_VAR, 0, winreg.REG_SZ, cleaned)
            _broadcast_windows_env_change()
        except OSError as exc:
            raise CollaborationError(
                "windows_env_write_failed",
                f"写入 Windows 用户环境变量 {JEV_ENV_VAR} 失败：{exc}",
                500,
            ) from exc
    return jev_status()


def clear_jev_api_key(*, persist_windows_env: bool = True) -> dict[str, Any]:
    """Remove TYPESAFE_API_KEY from current process and Windows HKCU\\Environment."""
    os.environ.pop(JEV_ENV_VAR, None)
    if persist_windows_env and os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                "Environment",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                try:
                    winreg.DeleteValue(key, JEV_ENV_VAR)
                except FileNotFoundError:
                    pass
            _broadcast_windows_env_change()
        except OSError as exc:
            raise CollaborationError(
                "windows_env_clear_failed",
                f"清除 Windows 用户环境变量 {JEV_ENV_VAR} 失败：{exc}",
                500,
            ) from exc
    return jev_status()


def validate_jev_questions(questions: Any) -> dict[str, dict[str, Any]]:
    """Validate System One typed questions (choice / score / noul / box)."""
    if not isinstance(questions, dict) or not questions:
        raise CollaborationError("invalid_jev_questions", "questions 必须是非空对象，至少包含 1 个裁决问题。", 422)
    if len(questions) > 16:
        raise CollaborationError("invalid_jev_questions", "单次请求最多包含 16 个 questions。", 422)
    normalized: dict[str, dict[str, Any]] = {}
    for raw_key, spec in questions.items():
        if not isinstance(raw_key, str) or not _QUESTION_KEY_RE.fullmatch(raw_key):
            raise CollaborationError(
                "invalid_jev_questions",
                f"问题标识「{raw_key}」格式无效（仅允许字母、数字、下划线、短横线或点号）。",
                422,
            )
        if not isinstance(spec, dict):
            raise CollaborationError("invalid_jev_questions", f"问题「{raw_key}」必须是对象。", 422)
        qtype = str(spec.get("type") or "").strip().lower()
        if qtype not in _ALLOWED_QUESTION_TYPES:
            raise CollaborationError(
                "invalid_jev_questions",
                f"问题「{raw_key}」的 type 必须是 choice、score、noul 或 box。",
                422,
            )
        instructions = str(spec.get("instructions") or "").strip()
        if not instructions or len(instructions) > 2000:
            raise CollaborationError(
                "invalid_jev_questions",
                f"问题「{raw_key}」缺少有效的 instructions 说明（1~2000 字符）。",
                422,
            )
        entry: dict[str, Any] = {"type": qtype, "instructions": instructions}
        criteria = spec.get("criteria")
        if qtype == "choice":
            if isinstance(criteria, dict) and criteria:
                entry["criteria"] = {str(k): str(v) for k, v in criteria.items()}
            else:
                raise CollaborationError(
                    "invalid_jev_questions",
                    f"问题「{raw_key}」（choice）必须提供非空 criteria 键值选项对象。",
                    422,
                )
        elif qtype == "score":
            if isinstance(criteria, list) and len(criteria) >= 2:
                entry["criteria"] = [str(item) for item in criteria]
            elif isinstance(criteria, dict) and len(criteria) >= 2:
                # Auto-convert ordered dict (e.g. {"0": "...", "1": "..."}) to list required by /v1/systemone
                def _sort_key(pair: tuple[Any, Any]) -> tuple[int, float, str]:
                    k = str(pair[0])
                    try:
                        return (0, float(k), k)
                    except ValueError:
                        return (1, 0.0, k)

                entry["criteria"] = [str(v) for _, v in sorted(criteria.items(), key=_sort_key)]
            else:
                raise CollaborationError(
                    "invalid_jev_questions",
                    f"问题「{raw_key}」（score）必须提供至少 2 个有序等级的 criteria 列表。",
                    422,
                )
        elif criteria is not None:
            if isinstance(criteria, dict):
                entry["criteria"] = {str(k): str(v) for k, v in criteria.items()}
            else:
                raise CollaborationError(
                    "invalid_jev_questions",
                    f"问题「{raw_key}」的 criteria 若提供则须为键值对象。",
                    422,
                )
        normalized[raw_key] = entry
    return normalized


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _normalize_answers(raw_payload: dict[str, Any], questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    raw_answers = raw_payload.get("answers")
    if not isinstance(raw_answers, dict):
        raw_answers = raw_payload.get("results")
    if not isinstance(raw_answers, dict):
        # Fallback if a future gateway returns top-level question keys directly.
        raw_answers = {k: raw_payload[k] for k in questions if k in raw_payload}
    normalized: dict[str, Any] = {}
    for qkey, qspec in questions.items():
        item = raw_answers.get(qkey)
        if isinstance(item, dict):
            normalized[qkey] = {
                "type": item.get("type") or qspec["type"],
                **item,
            }
        elif item is not None:
            qtype = qspec["type"]
            normalized[qkey] = {"type": qtype, qtype: item}
    return normalized


def evaluate_jev(
    *,
    state: Any,
    questions: dict[str, Any],
    model: str = JEV_SUPPORTED_MODELS[0],
    timeout_seconds: float = 25.0,
    endpoint: str = JEV_DEFAULT_ENDPOINT,
    opener: Any = None,
) -> dict[str, Any]:
    """Execute a live TypeSafe AI System One structured evaluation."""
    checked_endpoint = safe_endpoint(endpoint)
    if not checked_endpoint:
        raise CollaborationError("invalid_jev_endpoint", "JEV 接口地址无效。", 422)
    model_id = str(model or JEV_SUPPORTED_MODELS[0]).strip()
    if not _MODEL_RE.fullmatch(model_id):
        raise CollaborationError(
            "invalid_jev_model",
            f"模型 ID「{model_id}」无效，请使用 jev-latest / jev-1.14.0 / jev-1.13.0 / jev-preview。",
            422,
        )
    if state is None or (isinstance(state, str) and not state.strip()):
        raise CollaborationError("empty_jev_state", "待评估的 state 内容不能为空。", 422)
    if isinstance(state, str) and len(state) > 32000:
        raise CollaborationError("jev_state_too_large", "单次评估的 state 文本请控制在 32000 字符以内。", 422)

    valid_questions = validate_jev_questions(questions)
    api_key, key_source = read_jev_api_key()
    if not api_key:
        raise CollaborationError(
            "jev_key_missing",
            "尚未配置 TYPESAFE_API_KEY，请先在界面点击「设置 Key」填入你的 TypeSafe AI API Key。",
            400,
        )

    bounded_timeout = max(3.0, min(float(timeout_seconds or 25.0), 60.0))
    body_bytes = json.dumps(
        {
            "model": model_id,
            "state": state,
            "questions": valid_questions,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    request = urllib.request.Request(
        checked_endpoint,
        data=body_bytes,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Phoenix-Research-Studio/3.0",
        },
    )
    http_opener = opener or urllib.request.build_opener(
        _NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )

    started = time.monotonic()
    try:
        with http_opener.open(request, timeout=bounded_timeout) as response:
            status_code = getattr(response, "status", 200)
            raw_bytes = response.read(2 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        detail_preview = ""
        try:
            err_raw = exc.read(4096).decode("utf-8", errors="replace").strip()
            if err_raw:
                parsed_err = json.loads(err_raw)
                if isinstance(parsed_err, dict):
                    msg = parsed_err.get("error") or parsed_err.get("message") or parsed_err.get("detail")
                    if isinstance(msg, dict):
                        msg = msg.get("message") or json.dumps(msg, ensure_ascii=False)
                    detail_preview = str(msg or "")[:300]
                else:
                    detail_preview = err_raw[:300]
        except Exception:
            pass
        finally:
            try:
                exc.close()
            except Exception:
                pass
        base_msg = _HTTP_ERRORS.get(exc.code, f"TypeSafe AI 返回 HTTP {exc.code}。")
        safe_detail = clean_text(detail_preview, (api_key,)) if detail_preview else ""
        full_msg = f"{base_msg}（{safe_detail}）" if safe_detail else base_msg
        raise CollaborationError(
            "jev_http_error",
            full_msg,
            502 if exc.code >= 500 else exc.code,
            {"http_status": exc.code},
        ) from exc
    except Exception as exc:
        safe_reason = clean_text(str(exc), (api_key,))
        raise CollaborationError(
            "jev_network_error",
            f"连接 TypeSafe AI ({checked_endpoint}) 失败，请检查网络或代理设置。（{safe_reason[:200]}）",
            502,
        ) from exc

    latency_ms = round((time.monotonic() - started) * 1000.0, 1)
    if len(raw_bytes) > 2 * 1024 * 1024:
        raise CollaborationError("jev_response_too_large", "JEV 响应体积超出 2MB 安全上限。", 502)

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CollaborationError("jev_invalid_json", "TypeSafe AI 返回了无法解析的非 JSON 响应。", 502) from exc

    if not isinstance(payload, dict):
        raise CollaborationError("jev_invalid_payload", "TypeSafe AI 响应根结构不是 JSON 对象。", 502)
    if status_code >= 400 or payload.get("error"):
        raw_err = payload.get("error")
        err_text = clean_text(str(raw_err), (api_key,))[:300]
        raise CollaborationError("jev_provider_error", f"TypeSafe AI 返回错误：{err_text}", 502)

    answers = _normalize_answers(payload, valid_questions)
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    return {
        "requested_model": model_id,
        "actual_model": str(payload.get("model") or model_id),
        "endpoint": checked_endpoint,
        "key_source": key_source,
        "latency_ms": latency_ms,
        "answers": answers,
        "usage": usage,
        "raw": payload,
    }
