"""EX03 scope and accepted EX02 lineage; all writes use disposable fixture data."""
from __future__ import annotations

import ast
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from collaboration import ex02_registry
from collaboration import ex03_registry as registry
from collaboration.domain import CollaborationError
from collaboration.engineering_workspace import EngineeringError
from collaboration.ex03_workspace import Ex03Workspace
from collaboration.pilot_registry import adapter_for_plan, engineering_pilot_policy, is_engineering_pilot


class Ex03RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ex3_", dir=registry.fixture_root().parents[1] / "proof")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = (registry.fixture_root() / "execute.py").read_text(encoding="utf-8")

    def plan(self, prefix="EX03"):
        return {"objective": prefix + " controlled intent repair", "allowed_paths": ["execute.py"],
                "forbidden_paths": [name for name in registry.RUNTIME_FILES if name != "execute.py"]}

    def test_exact_scope_and_named_adapter_are_required(self):
        self.assertEqual(adapter_for_plan(self.plan()), registry.ADAPTER_ID)
        self.assertEqual(adapter_for_plan(self.plan("EX02")), ex02_registry.ADAPTER_ID)
        for change in ({"objective": "EX030 wrong scope"}, {"objective": "unrelated"},
                       {"allowed_paths": ["execute.py", "contracts.py"]}, {"forbidden_paths": []},
                       {"forbidden_paths": [*self.plan()["forbidden_paths"], "engine.py"]}):
            with self.subTest(change=change), self.assertRaises(CollaborationError):
                adapter_for_plan({**self.plan(), **change})
        self.assertTrue(is_engineering_pilot(registry.ADAPTER_ID))
        policy = engineering_pilot_policy(registry.ADAPTER_ID)
        self.assertEqual(policy["command_id"], registry.COMMAND_ID)
        self.assertEqual(policy["check_count"], registry.CHECK_COUNT)

    def test_flat_capture_retains_exact_parent_and_all_accepted_checks(self):
        manifest = registry.fixture_manifest()
        self.assertEqual(set(manifest), set(registry.RUNTIME_FILES))
        self.assertTrue(all("/" not in name and "\\" not in name for name in manifest))
        self.assertEqual(registry.ORIGINAL_TEST_NAMES, ex02_registry.ORIGINAL_TEST_NAMES)
        self.assertEqual(registry.ORACLE_NAMES[:26], ex02_registry.ORACLE_NAMES)
        self.assertEqual(len(registry.ORIGINAL_TEST_NAMES) + len(registry.ORACLE_NAMES[:26]), 41)
        self.assertEqual(manifest["execute.py"]["sha256"],
                         "8ba7ed694502eb31d17d168a44da5ae4e6182ad17c501932d172f4d0e37a764b")
        self.assertEqual(registry.spec()["source"]["parent_delivery_id"], registry.PARENT_DELIVERY_ID)
        self.assertEqual(registry.spec()["backtest"]["status"], "not_applicable")
        self.assertNotIn("EX03", registry.spec()["known_remaining_issues"])

    def test_capture_dependency_and_provenance_drift_fail_closed(self):
        copied = self.root / "fixtures/ex03"
        shutil.copytree(registry.fixture_root(), copied)
        source = copied / "execute.py"
        source.write_bytes(source.read_bytes() + b"\n")
        with self.assertRaises(CollaborationError):
            registry.fixture_manifest(self.root)
        shutil.copyfile(registry.fixture_root() / "execute.py", source)
        provenance = json.loads((copied / "provenance.json").read_text(encoding="utf-8"))
        provenance["parent_acceptance_id"] = "not-accepted"
        (copied / "provenance.json").write_text(json.dumps(provenance), encoding="utf-8")
        with self.assertRaises(CollaborationError):
            registry.fixture_manifest(self.root)

    def parent(self):
        code = self.root / registry.PARENT_PATH
        code.parent.mkdir(parents=True)
        shutil.copyfile(registry.fixture_root() / "execute.py", code)
        manifest = {"execute.py": {"sha256": registry.SOURCE_HASHES["execute.py"]}}
        binding = {"goal_revision_id": "g", "plan_revision_id": "p"}
        records = {
            "tasks": {"task_id": registry.PARENT_TASK_ID, "status": "completed", "completion_kind": "engineering_delivery",
                      "engineering_result": "passed", **binding},
            "engineering_tasks": {"task_id": registry.PARENT_TASK_ID, "state": "completed", "engineering_result": "passed",
                                  "current_delivery_id": registry.PARENT_DELIVERY_ID, "approval_binding": binding,
                                  "workspace": {"root": str(code.parent)}},
            "engineering_deliveries": {"delivery_id": registry.PARENT_DELIVERY_ID, "task_id": registry.PARENT_TASK_ID,
                                       "code_hash": registry.SOURCE_HASHES["execute.py"], "delivery_bundle_hash": "bundle",
                                       "approval_binding": binding, "manifest": manifest},
            "engineering_acceptances": {"acceptance_id": registry.PARENT_ACCEPTANCE_ID, "task_id": registry.PARENT_TASK_ID,
                                        "verdict": "pass", "delivery_id": registry.PARENT_DELIVERY_ID,
                                        "delivery_bundle_hash": "bundle", "approval_binding": binding},
        }
        database = self.root / registry.PARENT_DATA / "collaboration_data/phoenix.sqlite3"
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            for table, item in records.items():
                field = {"engineering_deliveries": "delivery_id", "engineering_acceptances": "acceptance_id"}.get(table, "task_id")
                connection.execute(f"CREATE TABLE {table} ({field} TEXT PRIMARY KEY, data_json TEXT)")
                connection.execute(f"INSERT INTO {table} VALUES (?, ?)", (item[field], json.dumps(item)))
        return code, database, records

    def test_parent_checks_completed_authority_and_pinned_source_read_only(self):
        code, database, records = self.parent()
        before = (code.read_bytes(), database.read_bytes())
        result = registry.verify_parent_source(self.root)
        self.assertTrue(result["read_only"])
        self.assertEqual(result["acceptance_id"], registry.PARENT_ACCEPTANCE_ID)
        self.assertEqual((code.read_bytes(), database.read_bytes()), before)
        records["engineering_acceptances"]["delivery_bundle_hash"] = "stale"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("UPDATE engineering_acceptances SET data_json=?", (json.dumps(records["engineering_acceptances"]),))
        with self.assertRaises(CollaborationError):
            registry.verify_parent_source(self.root)

    def test_parent_source_drift_and_missing_authority_are_rejected(self):
        code, database, _ = self.parent()
        code.write_bytes(code.read_bytes() + b"\n")
        with self.assertRaises(CollaborationError):
            registry.verify_parent_source(self.root)
        shutil.copyfile(registry.fixture_root() / "execute.py", code)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("DELETE FROM engineering_acceptances")
        with self.assertRaises(CollaborationError):
            registry.verify_parent_source(self.root)

    def test_only_run_day_body_may_change_and_effects_remain_blocked(self):
        registry.validate_source(self.source)
        permitted = self.source.replace("events: list[dict] = []", "intent_binding = {'package_id': ctx.package_id}\n    events: list[dict] = []", 1)
        registry.validate_source(permitted)
        for replacement in ("import os", "open('outside', 'w')", "ctx.__class__", "eval('1')", "state = None",
                            "def helper():\n        return 1"):
            candidate = self.source.replace("events: list[dict] = []", replacement + "\n    events: list[dict] = []", 1)
            with self.subTest(replacement=replacement), self.assertRaises(CollaborationError):
                registry.validate_source(candidate)
        with self.assertRaises(CollaborationError):
            registry.validate_source(self.source + "\nprint('changed')\n")

    def test_declared_scalar_snapshot_reads_are_allowed_without_reflection(self):
        fields = ", ".join(repr(name) + ": row." + name for name in registry.PARAMETER_FIELD_NAMES)
        insertion = "row = ctx.params.get('000001.SZ')\n    snapshot = {" + fields + "}\n    if type(snapshot['symbol']) is not str:\n        raise ContractError('invalid snapshot')"
        candidate = self.source.replace("events: list[dict] = []", insertion + "\n    events: list[dict] = []", 1)
        registry.validate_source(candidate)
        for forbidden in ("row.__dict__", "getattr(row, 'entry')", "row.__dataclass_fields__"):
            candidate = self.source.replace("events: list[dict] = []", "row = ctx.params.get('000001.SZ')\n    snapshot = " + forbidden + "\n    events: list[dict] = []", 1)
            with self.subTest(forbidden=forbidden), self.assertRaises(CollaborationError):
                registry.validate_source(candidate)

    def test_dependency_excerpt_is_exact_and_never_runs_full_research_engine(self):
        functions = ast.parse(registry.helper_excerpt()).body
        self.assertEqual([item.name for item in functions], ["cents", "price", "quantity", "geometry"])
        self.assertNotIn("numpy", registry.helper_excerpt())
        self.assertNotEqual(registry.command_registry_hash(), ex02_registry.command_registry_hash())
        self.assertNotEqual(registry.environment_hash(), ex02_registry.environment_hash())

    def test_path_overflow_is_rejected_before_workspace_creation(self):
        source = registry.fixture_root().parents[1]
        manager = Ex03Workspace(source / ("x" * 90), source)
        with self.assertRaises(EngineeringError):
            manager.prepare("long_path_probe")
        self.assertFalse(manager.directory.exists())

    def test_draft_design_cannot_prepare_or_read_parent_authority(self):
        source = self.root / "source"
        target = source / "fixtures/ex03"
        shutil.copytree(registry.fixture_root(), target)
        config = json.loads((target / "config.json").read_text(encoding="utf-8"))
        config["draft"] = True
        (target / "config.json").write_text(json.dumps(config), encoding="utf-8")
        manager = Ex03Workspace(source / "data", source)
        with patch.object(manager, "_preflight_paths", return_value={}), patch.object(registry, "verify_parent_source") as parent:
            with self.assertRaises(EngineeringError) as caught:
                manager.prepare("draft_probe")
        self.assertEqual(caught.exception.code, "ex03_design_not_frozen")
        parent.assert_not_called()
        self.assertFalse(manager.directory.exists())

    def test_frozen_design_text_must_match_registered_digest(self):
        source = self.root / "source"
        target = source / "fixtures/ex03"
        shutil.copytree(registry.fixture_root(), target)
        config = json.loads((target / "config.json").read_text(encoding="utf-8"))
        config.update(draft=False, design={"text": "Changed design text", "text_sha256": "0" * 64})
        (target / "config.json").write_text(json.dumps(config), encoding="utf-8")
        manager = Ex03Workspace(source / "data", source)
        with patch.object(manager, "_preflight_paths", return_value={}), patch.object(registry, "verify_parent_source") as parent:
            with self.assertRaises(EngineeringError) as caught:
                manager.prepare("digest_probe")
        self.assertEqual(caught.exception.code, "ex03_design_not_frozen")
        parent.assert_not_called()


    def test_wrong_command_or_hash_produces_no_success_receipt(self):
        for command, expected in (("unregistered", registry.SOURCE_HASHES["execute.py"]), (registry.COMMAND_ID, "0" * 64)):
            output = self.root / "invalid"
            result = subprocess.run([sys.executable, "-I", "-B", str(registry.fixture_root() / "run_pilot_checks.py"),
                                     command, expected, str(output)], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assertFalse((output / registry.RESULT_FILE).exists())


class Ex03ServiceTests(unittest.TestCase):
    def setUp(self):
        from collaboration.engineering_service import EngineeringService

        self.store = Mock(project_root=registry.fixture_root().parents[1] / ".ex03")
        self.store.replay_engineering_command.return_value = None
        self.plan = {"objective": "EX03 controlled intent repair", "allowed_paths": ["execute.py"],
                     "forbidden_paths": [name for name in registry.RUNTIME_FILES if name != "execute.py"]}
        self.store.get_task.return_value = {"plan_revision": {"content": self.plan}}
        self.store.get_engineering.return_value = {"workspace": None, "state": "unprepared"}
        self.service = EngineeringService(self.store, registry.fixture_root().parents[1])

    def test_service_projection_exposes_exact_registered_scope_without_execution(self):
        with patch.object(self.service, "profiles", return_value=[]), patch("collaboration.engineering_service.worker_status", return_value={"available": False}):
            result = self.service.get("task")
        self.assertEqual(result["selected_adapter_id"], registry.ADAPTER_ID)
        self.assertEqual(result["adapter_status"], "registered")
        self.assertIn("EX02", result["adapter_notice"])
        self.assertFalse(result["backtest_applicable"])
        self.assertFalse(result["agent_workspace_enabled"])
        self.assertEqual(result["pilot_spec"]["allowed_paths"], ["execute.py"])
        self.assertEqual(next(item for item in result["adapters"] if item["adapter_id"] == registry.ADAPTER_ID)["allowed_paths"], ["execute.py"])
        self.store.command.assert_not_called()

    def test_backtest_and_experiment_are_rejected_before_store_write(self):
        for action in ("register_experiment", "run_backtest"):
            with self.subTest(action=action), self.assertRaises(CollaborationError) as caught:
                self.service.command("task", action, {}, expected_version=1, actor="owner", idempotency_key="explicit")
            self.assertEqual(caught.exception.code, "backtest_not_applicable")
        self.store.command.assert_not_called()

    def test_owner_action_is_forwarded_once_without_automatic_continuation(self):
        payload = {"adapter_id": registry.ADAPTER_ID}
        self.service.command("task", "prepare_workspace", payload, expected_version=1, actor="owner", idempotency_key="explicit")
        self.store.command.assert_called_once_with("task", "prepare_workspace", payload, server_context={},
                                                   expected_version=1, actor="owner", idempotency_key="explicit")



class Ex03ModelPacketTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ex3p_", dir=registry.fixture_root().parents[1] / "proof")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def packet(self, action):
        from collaboration.engineering_model_jobs import model_packet

        state = {"validations": [], "reviews": [], "findings": []}
        store = Mock(project_root=self.root)
        store.get_engineering.return_value = state
        store.get_task.return_value = {"plan_revision": {"content": {"acceptance_criteria": ["Intent binding"]}}}
        files = {"execute.py": "editable source", "run_pilot_checks.py": "fixed checker", "config.json": "frozen design"}
        manifest = {"run_pilot_checks.py": {"sha256": "f" * 64}}
        workspace = Mock(code_path="execute.py")
        workspace.build_delivery_context.return_value = {"files": files, "manifest": manifest}
        job = {"task_id": "task", "action": action, "payload": {}, "workspace": {"adapter_id": registry.ADAPTER_ID},
               "current_delivery": {"delivery_id": "delivery", "tree_hash": "tree", "manifest": manifest}}
        result = model_packet(store, job, workspace)
        header, encoded = result.split("\nBEGIN_EVIDENCE_JSON\n", 1)
        packet = json.loads(encoded.rsplit("\nEND_EVIDENCE_JSON", 1)[0])
        self.assertIn("run_pilot_checks.py", files)
        self.assertEqual(state, {"validations": [], "reviews": [], "findings": []})
        return header, packet

    def test_implementation_gets_exact_ex03_schema_and_all_accepted_check_names(self):
        with patch("collaboration.engineering_model_jobs._ex02_verified_source_evidence", side_effect=AssertionError("No source read for proposal")):
            header, packet = self.packet("request_model_proposal")
        self.assertIn("EX03 intent-version design", header)
        self.assertIn("EX01", header)
        self.assertIn("EX02", header)
        self.assertNotIn("relative_hashes", header)
        self.assertNotIn("run_pilot_checks.py", packet["files"])
        self.assertEqual(packet["frozen_checker"]["command_id"], registry.COMMAND_ID)
        self.assertEqual(packet["frozen_checker"]["check_names"], [*registry.ORIGINAL_TEST_NAMES, *registry.ORACLE_NAMES])
        self.assertEqual(packet["frozen_checker"]["checks"], registry.CHECK_COUNT)
        self.assertEqual(packet["base_delivery_id"], "delivery")

    def test_review_and_acceptance_inherit_honest_feature_source_scope(self):
        source = {"verification_status": "source_bytes_verified_only", "production_csv_certified": False,
                  "feature_execution_performed": False, "host_checks_promoted_to_native": False}
        preservation = {"scope": "source-scope unit test double; actual verification has separate fail-closed tests",
                        "native_test_verification": False, "engineering_acceptance": False}
        for action in ("request_review", "request_acceptance"):
            with self.subTest(action=action), \
                    patch("collaboration.engineering_model_jobs._ex02_verified_source_evidence", return_value=source) as collect, \
                    patch("collaboration.engineering_model_jobs._ex03_verified_preservation", return_value=preservation) as preserve:
                header, packet = self.packet(action)
                collect.assert_called_once_with()
                preserve.assert_called_once()
                self.assertEqual(packet["files"]["run_pilot_checks.py"], "fixed checker")
                self.assertEqual(packet["verified_source_evidence"], [source])
                self.assertEqual(packet["verified_preservation_evidence"], preservation)
                self.assertIn("does not establish execution", header)
                self.assertIn("does not certify production CSV", header)


if __name__ == "__main__":
    unittest.main()
