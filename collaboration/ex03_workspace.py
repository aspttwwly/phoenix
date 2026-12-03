"""One flat EX03 copy, preserving the accepted EX02 parent."""
import hashlib
import json

from model_committee_patch import ControlledPatchWorkflow

from . import ex03_registry as registry
from .engineering_workspace import EngineeringError, EngineeringWorkspace


class Ex03Workspace(EngineeringWorkspace):
    adapter_id = registry.ADAPTER_ID
    allowed_paths = registry.ALLOWED_PATHS
    code_path = "execute.py"
    validate_source = staticmethod(registry.validate_source)
    environment_hash = staticmethod(registry.environment_hash)
    command_registry_hash = staticmethod(registry.command_registry_hash)

    def __init__(self, data_root, source_root, *, command_runner=None):
        super().__init__(data_root, source_root, command_runner=command_runner)
        self.fixture = registry.fixture_root(self.source_root)
        self.preview_root = self.data_root / "collaboration_data" / "xp"
        self.files = tuple(registry.fixture_manifest(self.source_root))

    def _managed(self, path):
        managed = super()._managed(path)
        absolute = str(managed.resolve())
        if absolute.startswith("\\\\?\\"):
            absolute = absolute[4:]
        if len(absolute.encode("utf-16-le")) // 2 > 180:
            raise EngineeringError("ex03_path_too_long", "EX03 路径超过 180 字符；请使用较短的独立数据目录。")
        return managed

    def _workflow(self, root):
        temporary = self._managed(self.data_root / "collaboration_data" / "engineering_temp")
        return ControlledPatchWorkflow(root, command_runner=self.command_runner, temp_root=temporary,
                                       compact_backups=True)

    def _preflight_paths(self, task_id):
        """Predict transient and later-stage paths before the first directory write."""
        from .pilot_isolation import trusted_runtime_manifest

        identity, root, evidence = self._paths(task_id)
        preview = self.preview_root / "tmpabcdefgh"
        backup = ".model_committee_backups/b_" + "a" * 16
        paths = [root / name for name in self.files]
        for base in (root, preview):
            paths.extend((base / ".git/objects/aa" / ("a" * 38),
                          base / backup / "files/execute.py", base / backup / "manifest.json"))
        paths.extend((evidence / "workspace.json",
            evidence / "deliveries" / ("edel_" + "a" * 32 + ".json"),
            evidence / "jobs" / ("ejob_" + "a" * 32) / "result-envelope.json",
            evidence / "validations" / ("eval_" + "a" * 32) / "validation.json",
            self.evidence_root / ("task_" + "a" * 32) / "model_jobs" / ("ejob_" + "a" * 32 + ".json"),
            self.data_root / "collaboration_data/engineering_temp/tmpabcdefgh.diff",
            self.data_root / "collaboration_data/conversation_evidence" / ("crun_" + "a" * 32 + ".input.json"),
            self.data_root / "collaboration_data/agent_workspaces" / ("agent_" + "a" * 32),
            self.data_root / "collaboration_data/pilot_isolation_journal" / ("a" * 64 + ".json"),
            self.data_root / "collaboration_data/po" / ("a" * 16) / "Packages" / ("Phoenix.Pilot." + "a" * 32) / "AC/Temp"))
        runtime = self.data_root / "collaboration_data/pilot_runtime/python311-appcontainer-v1"
        paths.extend(runtime / name for name in trusted_runtime_manifest()["files"])
        for path in paths:
            self._managed(path)
        return {"workspace_id": identity, "max_utf16_units": max(len(str(path.resolve()).encode("utf-16-le")) // 2 for path in paths),
                "limit_utf16_units": 180, "paths_checked": len(paths), "transient_templates_checked": True}

    def prepare(self, task_id):
        path_check = self._preflight_paths(task_id)
        registry.fixture_manifest(self.source_root)
        config = json.loads((self.fixture / "config.json").read_text(encoding="utf-8"))
        if config.get("draft") is not False or not isinstance(config.get("design"), dict) or not isinstance(config["design"].get("text"), str) or config["design"].get("text_sha256") != hashlib.sha256(config["design"]["text"].encode("utf-8")).hexdigest():
            raise EngineeringError("ex03_design_not_frozen", "EX03 需先登记真实 Sol 设计并冻结检查，才能准备副本。")
        registry.verify_parent_source(self.source_root)
        record = super().prepare(task_id)
        record.update(source_registration=registry.spec(self.source_root), execution_owner="phoenix_ex03_copy",
            original_execution_owner="legacy_4173", backtest_applicable=False,
            backtest_reason="EX03 合成意图版本检查；保留 EX01/EX02，不运行策略回测。", agent_workspace_enabled=False,
            path_preflight=path_check)
        _, _, evidence = self._paths(task_id)
        self._managed(evidence / "workspace.json").write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        return record

    def method_spec(self, workspace, delivery):
        self.verify_delivery(workspace, delivery)
        return {"applicable": False, "reason": "EX03 意图版本工程检查；无真实公司行动或研究回测。",
                "data_hash": delivery["data_hash"], "config_hash": delivery["config_hash"]}

    def build_delivery_context(self, workspace, delivery):
        packet = super().build_delivery_context(workspace, delivery)
        packet["files"].pop("engine.py")
        packet.update(backtest_applicable=False, required_checks=["tests"], permitted_source_path="execute.py",
            source_registration=registry.spec(self.source_root),
            dependency_excerpt={"path": "engine.py", "full_file_sha256": delivery["manifest"]["engine.py"]["sha256"],
                "source": registry.helper_excerpt(self.source_root), "scope": "Exact four pure helper ASTs only; not the full frozen file"},
            boundary="Only flat execute.py run_day body may change. Fix EX03 pending-intent package/parameter version mixing under the approved Sol design. Preserve all accepted EX01 and EX02 timing and entry-factor accounting checks. Do not invent corporate-action shares/dividends. Original project, EX01/EX02 parent, market data and history remain untouched. Daily caller wiring and full research remain excluded.")
        return packet
