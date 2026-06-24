"""Dependency injection for Phoenix API routes.

Provides FastAPI ``Depends`` callables for shared resources such as
the config store, CommitteeRunner, and run/research directories.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from model_committee import CommitteeRunner, load_config, save_config

# Resolve project root (the directory containing this file's parent's parent)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def get_project_root() -> Path:
    """Return the Phoenix project root directory."""
    return _PROJECT_ROOT


def get_config_path() -> Path:
    """Return the path to committee_config.json."""
    return _PROJECT_ROOT / "committee_config.json"


def get_runs_dir() -> Path:
    """Return the path to the runs/ directory."""
    return _PROJECT_ROOT / "runs"


def get_research_dir() -> Path:
    """Return the path to the research_projects/ directory."""
    return _PROJECT_ROOT / "research_projects"


def get_stage_plans_dir() -> Path:
    """Return the path to the stage_plans/ directory."""
    return _PROJECT_ROOT / "stage_plans"


def load_config_data() -> dict[str, Any]:
    """Load and return the full committee config dict."""
    config_path = get_config_path()
    if config_path.exists():
        return load_config(config_path)
    return {}


def save_config_data(config: dict[str, Any]) -> None:
    """Save the full committee config dict."""
    save_config(config, get_config_path())


def get_committee_runner() -> CommitteeRunner:
    """Create a CommitteeRunner from the current config."""
    config = load_config_data()
    return CommitteeRunner(config, get_config_path())


def get_research_store():
    """Return a PhoenixResearchStore instance."""
    from phoenix_research import PhoenixResearchStore

    return PhoenixResearchStore(get_research_dir())


def get_stage_plan_store():
    """Return a PhoenixStagePlanStore instance."""
    from phoenix_stage_plan import PhoenixStagePlanStore

    return PhoenixStagePlanStore(get_stage_plans_dir())
