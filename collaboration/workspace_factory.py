"""Select only registered engineering adapters; never accept client directories."""

from pathlib import Path

from .engineering_workspace import ADAPTER_ID, EngineeringError, EngineeringWorkspace


def workspace_manager(data_root, source_root, workspace=None, *, adapter_id=None, command_runner=None):
    selected = adapter_id or (workspace or {}).get("adapter_id") or ADAPTER_ID
    if selected == ADAPTER_ID:
        return EngineeringWorkspace(data_root, source_root, command_runner=command_runner)
    from .pilot_registry import EX01_ADAPTER_ID, EX02_ADAPTER_ID, EX03_ADAPTER_ID, PILOT_ADAPTER_ID

    if selected == EX03_ADAPTER_ID:
        from .ex03_workspace import Ex03Workspace

        return Ex03Workspace(Path(data_root), Path(source_root), command_runner=command_runner)

    if selected == EX02_ADAPTER_ID:
        from .ex02_workspace import Ex02Workspace

        return Ex02Workspace(Path(data_root), Path(source_root), command_runner=command_runner)

    if selected == EX01_ADAPTER_ID:
        from .ex01_workspace import Ex01Workspace

        return Ex01Workspace(Path(data_root), Path(source_root), command_runner=command_runner)

    if selected == PILOT_ADAPTER_ID:
        from .pilot_workspace import PilotWorkspace

        return PilotWorkspace(Path(data_root), Path(source_root), command_runner=command_runner)
    raise EngineeringError("adapter_unavailable", "项目执行适配器未登记，执行保持关闭。")
