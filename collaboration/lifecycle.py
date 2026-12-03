"""Optional process supervision used by the normal desktop server entry point."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from .worker_runtime import WorkerSupervisor
from .recovery_guard import recovery_status


@asynccontextmanager
async def conversation_lifespan(app):
    supervisor = None
    engineering = None
    enabled = getattr(app.state, "conversation_worker_enabled", False) or os.environ.get("PHOENIX_CONVERSATION_WORKER") == "1"
    source_root = Path(__file__).resolve().parents[1]
    data_root = Path(getattr(app.state, "conversation_data_root", source_root)).resolve()
    workers_allowed = recovery_status(data_root)["workers_allowed"]
    if enabled and workers_allowed:
        source_root = Path(__file__).resolve().parents[1]
        data_root = Path(getattr(app.state, "conversation_data_root", source_root)).resolve()
        data_root.relative_to(source_root)
        supervisor = WorkerSupervisor(data_root, source_root)
        supervisor.start()
    engineering_enabled = getattr(app.state, "engineering_worker_enabled", False) or os.environ.get("PHOENIX_ENGINEERING_WORKER") == "1"
    if engineering_enabled and workers_allowed:
        source_root = Path(__file__).resolve().parents[1]
        data_root = Path(getattr(app.state, "conversation_data_root", source_root)).resolve()
        data_root.relative_to(source_root)
        engineering = WorkerSupervisor(data_root, source_root, namespace="engineering")
        engineering.start()
    try:
        yield
    finally:
        if supervisor is not None:
            supervisor.close()
        if engineering is not None:
            engineering.close()
