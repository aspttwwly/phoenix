"""Evidence-only rework still needs fresh execution and an independent model run."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from collaboration.domain import CollaborationError
from tests import test_engineering_api as api_fixture
from tests import test_engineering_store as store_fixture
from web.api.engineering_models import EngineeringCommandRequest, FindingResponse


class AdditionalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = store_fixture.EngineeringStoreTests(methodName="runTest")
        original = tempfile.TemporaryDirectory
        with patch.object(store_fixture.tempfile, "TemporaryDirectory",
                          side_effect=lambda: original(prefix=".ex02e_", dir=Path(__file__).resolve().parents[1])):
            self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def case(self, *, verdict="unverified", kind="additional_evidence", status="fixed", respond=True):
        fixture = self.fixture
        delivery = fixture.prepare()
        experiment = fixture.experiment(delivery)
        tests = fixture.validation(delivery)
        backtest = fixture.validation(delivery, "backtest", experiment)
        finding = {"finding_id": "evidence-one", "severity": "major", "title": "Source evidence missing",
                   "path": "strategy.py", "description": "The source contract has not been independently inspected",
                   "expected_change": "Provide primary evidence and rerun fixed checks", "evidence_refs": [tests["validation_id"]]}
        review = fixture.review(delivery, [tests, backtest], verdict=verdict, findings=[finding])
        self.assertEqual(review["status"], "succeeded", review.get("reason"))
        case = {"delivery": delivery, "experiment": experiment, "tests": tests, "backtest": backtest,
                "finding": finding, "review": review["review"]}
        if respond:
            self.respond(case, kind=kind, status=status)
        return case

    def respond(self, case, *, kind="additional_evidence", status="fixed"):
        response = {"finding_id": case["finding"]["finding_id"], "status": status,
                    "explanation": "Owner requests an independent evidence check; this is not approval."}
        if kind is not None:
            response["resolution_kind"] = kind
        return self.fixture.command("request_rework", {"review_id": case["review"]["review_id"],
                                                       "reason": "Inspect additional primary evidence", "finding_responses": [response]})

    def retest(self, case, *, exit_code=0):
        fixture = self.fixture
        return [fixture.validation(case["delivery"], exit_code=exit_code),
                fixture.validation(case["delivery"], "backtest", case["experiment"])]

    def resolve(self, case, validations, *, verdict="pass"):
        return self.fixture.review(case["delivery"], validations, verdict=verdict,
                                   resolved=[case["finding"]["finding_id"]])

    def assert_open(self):
        current = self.fixture.snapshot()
        self.assertNotEqual(current["findings"][0]["status"], "resolved")
        self.assertEqual(current["engineering_result"], "unverified")

    def test_default_and_explicit_code_change_still_require_a_new_delivery(self):
        for kind in (None, "code_change"):
            with self.subTest(kind=kind):
                if kind is not None:
                    self.fixture.doCleanups()
                    self.setUp()
                case = self.case(kind=kind)
                self.assertEqual(self.fixture.snapshot()["findings"][0]["resolution_kind"], "code_change")
                result = self.resolve(case, self.retest(case))
                self.assertEqual(result["status"], "blocked")
                self.assert_open()

    def test_same_delivery_additional_evidence_without_new_retests_is_rejected(self):
        case = self.case()
        before = copy.deepcopy(self.fixture.snapshot()["findings"][0])
        self.assertEqual(before["resolution_kind"], "additional_evidence")
        self.assertEqual(before["status"], "fixed_reported")
        result = self.resolve(case, [case["tests"], case["backtest"]])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.fixture.snapshot()["findings"][0], before)
        self.assert_open()

    def test_every_required_kind_must_be_retested_after_the_owner_response(self):
        case = self.case()
        fresh_tests = self.fixture.validation(case["delivery"])
        result = self.resolve(case, [fresh_tests, case["backtest"]])
        self.assertEqual(result["status"], "blocked")
        self.assert_open()

    def test_retests_after_finding_but_before_owner_response_are_still_too_old(self):
        case = self.case(respond=False)
        validations = self.retest(case)
        self.respond(case)
        result = self.resolve(case, validations)
        self.assertEqual(result["status"], "blocked")
        self.assert_open()

    def test_failed_or_tampered_current_retests_cannot_close_the_finding(self):
        case = self.case()
        failed = self.retest(case, exit_code=1)
        result = self.resolve(case, failed, verdict="unverified")
        self.assertEqual(result["status"], "blocked")
        self.assert_open()

    def test_changed_log_makes_a_fresh_pass_stale_and_cannot_close(self):
        case = self.case()
        validations = self.retest(case)
        (self.fixture.root / validations[0]["stdout"]["path"]).write_text("changed after observation", encoding="utf-8")
        result = self.resolve(case, validations)
        self.assertEqual(result["status"], "blocked")
        self.assert_open()

    def test_owner_claim_without_model_run_never_closes_even_after_retests(self):
        case = self.case()
        validations = self.retest(case)
        fixture = self.fixture
        fixture.command("request_review", {"delivery_id": case["delivery"]["delivery_id"], "profile_id": fixture.profile()["profile_id"]},
                        server_context={"profile_snapshot": fixture.profile()})
        job = fixture.claim()
        report = {"schema": "phoenix_engineering_review_v1", "delivery_bundle_hash": case["delivery"]["delivery_bundle_hash"],
                  "verdict": "pass", "summary": "An owner claim cannot be a model source", "findings": [],
                  "resolved_finding_ids": [case["finding"]["finding_id"]], "evidence_refs": [item["validation_id"] for item in validations]}
        result = fixture.store.finish_engineering_job(job["job_id"], {
            "status": "succeeded", "executed": True, "tree_stopped": True, "artifacts": [],
            "review": {"review_id": "owner-only", "delivery_id": case["delivery"]["delivery_id"], "raw_report": json.dumps(report),
                       "qualified": True, "report_valid": True, "evidence_valid": True}})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(fixture.snapshot()["reviews"]), 1)
        self.assert_open()

    def test_fresh_verified_retests_and_completed_independent_review_can_close_same_delivery(self):
        case = self.case()
        validations = self.retest(case)
        before = self.fixture.snapshot()["findings"][0]
        for item in validations:
            self.assertEqual(item["verification_status"], "verified")
            self.assertEqual(item["status"], "passed")
            self.assertGreater(item["created_at"], before["response_at"])
        result = self.resolve(case, validations)
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        current = self.fixture.snapshot()
        finding = current["findings"][0]
        self.assertEqual(finding["status"], "resolved")
        self.assertEqual(finding["resolved_delivery_id"], case["delivery"]["delivery_id"])
        self.assertEqual(finding["resolved_review_id"], result["review"]["review_id"])
        self.assertEqual(current["current_delivery_id"], case["delivery"]["delivery_id"])
        self.assertEqual(len(current["deliveries"]), 1)
        self.assertEqual(current["engineering_result"], "unverified")
        self.assertEqual(self.fixture.store.get_task(self.fixture.task["task_id"])["status"], "ready")

    def test_original_code_rework_cannot_be_relabelled_as_evidence_only(self):
        case = self.case(verdict="rework")
        result = self.resolve(case, self.retest(case))
        self.assertEqual(result["status"], "blocked")
        self.assert_open()

    def test_original_needs_decision_review_can_be_resolved_with_fresh_evidence(self):
        case = self.case(verdict="needs_decision")
        result = self.resolve(case, self.retest(case))
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        self.assertEqual(self.fixture.snapshot()["findings"][0]["status"], "resolved")

    def test_new_review_must_explicitly_resolve_the_recorded_id(self):
        case = self.case()
        result = self.fixture.review(case["delivery"], self.retest(case), resolved=[])
        self.assertEqual(result["status"], "blocked")
        self.assert_open()

    def test_disputed_response_cannot_use_same_delivery_evidence_exception(self):
        case = self.case(status="disputed")
        result = self.resolve(case, self.retest(case))
        self.assertEqual(result["status"], "blocked")
        self.assert_open()

    def test_invalid_and_future_owner_response_times_remain_closed(self):
        for timestamp in ("not-a-time", "2050-01-01T00:00:00+00:00"):
            with self.subTest(timestamp=timestamp):
                if timestamp != "not-a-time":
                    self.fixture.doCleanups()
                    self.setUp()
                case = self.case(respond=False)
                with patch("collaboration.engineering_store._now", return_value=timestamp):
                    self.respond(case)
                result = self.resolve(case, self.retest(case))
                self.assertEqual(result["status"], "blocked")
                self.assert_open()

    def test_invalid_resolution_kind_is_rejected_by_store_without_mutation(self):
        case = self.case(respond=False)
        before = self.fixture.snapshot()
        for kind in (True, None, "auto_pass", ["additional_evidence"]):
            with self.subTest(kind=kind), self.assertRaises(CollaborationError):
                self.fixture.command("request_rework", {"review_id": case["review"]["review_id"], "reason": "Invalid kind",
                    "finding_responses": [{"finding_id": case["finding"]["finding_id"], "status": "fixed",
                                           "explanation": "Invalid owner classification", "resolution_kind": kind}]})
        self.assertEqual(self.fixture.snapshot(), before)


class AdditionalEvidenceApiTests(unittest.TestCase):
    def test_schema_default_and_strict_enum_preserve_the_legacy_payload(self):
        response = {"finding_id": "f1", "status": "fixed", "explanation": "Next controlled check"}
        self.assertEqual(FindingResponse.model_validate(response).resolution_kind, "code_change")
        body = {"expected_version": 3, "action": "request_rework", "payload": {
            "review_id": "r1", "reason": "Inspect evidence", "finding_responses": [response]}}
        self.assertEqual(EngineeringCommandRequest.model_validate(body).payload, body["payload"])
        for kind in ("code_change", "additional_evidence"):
            valid = copy.deepcopy(body)
            valid["payload"]["finding_responses"][0]["resolution_kind"] = kind
            self.assertEqual(EngineeringCommandRequest.model_validate(valid).payload, valid["payload"])
        for kind in (True, None, "auto_pass", ["additional_evidence"]):
            invalid = copy.deepcopy(body)
            invalid["payload"]["finding_responses"][0]["resolution_kind"] = kind
            with self.subTest(kind=kind), self.assertRaises(ValidationError):
                EngineeringCommandRequest.model_validate(invalid)

    @unittest.skipUnless(api_fixture.WEB_AVAILABLE, "FastAPI/httpx unavailable")
    def test_api_forwards_explicit_kind_and_rejects_invalid_before_service(self):
        fixture = api_fixture.EngineeringApiTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        payload = {"review_id": "review_1", "reason": "Independent evidence inspection", "finding_responses": [
            {"finding_id": "finding_1", "status": "fixed", "explanation": "Check source contract",
             "resolution_kind": "additional_evidence"}]}
        fixture.post("request_rework", payload)
        self.assertEqual(fixture.service.calls[-1][3], payload)
        before = len(fixture.service.calls)
        payload["finding_responses"][0]["resolution_kind"] = "auto_pass"
        fixture.post("request_rework", payload, 422)
        self.assertEqual(len(fixture.service.calls), before)


if __name__ == "__main__":
    unittest.main()
