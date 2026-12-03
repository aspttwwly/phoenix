"""One captured real engineering module in an independently owned pilot copy."""

import json

from .engineering_workspace import EngineeringWorkspace
from .pilot_registry import (
    PILOT_ADAPTER_ID,
    PILOT_ALLOWED_PATHS,
    fixture_manifest,
    pilot_command_registry_hash,
    pilot_environment_hash,
    pilot_fixture_root,
    pilot_spec,
    validate_pilot_source,
)


class PilotWorkspace(EngineeringWorkspace):
    adapter_id = PILOT_ADAPTER_ID
    allowed_paths = PILOT_ALLOWED_PATHS
    code_path = PILOT_ALLOWED_PATHS[0]
    validate_source = staticmethod(validate_pilot_source)
    environment_hash = staticmethod(pilot_environment_hash)
    command_registry_hash = staticmethod(pilot_command_registry_hash)

    def __init__(self, data_root, source_root, *, command_runner=None):
        super().__init__(data_root, source_root, command_runner=command_runner)
        self.fixture = pilot_fixture_root(self.source_root)
        self.preview_root = self.data_root / "collaboration_data" / "pp"
        manifest = fixture_manifest(self.source_root)
        self.files = tuple(manifest)

    def prepare(self, task_id):
        # The registry checks the captured source and immutable harness before
        # any task copy is materialized. No original project commands execute.
        fixture_manifest(self.source_root)
        record = super().prepare(task_id)
        record.update(
            source_registration=pilot_spec(self.source_root),
            execution_owner="phoenix_pilot_copy",
            original_execution_owner="legacy_4173",
            backtest_applicable=False,
            backtest_reason="纯工程证据清单路径校验，不产生策略或研究回测。",
            agent_workspace_enabled=False,
        )
        _, _, evidence = self._paths(task_id)
        path = self._managed(evidence / "workspace.json")
        path.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        return record

    def method_spec(self, workspace, delivery):
        self.verify_delivery(workspace, delivery)
        return {
            "applicable": False,
            "reason": "工程清单路径检查，不读取行情、不运行研究。",
            "data_hash": delivery["data_hash"],
            "config_hash": delivery["config_hash"],
        }

    def build_delivery_context(self, workspace, delivery):
        packet = super().build_delivery_context(workspace, delivery)
        packet.update(
            backtest_applicable=False,
            required_checks=["tests"],
            permitted_source_path=self.code_path,
            source_registration=pilot_spec(self.source_root),
            boundary="One captured engineering module; only relative_hashes may change. Original project is never executed or written. Fixed checks run in a verified zero-capability AppContainer.",
        )
        return packet
