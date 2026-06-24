"""Phoenix GUI entry point.

This module is a thin shim that delegates to the ``gui`` package.
It preserves backward compatibility for any code that imports
``CommitteeApp`` or the module-level helper functions from here.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root is on sys.path for direct script execution
_project_root = str(Path(__file__).resolve().parent)
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

# Core app class and launcher
try:
    from gui.app import CommitteeApp, main
except ImportError:  # pragma: no cover
    from gui import main  # type: ignore[no-redef]

# Module-level helper functions (moved to gui/mixins/shared.py)
try:
    from gui.mixins.shared import (
        format_semantic_gate_summary,
        patch_auto_repair_diff_format_allowed,
        patch_diff_check_failure_guidance,
        patch_repair_current_diff_enabled,
        resolve_patch_target_inputs,
        semantic_gate_summary_from_patch_loop,
        task_plan_patch_lab_inputs,
    )
except ImportError:  # pragma: no cover
    pass

if __name__ == "__main__":
    main()
