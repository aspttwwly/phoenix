"""An independent EX01 captured-source workspace; never writes the research project."""
import json

from . import ex01_registry as registry
from .engineering_workspace import EngineeringWorkspace


class Ex01Workspace(EngineeringWorkspace):
    adapter_id = registry.ADAPTER_ID
    allowed_paths = registry.ALLOWED_PATHS
    code_path = registry.ALLOWED_PATHS[0]
    validate_source = staticmethod(registry.validate_source)
    environment_hash = staticmethod(registry.environment_hash)
    command_registry_hash = staticmethod(registry.command_registry_hash)

    def __init__(self, data_root, source_root, *, command_runner=None):
        super().__init__(data_root, source_root, command_runner=command_runner)
        self.fixture = registry.fixture_root(self.source_root)
        self.preview_root = self.data_root / "collaboration_data" / "xp"
        self.files = tuple(registry.fixture_manifest(self.source_root))

    def prepare(self, task_id):
        registry.fixture_manifest(self.source_root)
        record = super().prepare(task_id)
        record.update(source_registration=registry.spec(self.source_root), execution_owner="phoenix_ex01_copy",
            original_execution_owner="legacy_4173", backtest_applicable=False,
            backtest_reason="EX01 合成执行检查，不运行历史研究或行情回测。", agent_workspace_enabled=False)
        _, _, evidence = self._paths(task_id)
        self._managed(evidence / "workspace.json").write_text(json.dumps(record,ensure_ascii=False,sort_keys=True,indent=2)+"\n",encoding="utf-8")
        return record

    def method_spec(self, workspace, delivery):
        self.verify_delivery(workspace, delivery)
        return {"applicable": False, "reason": "EX01 工程因果检查，无研究或回测。",
            "data_hash": delivery["data_hash"], "config_hash": delivery["config_hash"]}

    def build_delivery_context(self, workspace, delivery):
        packet = super().build_delivery_context(workspace, delivery)
        packet.update(backtest_applicable=False, required_checks=["tests"], permitted_source_path=self.code_path,
            source_registration=registry.spec(self.source_root),
            boundary="Only captured execute.py run_day body may change. EX01 synthetic checks; original project/data/history untouched. Engine dependencies are four exact extracted original pure helper ASTs, not the full NumPy replay. EX02/EX03 remain out of scope.")
        return packet
