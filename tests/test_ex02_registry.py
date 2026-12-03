"""EX02 flat capture, parent lineage, narrow scope and honest failing baseline."""
from __future__ import annotations

import ast
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from collaboration import ex02_registry as registry
from collaboration.domain import CollaborationError
from collaboration.engineering_workspace import EngineeringError
from collaboration.ex02_workspace import Ex02Workspace


class Ex02RegistryTests(unittest.TestCase):
    def test_flat_filename_alone_cannot_select_this_project_capture(self):
        from collaboration.pilot_registry import adapter_for_plan

        registered = {"objective": "EX02 controlled repair", "allowed_paths": ["execute.py"],
                      "forbidden_paths": [name for name in registry.RUNTIME_FILES if name != "execute.py"]}
        self.assertEqual(adapter_for_plan(registered), registry.ADAPTER_ID)
        for content in ({"allowed_paths": ["execute.py"]},
                        {**registered, "objective": "Unrelated executor"},
                        {**registered, "objective": "EX020 unrelated executor"},
                        {**registered, "forbidden_paths": registered["forbidden_paths"] + ["engine.py"]},
                        {**registered, "forbidden_paths": ["run_pilot_checks.py", "config.json", "data.json"]},
                        {**registered, "allowed_paths": ["execute.py", "extra.py"]}):
            with self.subTest(content=content), self.assertRaises(CollaborationError):
                adapter_for_plan(content)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=registry.fixture_root().parents[1]/"proof")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.original = (registry.fixture_root()/"execute.py").read_text(encoding="utf-8")

    def test_flat_capture_is_pinned_to_accepted_ex01_parent(self):
        manifest = registry.fixture_manifest()
        self.assertEqual(set(manifest),set(registry.RUNTIME_FILES))
        self.assertTrue(all("/" not in name for name in manifest))
        for name,expected in registry.SOURCE_HASHES.items():
            self.assertEqual(manifest[name]["sha256"],expected)
        spec = registry.spec()
        self.assertEqual(spec["allowed_paths"],["execute.py"])
        self.assertEqual(spec["source"]["parent_delivery_id"],registry.PARENT_DELIVERY_ID)
        self.assertEqual(spec["backtest"]["status"],"not_applicable")
        self.assertFalse(spec["data"]["raw_market_data_included"])
        self.assertFalse(spec["agent_workspace_enabled"])
        self.assertIn("EX03",spec["known_remaining_issues"])
        self.assertFalse(spec["config"]["draft"])
        design = spec["config"]["design"]
        self.assertEqual(design["text_sha256"],hashlib.sha256(design["text"].encode("utf-8")).hexdigest())

    def test_dependency_and_parent_provenance_drift_fail_closed(self):
        alternate = self.base/"source"
        copied = alternate/"fixtures"/"ex02"
        shutil.copytree(registry.fixture_root(),copied)
        engine = copied/"engine.py"
        engine.write_bytes(engine.read_bytes()+b"\n# altered\n")
        with self.assertRaises(CollaborationError):
            registry.fixture_manifest(alternate)
        shutil.copyfile(registry.fixture_root()/"engine.py",engine)
        provenance = json.loads((copied/"provenance.json").read_text(encoding="utf-8"))
        provenance["parent_delivery_id"] = "other"
        (copied/"provenance.json").write_text(json.dumps(provenance),encoding="utf-8")
        with self.assertRaises(CollaborationError):
            registry.fixture_manifest(alternate)

    def test_original_and_accepted_parent_are_read_only_and_detect_drift(self):
        source = self.base/"original"
        for name in registry.ORIGINAL_SOURCE_HASHES:
            path = source/name
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(registry.fixture_root()/Path(name).name,path)
        original_code = source/next(iter(registry.ORIGINAL_SOURCE_HASHES))
        ex01_original = registry.fixture_root().parent/"mr_ex01_v1"/next(iter(registry.ORIGINAL_SOURCE_HASHES))
        shutil.copyfile(ex01_original,original_code)
        with patch.object(registry,"SOURCE_ROOT",source):
            self.assertTrue(registry.verify_original_source()["read_only"])
            original_code.write_bytes(original_code.read_bytes()+b"\n")
            with self.assertRaises(CollaborationError):
                registry.verify_original_source()
        parent = self.base/registry.PARENT_PATH
        parent.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(registry.fixture_root()/"execute.py",parent)
        self.assertTrue(registry.verify_parent_source(self.base)["read_only"])
        parent.write_bytes(parent.read_bytes()+b"\n")
        with self.assertRaises(CollaborationError):
            registry.verify_parent_source(self.base)

    def test_context_excerpt_is_exact_four_original_pure_functions(self):
        excerpt = registry.helper_excerpt()
        self.assertEqual([node.name for node in ast.parse(excerpt).body],["cents","price","quantity","geometry"])
        source = (registry.fixture_root()/"engine.py").read_text(encoding="utf-8-sig")
        for node in ast.parse(excerpt).body:
            original = next(item for item in ast.parse(source).body if isinstance(item,ast.FunctionDef) and item.name == node.name)
            self.assertEqual(ast.dump(node,include_attributes=False),ast.dump(original,include_attributes=False))
        self.assertNotIn("import numpy",excerpt)

    def test_body_only_numeric_validation_scope_is_supported(self):
        registry.validate_source(self.original)
        candidate = self.original.replace("events: list[dict] = []",
            "factor = 1.0\n    if type(factor) not in (int, float) or not math.isfinite(factor) or factor <= 0:\n        raise ContractError('factor')\n    events: list[dict] = []",1)
        registry.validate_source(candidate)
        registry.validate_source("# coding: utf-8\n"+self.original)

    def test_effects_type_introspection_and_noneditable_changes_are_rejected(self):
        insertions = ("import os", "open('outside','w')", "ctx.__class__", "eval('1')",
            "type(ctx).__dict__", "klass = type(ctx); klass.__dict__", "type('X', (), {})",
            "math = 1", "state = None", "def nested():\n        return 1")
        candidates = [self.original.replace("events: list[dict] = []",value+"\n    events: list[dict] = []",1) for value in insertions]
        candidates += [self.original.replace("EPS = 1e-9","EPS = 1.0",1),
            self.original.replace("def run_day(state: AccountState, day: str, ctx: Context)","def run_day(state: AccountState, day: str, ctx: Context, extra=None)",1),
            self.original+"\nprint('changed')\n", "# coding: unicode_escape\n"+self.original]
        for candidate in candidates:
            with self.subTest(candidate=candidate[:30]),self.assertRaises(CollaborationError):
                registry.validate_source(candidate)

    def run_harness(self,*,expected=None,command=None):
        output = self.base/"out"
        process = subprocess.run([sys.executable,"-I","-B",str(registry.fixture_root()/"run_pilot_checks.py"),
            command or registry.COMMAND_ID,expected or registry.SOURCE_HASHES["execute.py"],str(output)],capture_output=True,timeout=30)
        receipt_path = output/registry.RESULT_FILE
        receipt = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else None
        return process,receipt

    def test_baseline_preserves_ex01_and_honestly_exposes_ex02(self):
        process,receipt = self.run_harness()
        self.assertEqual(process.returncode,1,process.stderr.decode(errors="replace"))
        self.assertEqual(receipt["checks"],registry.CHECK_COUNT)
        self.assertFalse(receipt["success"])
        self.assertTrue(all(item["passed"] for item in receipt["original_tests"]))
        self.assertEqual([item["name"] for item in receipt["original_tests"]],list(registry.ORIGINAL_TEST_NAMES))
        self.assertEqual([item["name"] for item in receipt["oracle_checks"]],list(registry.ORACLE_NAMES))
        failed = {item["name"] for item in receipt["oracle_checks"] if not item["passed"]}
        self.assertIn("ex02_factor_increase_no_false_loss_or_stop",failed)
        self.assertIn("ex02_non_one_entry_factor",failed)
        self.assertIn("ex02_invalid_current_factor_rejected_atomically",failed)
        self.assertEqual(receipt["failed"],22)
        json.dumps(receipt,allow_nan=False)
        self.assertEqual(receipt["code_hash"],hashlib.sha256(self.original.encode("utf-8")).hexdigest())

    def test_wrong_hash_or_command_has_no_success_receipt(self):
        for command,expected in (("unregistered",None),(None,"0"*64)):
            process,receipt = self.run_harness(command=command,expected=expected)
            self.assertEqual(process.returncode,2)
            self.assertIsNone(receipt)

    def test_command_and_runtime_identity_are_ex02_specific(self):
        from collaboration import ex01_registry
        self.assertEqual(len(registry.command_registry_hash()),64)
        self.assertEqual(len(registry.environment_hash()),64)
        self.assertNotEqual(registry.command_registry_hash(),ex01_registry.command_registry_hash())
        self.assertNotEqual(registry.environment_hash(),ex01_registry.environment_hash())

    def test_short_path_guard_rejects_future_overflow_before_prepare(self):
        source = registry.fixture_root().parents[1]
        workspace = Ex02Workspace(source/("x"*90),source)
        with self.assertRaises(EngineeringError):
            workspace.prepare("length_probe")
        self.assertFalse((workspace.directory).exists())


class Ex02ModelPacketTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=registry.fixture_root().parents[1]/"proof")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def packet(self, action="request_model_proposal", *, adapter=None, observations=None,
               include_artifact=True, result_observations=None, reviews=None):
        from collaboration.engineering_model_jobs import model_packet

        observations = observations if observations is not None else {"factor_case": {"equity": 100000., "events": []}}
        summary = {"checks": 41, "failed": 0, "success": True, "observations": observations,
                   "other_summary_field": {"preserved": True}}
        result = {**summary, "observations": observations if result_observations is None else result_observations}
        result_text = json.dumps(result)
        artifact_path = self.base/"result.json"
        artifact_path.write_text(result_text,encoding="utf-8")
        artifact = {"path": "result.json", "sha256": hashlib.sha256(result_text.encode("utf-8")).hexdigest(),
                    "size_bytes": len(result_text.encode("utf-8"))}
        validation = {"validation_id": "eval_packet", "kind": "tests", "status": "passed",
                      "verification_status": "verified", "summary": summary, "stale": False,
                      "command_id": registry.COMMAND_ID, "isolation_receipt": {"verified": True}}
        if include_artifact:
            validation["result_artifact"] = artifact
        state = {"validations": [validation], "reviews": reviews or [], "findings": []}
        state_before = copy.deepcopy(state)
        store = Mock(project_root=self.base)
        store.get_engineering.return_value = state
        store.get_task.return_value = {"plan_revision": {"content": {"acceptance_criteria": ["Frozen checks pass"]}}}
        manifest = {"run_pilot_checks.py": {"sha256": "f"*64, "size_bytes": 123}}
        files = {"execute.py": "editable source", "run_pilot_checks.py": "fixed checker source",
                 "config.json": "frozen design"}
        workspace = Mock(code_path="execute.py")
        workspace.build_delivery_context.return_value = {"files": files, "manifest": manifest,
                                                       "delivery_bundle_hash": "bundle"}
        job = {"task_id": "task_packet", "action": action, "payload": {},
               "workspace": {"adapter_id": adapter or registry.ADAPTER_ID},
               "current_delivery": {"delivery_id": "edel_packet", "tree_hash": "tree", "manifest": manifest}}
        encoded = model_packet(store,job,workspace)
        self.last_header = encoded.split("\nBEGIN_EVIDENCE_JSON\n",1)[0]
        packet = json.loads(encoded.split("\nBEGIN_EVIDENCE_JSON\n",1)[1].rsplit("\nEND_EVIDENCE_JSON",1)[0])
        self.assertEqual(state,state_before,"Packet serialization must not mutate stored validation evidence")
        self.assertIn("run_pilot_checks.py",files,"The workspace source mapping must remain intact")
        return packet,workspace,summary,result_text

    def test_ex02_proposal_omits_only_checker_source_and_keeps_delivery_hash_and_all_names(self):
        packet,workspace,summary,result_text = self.packet()
        self.assertEqual(packet["files"],{"execute.py": "editable source", "config.json": "frozen design"})
        checker = packet["frozen_checker"]
        self.assertIs(checker["source_omitted"],True)
        self.assertEqual(checker["sha256"],"f"*64)
        self.assertEqual(checker["command_id"],registry.COMMAND_ID)
        self.assertEqual(checker["checks"],41)
        self.assertEqual(checker["check_names"],[*registry.ORIGINAL_TEST_NAMES,*registry.ORACLE_NAMES])
        self.assertEqual(packet["manifest"]["run_pilot_checks.py"]["sha256"],checker["sha256"])
        validation = packet["validations"][0]
        self.assertEqual(validation["summary"],{key:value for key,value in summary.items() if key != "observations"})
        self.assertEqual(validation["result_artifact_text"],result_text)
        self.assertEqual(json.loads(result_text)["observations"],summary["observations"])
        self.assertEqual(validation["isolation_receipt"],{"verified": True})
        workspace.verify_artifacts.assert_called_once()

    def test_sol_review_and_acceptance_keep_checker_and_observations(self):
        for action in ("request_review","request_acceptance"):
            with self.subTest(action=action):
                packet,_,summary,result_text = self.packet(action)
                self.assertNotIn("frozen_checker",packet)
                self.assertEqual(packet["files"]["run_pilot_checks.py"],"fixed checker source")
                self.assertEqual(packet["validations"][0]["summary"],{key:value for key,value in summary.items() if key != "observations"})
                self.assertEqual(packet["validations"][0]["result_artifact_text"],result_text)
                self.assertEqual(json.loads(result_text)["observations"],summary["observations"])
                self.assertEqual(packet["verified_source_evidence"][0]["verification_status"],"source_bytes_verified_only")
                self.assertIn("Independently inspect the actual FeatureStore producer source",self.last_header)
                self.assertIn("does not establish execution",self.last_header)

    def test_non_ex02_roles_keep_existing_checker_and_summary_without_reading_source(self):
        from collaboration.pilot_registry import EX01_ADAPTER_ID

        with patch("collaboration.engineering_model_jobs._ex02_verified_source_evidence",side_effect=AssertionError("Unexpected original-source read")):
            for adapter in (EX01_ADAPTER_ID,"recoverable_sample_v1"):
                for action in ("request_model_proposal","request_review","request_acceptance"):
                    with self.subTest(adapter=adapter,action=action):
                        packet,_,summary,result_text = self.packet(action,adapter=adapter)
                        self.assertNotIn("frozen_checker",packet)
                        self.assertNotIn("verified_source_evidence",packet)
                        self.assertEqual(packet["files"]["run_pilot_checks.py"],"fixed checker source")
                        self.assertEqual(packet["validations"][0]["summary"],summary)
                        self.assertEqual(packet["validations"][0]["result_artifact_text"],result_text)

    def test_all_ex02_roles_without_complete_matching_artifact_keep_observations(self):
        cases = ({"include_artifact": False}, {"observations": {"large": "x"*25000}},
                 {"result_observations": {"different": True}})
        for action in ("request_model_proposal","request_review","request_acceptance"):
            for kwargs in cases:
                with self.subTest(action=action,case=kwargs.keys()):
                    packet,_,summary,result_text = self.packet(action,**kwargs)
                    self.assertEqual(packet["validations"][0]["summary"],summary)
                    if kwargs.get("include_artifact",True):
                        self.assertEqual(packet["validations"][0]["result_artifact_text"],result_text[:24000])

    def test_ex02_proposal_does_not_read_or_attach_original_feature_source(self):
        with patch("collaboration.engineering_model_jobs._ex02_verified_source_evidence",side_effect=AssertionError("Proposal must not read source")):
            packet,_,_,_ = self.packet()
        self.assertNotIn("verified_source_evidence",packet)

    def test_actual_producer_source_is_read_only_complete_and_only_byte_verified(self):
        from collaboration.engineering_model_jobs import _ex02_verified_source_evidence

        source = registry.SOURCE_ROOT/"osc_optimizer/src/osc_optimizer/mr_structure/indicators.py"
        before = source.read_bytes()
        evidence = _ex02_verified_source_evidence()
        self.assertEqual(evidence["source_path"],str(source))
        self.assertEqual(evidence["source_text"].encode("utf-8"),before)
        self.assertEqual(evidence["sha256"],"3c072eda20eaa7675056acde7056f970d06b5f0d28ef47cb9fdfa525285c1cbe")
        self.assertEqual(evidence["size_bytes"],len(before))
        self.assertEqual(evidence["verification_status"],"source_bytes_verified_only")
        self.assertFalse(evidence["feature_execution_performed"])
        self.assertFalse(evidence["host_checks_promoted_to_native"])
        self.assertFalse(evidence["production_csv_certified"])
        self.assertEqual(source.read_bytes(),before)

    def test_invalid_source_hash_size_encoding_missing_file_or_directory_closes_packet(self):
        for kind,payload in (("hash",b"# changed source\n"),("size",b"x"*65537),
                             ("encoding",b"\xff"),("missing",None),("directory",None)):
            root = self.base/kind
            source = root/"osc_optimizer/src/osc_optimizer/mr_structure/indicators.py"
            source.parent.mkdir(parents=True)
            if payload is not None:
                source.write_bytes(payload)
            elif kind == "directory":
                source.mkdir()
            for action in ("request_review","request_acceptance"):
                with self.subTest(kind=kind,action=action),patch.object(registry,"SOURCE_ROOT",root),self.assertRaises(ValueError):
                    self.packet(action)

    def test_source_link_or_parent_reparse_point_closes_packet(self):
        root = self.base/"linked"
        source = root/"osc_optimizer/src/osc_optimizer/mr_structure/indicators.py"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"# link rejection occurs before reading or hashing\n")
        for linked in (source,source.parent):
            for action in ("request_review","request_acceptance"):
                with self.subTest(linked=str(linked),action=action),patch.object(registry,"SOURCE_ROOT",root),patch(
                        "collaboration.engineering_model_jobs.is_link",side_effect=lambda path, target=linked: path == target),self.assertRaises(ValueError):
                    self.packet(action)

    def test_source_identity_does_not_promote_host_supplement_claims(self):
        host = {"review_id":"host_supplement","verification_status":"unverified","stale":False,
                "raw_report":"Host-only 25-check report claims success; not a native validation"}
        for action in ("request_review","request_acceptance"):
            with self.subTest(action=action):
                packet,_,_,_ = self.packet(action,reviews=[host])
                self.assertEqual(packet["reviews"],[host])
                evidence = packet["verified_source_evidence"][0]
                self.assertEqual(evidence["verification_status"],"source_bytes_verified_only")
                self.assertFalse(evidence["host_checks_promoted_to_native"])
                self.assertFalse(evidence["feature_execution_performed"])
                self.assertFalse(evidence["production_csv_certified"])


if __name__ == "__main__":
    unittest.main()
