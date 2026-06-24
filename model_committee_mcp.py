from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # pragma: no cover - optional runtime dependency.
    FastMCP = None  # type: ignore[assignment]

try:
    from .model_committee import CommitteeRunner, default_config_path, load_config
except ImportError:  # pragma: no cover - supports running this file directly.
    from model_committee import CommitteeRunner, default_config_path, load_config


def _config_path(path: str = "") -> Path:
    return Path(path).expanduser() if path else default_config_path()


def _runner(path: str = "") -> CommitteeRunner:
    config_path = _config_path(path)
    return CommitteeRunner(load_config(config_path), config_path)


def _split_items(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _summary(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "providers": list(config.get("providers", {}).keys()),
        "roles": list(config.get("roles", {}).keys()),
        "models": {
            name: {
                "provider": item.get("provider"),
                "model": item.get("model"),
                "roles": item.get("roles", []),
            }
            for name, item in config.get("models", {}).items()
        },
    }


if FastMCP is not None:
    mcp = FastMCP("model-committee")

    @mcp.tool()
    def committee_list_config(config_path: str = "") -> str:
        """List configured providers, roles, and model aliases."""
        config = load_config(_config_path(config_path))
        return json.dumps(_summary(config), ensure_ascii=False, indent=2)

    @mcp.tool()
    def committee_test_model(alias: str, config_path: str = "") -> str:
        """Run a short connection test against one configured model alias."""
        return _runner(config_path).test_model(alias)

    @mcp.tool()
    def committee_run(
        task: str,
        mode: str = "review",
        models: str = "",
        files: str = "",
        out_dir: str = "",
        dry_run: bool = False,
        config_path: str = "",
    ) -> str:
        """Run the model committee and return the report path plus report text."""
        aliases = _split_items(models) if models else None
        context_files = _split_items(files) if files else []
        payload = _runner(config_path).run(
            task=task,
            mode=mode,
            model_aliases=aliases,
            files=context_files,
            out_dir=Path(out_dir).expanduser() if out_dir else None,
            dry_run=dry_run,
        )
        report_path = Path(payload["report_path"])
        report = report_path.read_text(encoding="utf-8")
        return f"Report path: {report_path}\n\n{report}"


def main() -> None:
    if FastMCP is None:
        raise SystemExit(
            "Missing dependency: install the Python MCP SDK first, for example `python -m pip install mcp`."
        )
    mcp.run()


if __name__ == "__main__":
    main()
