"""EX03 independent reviewers receive full evidence once, never truncated copies."""
from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from collaboration.domain import content_hash
from collaboration.engineering_model_jobs import _ex03_verified_preservation, model_packet

ROOT = Path(__file__).resolve().parents[1]


class EvidenceWorkspace:
    code_path = "execute.py"

    def __init__(self, root, context):
        self.root, self.context, self.verified = root, context, []
        self.source_root = ROOT
        self.after_verify = None

    def build_delivery_context(self, _workspace, _delivery):
        return copy.deepcopy(self.context)

    def verify_artifacts(self, artifacts):
        for item in artifacts:
            raw = (self.root / item["path"]).read_bytes()
            if len(raw) != item["size_bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
                raise ValueError("Artifact was modified")
            self.verified.append(item["path"])
            if self.after_verify:
                self.after_verify(item)
        return True


class Ex03ContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ex3ctx_", dir=ROOT / "proof")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.result = {"schema": "phoenix_mr_ex03_checks_v1", "checks": 63, "failed": 0, "success": True,
            "observations": {"large": "x" * 26000, "last_observation": {"retained": "RESULT_TAIL"}},
            "original_tests": [{"name": "old_invariant", "passed": True}],
            "oracle_checks": [{"name": "new_invariant", "passed": True}], "unknown_result_field": [1, True, None]}
        self.source_evidence = {"verification_status": "source_bytes_verified_only", "source_text": "ENTIRE_PRODUCER",
            "production_csv_certified": False, "feature_execution_performed": False, "host_checks_promoted_to_native": False}
        self.preservation_evidence = {"schema": "phoenix_ex03_preservation_verification_v1",
            "verification_status": "host_byte_and_logical_fingerprints_verified_read_only",
            "baseline_sha256": "6e42b277ab86fb2f00cc125cdd336e7ecbc2fbad1976e87f0dc4de9d7f2931e4",
            "delivery_id": "edel_current", "delivery_bundle_hash": "bound-bundle",
            "approval_binding": {"goal_revision_id": "goal_exact"}, "checked_at": "test_observation_time",
            "observation_sha256": "a" * 64, "read_only": True, "native_test_verification": False,
            "engineering_acceptance": False, "release_authorized": False,
            "counts": {"original_files": 44, "databases": 6, "tables": 219, "rows": 4165,
                       "parent_runtime": 8, "snapshot_files": 338, "archives": 5}}

    def artifact(self, name, text):
        raw = text.encode("utf-8")
        (self.root / name).write_bytes(raw)
        return {"path": name, "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}

    def prepare(self, *, result_text=None, summary=None, stdout_text=None, registration=None, action="request_review",
                adapter="mr_ex03_v1", isolation_text=None):
        result_text = json.dumps(self.result, indent=2) if result_text is None else result_text
        stdout_text = json.dumps(self.result, separators=(",", ":")) + "\n" if stdout_text is None else stdout_text
        summary = copy.deepcopy(self.result) if summary is None else summary
        files = {"execute.py": "ENTIRE_SOURCE_BEGIN\n" + "s" * 26000 + "\nENTIRE_SOURCE_END",
            "run_pilot_checks.py": "ENTIRE_CHECKER_BEGIN\n" + "c" * 30000 + "\nENTIRE_CHECKER_END",
            "config.json": json.dumps({"frozen": True, "design": "FULL_DESIGN"}, indent=2),
            "data.json": json.dumps({"raw_market_data_included": False, "units": "frozen"})}
        manifest = {name: {"sha256": hashlib.sha256(value.encode()).hexdigest(), "size_bytes": len(value.encode())}
                    for name, value in files.items()}
        registration = {"config": json.loads(files["config.json"]), "data": json.loads(files["data.json"]),
                        "harness_sha256": manifest["run_pilot_checks.py"]["sha256"]} if registration is None else registration
        validation = {"validation_id": "eval_exact", "kind": "tests", "status": "passed", "verification_status": "verified",
            "command_id": "mr_ex03_checks_v1", "delivery_id": "edel_current", "delivery_bundle_hash": "bound-bundle",
            "exit_code": 0, "summary": summary, "stale": False,
            "stdout": self.artifact("stdout.txt", stdout_text), "stderr": self.artifact("stderr.txt", "all check lines retained"),
            "result_artifact": self.artifact("result.json", result_text),
            "isolation_artifact": self.artifact("isolation.json", isolation_text or json.dumps({"native": True, "binding": "intact"})),
            "isolation_receipt": {"verified": True, "process_binding": "retained", "native": True}}
        self.state = {"validations": [validation], "reviews": [{"review_id": "old-review", "raw_report": "do not edit this report"}],
                      "findings": [{"finding_id": "open-finding", "status": "open"}]}
        self.criteria = ["EX01/EX02 invariant", "EX03 original intent never mixes versions"]
        self.task = {"plan_revision": {"content": {"acceptance_criteria": self.criteria}}}
        self.store = SimpleNamespace(project_root=self.root, get_engineering=lambda _id: self.state,
            get_task=lambda _id: self.task)
        self.context = {"files": files, "manifest": manifest, "source_registration": registration,
                        "boundary": "No real market data or production authorization", "delivery_bundle_hash": "bound-bundle"}
        self.workspace = EvidenceWorkspace(self.root, self.context)
        self.job = {"task_id": "task_context", "action": action, "payload": {}, "workspace": {"adapter_id": adapter},
                    "current_delivery": {"delivery_id": "edel_current", "tree_hash": "tree", "manifest": manifest}}
        return validation, files

    def application(self, *, terminal_lf=True):
        binding = {"goal_revision_id": "goal_exact", "goal_hash": "goal_hash", "plan_revision_id": "plan_exact", "plan_hash": "plan_hash"}
        patch_text = "diff --git a/execute.py b/execute.py\n--- a/execute.py\n+++ b/execute.py\n@@ -1 +1 @@\n-old\n+new"
        if not terminal_lf:
            patch_text += "\n"
        applied_text = patch_text if patch_text.endswith("\n") else patch_text + "\n"
        proposal = {"proposal_id": "proposal_exact", "task_id": self.job["task_id"], "base_delivery_id": "edel_parent",
            "approval_binding": binding, "patch_text": patch_text, "patch_hash": hashlib.sha256(patch_text.encode()).hexdigest(),
            "created_at": "original_proposal_time", "created_by": "local_owner", "source": "real implementation", "linked_finding_ids": []}
        proposal["proposal_hash"] = content_hash(proposal)
        decision = {"status": "approved", "actor": "local_owner", "created_at": "separate_approval_time",
            "proposal_hash": proposal["proposal_hash"], "approval_binding": binding, "reason": "This exact patch only; owner-authorized stage trigger"}
        derived = "a different derived Git diff, retained in original delivery"
        current = self.job["current_delivery"]
        current.update(task_id=self.job["task_id"], job_id="ejob_apply", parent_delivery_id="edel_parent", write_mode="proposal_apply",
            approval_binding=binding, patch_sha256=hashlib.sha256(applied_text.encode()).hexdigest(),
            diff=derived, diff_hash=hashlib.sha256(derived.encode()).hexdigest(), delivery_bundle_hash="bound-bundle", code_hash="code",
            backup_ref="managed-original-backup", backup_files={"files/execute.py": "parent_source"})
        current["patch_hash"] = current["patch_sha256"]
        result_delivery = copy.deepcopy(current)
        dispatch = {"action": "apply_proposal", "approval_binding": binding, "job_id": "ejob_apply", "started_at": "dispatch_time"}
        envelope = {"delivery": result_delivery, "executed": True, "status": "succeeded", "tree_stopped": True}
        artifacts = [self.artifact("dispatch.json", json.dumps(dispatch)), self.artifact("apply-result.json", json.dumps(envelope))]
        artifacts[0]["kind"], artifacts[1]["kind"] = "dispatch", "execution_result"
        apply_job = {"job_id": "ejob_apply", "task_id": self.job["task_id"], "action": "apply_proposal", "status": "succeeded", "executed": True,
            "created_by": "local_owner", "created_at": "apply_time", "current_delivery_id": "edel_parent", "approval_binding": binding,
            "payload": {"proposal_id": "proposal_exact", "proposal": proposal},
            "result": {**envelope, "artifacts": artifacts, "elapsed_seconds": 1.0}}
        self.job["approval_binding"] = binding
        self.context.update(approval_binding=binding, diff=derived)
        self.task.update(task_id=self.job["task_id"], goal_revision_id="goal_exact", plan_revision_id="plan_exact", rework_count=0)
        self.state.update(current_delivery_id="edel_current", current_approval_binding=binding, jobs=[apply_job],
            proposals=[{**proposal, **decision, "stale": True, "stale_reasons": ["base_delivery_changed"]},
                {"proposal_id": "unrelated_history", "patch_text": "NEVER_INCLUDE_UNRELATED_HISTORY"}],
            proposal_decisions={"proposal_exact": decision})
        return apply_job, proposal, decision

    def encode(self):
        before_state, before_context = copy.deepcopy(self.state), copy.deepcopy(self.context)
        with (patch("collaboration.engineering_model_jobs._ex02_verified_source_evidence", return_value=self.source_evidence),
              patch("collaboration.engineering_model_jobs._ex03_verified_preservation", return_value=self.preservation_evidence) as verification):
            encoded = model_packet(self.store, self.job, self.workspace)
            self.preservation_calls = verification.call_args_list
        self.assertEqual(self.state, before_state, "Never rewrite historical validation/report records")
        self.assertEqual(self.context, before_context, "Never drop source from the managed context")
        packet = json.loads(encoded.split("\nBEGIN_EVIDENCE_JSON\n", 1)[1].rsplit("\nEND_EVIDENCE_JSON", 1)[0])
        return encoded, packet

    def test_complete_duplicate_result_is_kept_once_with_original_descriptors(self):
        for action in ("request_review", "request_acceptance"):
            with self.subTest(action=action):
                original, files = self.prepare(action=action)
                encoded, packet = self.encode()
                validation = packet["validations"][0]
                self.assertEqual(validation["summary"], self.result)
                self.assertEqual(validation["summary"]["observations"]["last_observation"]["retained"], "RESULT_TAIL")
                for text_name, artifact in (("result_artifact_text", "result_artifact"), ("stdout_text", "stdout")):
                    reference = validation[text_name]
                    self.assertEqual(reference["same_as"], "#/validations/0/summary")
                    self.assertEqual(reference["representation"], "identical_complete_json_value")
                    self.assertEqual(reference["artifact_sha256"], original[artifact]["sha256"])
                    self.assertEqual(reference["artifact_path"], original[artifact]["path"])
                    self.assertEqual(validation[artifact], original[artifact])
                self.assertEqual(packet["files"], files)
                self.assertEqual(packet["verified_source_evidence"], [self.source_evidence])
                self.assertEqual(validation["isolation_receipt"], original["isolation_receipt"])
                self.assertEqual(validation["isolation_artifact_text"], json.dumps({"native": True, "binding": "intact"}))
                self.assertEqual(packet["acceptance_criteria"], self.criteria)
                self.assertEqual(packet["boundary"], self.context["boundary"])
                self.assertEqual(packet["reviews"], self.state["reviews"])
                self.assertEqual(packet["findings"], self.state["findings"])
                self.assertIn("does not remove any checks, failures, isolation receipts", encoded)
                for name in ("config", "data"):
                    reference = packet["source_registration"][name]
                    self.assertEqual(reference["same_as"], "#/files/" + name + ".json")
                    self.assertEqual(reference["file_sha256"], packet["manifest"][name + ".json"]["sha256"])

    def test_different_summary_and_stdout_remain_complete_even_beyond_old_24k_limit(self):
        changed = copy.deepcopy(self.result)
        changed["failed"], changed["success"] = 1, False
        changed["oracle_checks"][0]["passed"] = False
        stdout = json.dumps({**self.result, "stdout_only_failure": "DO_NOT_HIDE"})
        original, _ = self.prepare(summary=changed, stdout_text=stdout)
        original["status"], original["exit_code"] = "failed", 1
        _, packet = self.encode()
        actual = packet["validations"][0]
        self.assertEqual(actual["summary"], changed)
        self.assertEqual(json.loads(actual["result_artifact_text"]), self.result)
        self.assertGreater(len(actual["result_artifact_text"]), 24000)
        self.assertEqual(actual["stdout_text"], stdout)
        self.assertEqual(actual["status"], "failed")
        self.assertEqual(actual["exit_code"], 1)

    def test_matching_stdout_can_reference_full_result_when_summary_differs(self):
        self.prepare(summary={"failed": 1, "summary_only": "KEEP"})
        _, packet = self.encode()
        actual = packet["validations"][0]
        self.assertEqual(actual["summary"], {"failed": 1, "summary_only": "KEEP"})
        self.assertEqual(json.loads(actual["result_artifact_text"]), self.result)
        self.assertEqual(actual["stdout_text"]["same_as"], "#/validations/0/result_artifact_text")

    def test_incomplete_stdout_is_preserved_and_never_called_a_duplicate(self):
        incomplete = json.dumps(self.result)[:-10]
        self.prepare(stdout_text=incomplete)
        _, packet = self.encode()
        self.assertEqual(packet["validations"][0]["stdout_text"], incomplete)

    def test_bool_int_float_nonfinite_and_ambiguous_json_never_fake_identity(self):
        cases = [('{"value":true}', {"value": 1}), ('{"value":1}', {"value": 1.0}),
                 ('{"value":NaN}', {"value": float("nan")}), ('{"value":Infinity}', {"value": float("inf")}),
                 ('{"value":true,"value":false}', {"value": False})]
        for result_text, summary in cases:
            with self.subTest(result_text=result_text):
                self.prepare(result_text=result_text, summary=summary, stdout_text="not a result JSON")
                # NaN in the persisted summary is invalid evidence, but must not
                # be silently converted to a same_as reference or to a pass.
                before_summary = self.state["validations"][0]["summary"]
                with (patch("collaboration.engineering_model_jobs._ex02_verified_source_evidence", return_value=self.source_evidence),
                      patch("collaboration.engineering_model_jobs._ex03_verified_preservation", return_value=self.preservation_evidence)):
                    encoded = model_packet(self.store, self.job, self.workspace)
                actual = json.loads(encoded.split("\nBEGIN_EVIDENCE_JSON\n", 1)[1].rsplit("\nEND_EVIDENCE_JSON", 1)[0])["validations"][0]
                self.assertEqual(actual["result_artifact_text"], result_text)
                self.assertNotIn("same_as", actual["summary"])
                self.assertIs(self.state["validations"][0]["summary"], before_summary)

    def test_registration_content_or_type_difference_is_not_hidden(self):
        registration = {"config": {"frozen": 1, "design": "FULL_DESIGN"},
                        "data": {"raw_market_data_included": False, "units": "DIFFERENT"}}
        self.prepare(registration=registration)
        _, packet = self.encode()
        self.assertEqual(packet["source_registration"], registration)

    def test_native_isolation_text_also_remains_complete(self):
        isolation = json.dumps({"padding": "n" * 26000, "final_binding": "NATIVE_ISOLATION_TAIL"})
        self.prepare(isolation_text=isolation)
        _, packet = self.encode()
        self.assertEqual(packet["validations"][0]["isolation_artifact_text"], isolation)

    def test_larger_than_64k_is_verified_then_rejected_without_truncation(self):
        self.prepare(result_text=json.dumps({"over_limit": "x" * (64 * 1024)}))
        with self.assertRaisesRegex(ValueError, "64 KiB"):
            self.encode()
        self.assertIn("result.json", self.workspace.verified)

    def test_bytes_changed_after_verification_are_rejected(self):
        self.prepare()
        self.workspace.after_verify = lambda artifact: (self.root / artifact["path"]).write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.encode()

    def test_other_adapters_and_proposal_keep_their_existing_representation(self):
        for adapter, action in (("mr_ex02_v1", "request_review"), ("mr_ex03_v1", "request_model_proposal"),
                                ("recoverable_sample_v1", "request_acceptance")):
            with self.subTest(adapter=adapter, action=action):
                self.prepare(adapter=adapter, action=action)
                _, packet = self.encode()
                validation = packet["validations"][0]
                self.assertIsInstance(validation["result_artifact_text"], str)
                self.assertEqual(len(validation["result_artifact_text"]), 24000)
                self.assertEqual(validation["summary"], self.result)

    def test_current_exact_approval_application_and_distinct_patch_representations(self):
        for action in ("request_review", "request_acceptance"):
            for terminal_lf in (False, True):
                with self.subTest(action=action, terminal_lf=terminal_lf):
                    self.prepare(action=action)
                    apply_job, proposal, decision = self.application(terminal_lf=terminal_lf)
                    encoded, packet = self.encode()
                    evidence = packet["current_application_evidence"]
                    self.assertEqual(packet["diff"], proposal["patch_text"])
                    self.assertEqual(evidence["proposal"]["proposal_hash"], proposal["proposal_hash"])
                    self.assertEqual(evidence["proposal"]["created_at"], "original_proposal_time")
                    self.assertEqual(evidence["decision"]["created_at"], decision["created_at"])
                    self.assertEqual(evidence["apply_job"]["artifacts"], apply_job["result"]["artifacts"])
                    self.assertTrue(evidence["apply_job"]["artifact_bytes_verified"])
                    self.assertIn("apply-result.json", self.workspace.verified)
                    self.assertIn("dispatch.json", self.workspace.verified)
                    self.assertEqual(evidence["approved_patch"]["applied_transform"], "append_one_terminal_LF_hunk_delimiter" if terminal_lf else "none")
                    self.assertEqual(evidence["derived_diff"]["sha256"], self.job["current_delivery"]["diff_hash"])
                    self.assertNotIn("same_as", evidence["derived_diff"])
                    self.assertNotEqual(evidence["approved_patch"]["sha256"], evidence["derived_diff"]["sha256"])
                    self.assertNotIn("NEVER_INCLUDE_UNRELATED_HISTORY", encoded)
                    self.assertEqual(packet["files"], self.context["files"])
                    self.assertEqual(packet["validations"][0]["summary"], self.result)

    def test_mismatched_or_unapproved_application_lineage_is_rejected(self):
        changes = (
            lambda j, p, d: d.update(status="pending"),
            lambda j, p, d: d.update(proposal_hash="other_proposal"),
            lambda j, p, d: d.update(approval_binding={"goal_revision_id": "old"}),
            lambda j, p, d: j.update(current_delivery_id="wrong_parent"),
            lambda j, p, d: j.update(executed=False),
            lambda j, p, d: j["result"].update(tree_stopped=False),
            lambda j, p, d: p.update(patch_text=p["patch_text"] + "UNAPPROVED_CHANGE"),
            lambda j, p, d: j["result"]["delivery"].update(delivery_bundle_hash="other_bundle"),
            lambda j, p, d: self.job.update(approval_binding={"goal_revision_id": "old"}),
            lambda j, p, d: self.job["current_delivery"].update(patch_sha256="different_application"),
        )
        for index, change in enumerate(changes):
            with self.subTest(change=index):
                self.prepare()
                args = self.application()
                change(*args)
                with self.assertRaisesRegex(ValueError, "service records"):
                    self.encode()

    def test_application_receipts_are_verified_and_bound_before_presented(self):
        self.prepare()
        apply_job, _, _ = self.application()
        (self.root / "apply-result.json").write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "modified"):
            self.encode()
        self.prepare()
        apply_job, _, _ = self.application()
        wrong = {"action": "apply_proposal", "job_id": "different_job", "approval_binding": self.job["approval_binding"]}
        descriptor = self.artifact("dispatch.json", json.dumps(wrong))
        descriptor["kind"] = "dispatch"
        apply_job["result"]["artifacts"][0] = descriptor
        with self.assertRaisesRegex(ValueError, "service records"):
            self.encode()

    def test_host_report_is_complete_unverified_bound_and_never_promoted(self):
        self.prepare()
        self.application()
        text = json.dumps({"schema": "host_audit", "padding": "h" * 2000, "tail": "PRESERVATION_TAIL"})
        report = {"report_id": "report_host", "task_id": self.job["task_id"], "origin": "manual_import", "stale": False,
            "goal_revision_id": "goal_exact", "plan_revision_id": "plan_exact", "rework_count": 0,
            "verification_status": "unverified", "declared_verdict": "unverified", "executed": False, "text": text,
            "artifacts": [self.artifact("host-report.json", text)]}
        self.task["reports"] = [report, {**report, "report_id": "old_report", "stale": True},
            {**report, "report_id": "wrong_plan", "plan_revision_id": "old_plan"}]
        _, packet = self.encode()
        self.assertEqual(len(packet["host_reports"]), 1)
        actual = packet["host_reports"][0]
        self.assertEqual(actual["text"], text)
        self.assertIn("PRESERVATION_TAIL", actual["text"])
        self.assertEqual(actual["artifacts"], report["artifacts"])
        self.assertIn("host-report.json", self.workspace.verified)
        self.assertEqual(actual["evidence_level"], "host_report_unverified")
        self.assertEqual(actual["verification_status"], "unverified")
        self.assertFalse(actual["native_validation"])
        self.assertFalse(actual["engineering_acceptance"])
        self.assertNotIn("evidence_level", report)

    def test_application_evidence_is_ex03_review_accept_only(self):
        for adapter, action in (("mr_ex02_v1", "request_review"), ("mr_ex03_v1", "request_model_proposal")):
            with self.subTest(adapter=adapter, action=action):
                self.prepare(adapter=adapter, action=action)
                self.application()
                _, packet = self.encode()
                self.assertEqual(packet["diff"], self.context["diff"])
                self.assertNotIn("current_application_evidence", packet)
                self.assertNotIn("host_reports", packet)
                self.assertNotIn("verified_preservation_evidence", packet)
                self.assertEqual(self.preservation_calls, [])

    def test_fresh_preservation_runs_for_each_ex03_review_accept_without_promoting_host(self):
        for action in ("request_review", "request_acceptance"):
            with self.subTest(action=action):
                self.prepare(action=action)
                self.application()
                _, packet = self.encode()
                self.assertEqual(packet["verified_preservation_evidence"], self.preservation_evidence)
                self.assertEqual(len(self.preservation_calls), 1)
                args = self.preservation_calls[0].args
                self.assertIs(args[0], self.workspace)
                self.assertIs(args[1], self.job["current_delivery"])
                self.assertEqual(args[2], self.state["current_approval_binding"])
                self.assertEqual(packet["validations"][0]["summary"], self.result)
                self.assertFalse(packet["verified_preservation_evidence"]["native_test_verification"])
                self.assertFalse(packet["verified_preservation_evidence"]["engineering_acceptance"])

    def test_preservation_wrapper_requires_current_binding_and_honest_scope(self):
        self.prepare()
        self.application()
        self.preservation_evidence["approval_binding"] = self.state["current_approval_binding"]
        binding = self.state["current_approval_binding"]
        with patch("collaboration.ex03_preservation.verify_preservation", return_value=self.preservation_evidence) as verifier:
            actual = _ex03_verified_preservation(self.workspace, self.job["current_delivery"], binding)
            self.assertEqual(actual, self.preservation_evidence)
            verifier.assert_called_once_with(ROOT, self.job["current_delivery"], binding)
        changes = ({"delivery_id": "old_delivery"}, {"delivery_bundle_hash": "old_bundle"},
            {"approval_binding": {"goal_revision_id": "old_goal"}}, {"baseline_sha256": "b" * 64},
            {"native_test_verification": True}, {"engineering_acceptance": True}, {"release_authorized": True},
            {"read_only": False}, {"verification_status": "unverified"},
            {"counts": {**self.preservation_evidence["counts"], "archives": True}})
        for change in changes:
            with self.subTest(change=change):
                with patch("collaboration.ex03_preservation.verify_preservation", return_value={**self.preservation_evidence, **change}):
                    with self.assertRaisesRegex(ValueError, "incomplete, unbound"):
                        _ex03_verified_preservation(self.workspace, self.job["current_delivery"], binding)
        with patch("collaboration.ex03_preservation.verify_preservation", return_value={**self.preservation_evidence, "extra": "x" * 2500}):
            with self.assertRaisesRegex(ValueError, "complete preservation evidence exceeds"):
                _ex03_verified_preservation(self.workspace, self.job["current_delivery"], binding)

    def test_preservation_difference_stops_packet_instead_of_upgrading_import(self):
        self.prepare(action="request_acceptance")
        self.application()
        self.task["reports"] = [{"origin": "manual_import", "text": "preservation_passed=true", "stale": False,
            "goal_revision_id": "goal_exact", "plan_revision_id": "plan_exact", "rework_count": 0,
            "verification_status": "unverified", "artifacts": []}]
        with (patch("collaboration.engineering_model_jobs._ex02_verified_source_evidence", return_value=self.source_evidence),
              patch("collaboration.ex03_preservation.verify_preservation", side_effect=ValueError("Original file fingerprint changed"))):
            with self.assertRaisesRegex(ValueError, "Original file fingerprint changed"):
                model_packet(self.store, self.job, self.workspace)
        self.assertEqual(self.task["reports"][0]["verification_status"], "unverified")


if __name__ == "__main__":
    unittest.main()
