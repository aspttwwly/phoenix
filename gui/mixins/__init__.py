"""GUI panel mixins for CommitteeApp."""

from __future__ import annotations

from .autopilot import AutopilotMixin
from .chat import ChatMixin
from .config_panels import ConfigPanelsMixin
from .dashboard import DashboardMixin
from .home import HomeMixin
from .insights import InsightsMixin
from .patch_lab import PatchLabMixin
from .research import ResearchMixin
from .task_run import TaskRunMixin

__all__ = [
    "AutopilotMixin",
    "ChatMixin",
    "ConfigPanelsMixin",
    "DashboardMixin",
    "HomeMixin",
    "InsightsMixin",
    "PatchLabMixin",
    "ResearchMixin",
    "TaskRunMixin",
]
