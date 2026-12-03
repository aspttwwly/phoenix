from pathlib import Path

from .api import ApiChatRunner
from .cli import CodexExecRunner, DshHeadlessRunner, QwenHeadlessRunner


def create_runner(profile: dict, source_root: str | Path):
    classes = {
        "codex_exec": CodexExecRunner,
        "qwen_headless": QwenHeadlessRunner,
        "dsh_headless": DshHeadlessRunner,
        "api_chat": ApiChatRunner,
    }
    runner = classes.get(profile.get("runner"))
    if runner is None:
        raise ValueError("Unsupported discussion runner.")
    return runner(profile, source_root)
