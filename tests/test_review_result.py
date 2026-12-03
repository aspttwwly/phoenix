import json
import unittest

from model_committee import CommitteeRunner
from review_result import (
    REVIEW_SCHEMA,
    aggregate_review_results,
    parse_review_result,
    review_gate_passed,
    review_subject_hash,
    verification_evidence_valid,
)


class ReviewResultTests(unittest.TestCase):
    subject = review_subject_hash({"diff": "candidate one"})
    refs = ("verification:fixture",)

    def report(self, **changes):
        report = {
            "schema": REVIEW_SCHEMA,
            "subject_hash": self.subject,
            "verdict": "APPROVE",
            "reason": "The inspected change matches the requirement and the supplied verification record.",
            "evidence_refs": list(self.refs),
        }
        report.update(changes)
        return json.dumps(report)

    def parse(self, output, **changes):
        options = {
            "transport_ok": True,
            "expected_subject_hash": self.subject,
            "evidence_refs": self.refs,
            "required_evidence_refs": self.refs,
        }
        options.update(changes)
        return parse_review_result(output, **options)

    def test_explicit_bound_report_separates_transport_and_review(self):
        for verdict in ("APPROVE", "ISSUES", "NEEDS_DECISION", "UNVERIFIED"):
            with self.subTest(verdict=verdict):
                result = self.parse(self.report(verdict=verdict))
                self.assertTrue(result["ok"])
                self.assertTrue(result["report_valid"])
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(review_gate_passed(result), verdict == "APPROVE")

    def test_empty_prose_legacy_conflicting_and_duplicate_reports_cannot_approve(self):
        duplicate = self.report().replace('"verdict": "APPROVE"', '"verdict": "APPROVE", "verdict": "ISSUES"')
        for output in ("", "Looks good.", "VERDICT: APPROVE\nNo issues.", self.report() + self.report(), duplicate):
            with self.subTest(output=output[:70]):
                result = self.parse(output)
                self.assertTrue(result["transport_ok"])
                self.assertFalse(result["report_valid"])
                self.assertEqual(result["verdict"], "UNVERIFIED")

    def test_missing_unknown_and_incomplete_evidence_cannot_approve(self):
        for refs in ([], ["invented:test"], ["source:known"]):
            with self.subTest(refs=refs):
                result = self.parse(self.report(evidence_refs=refs), evidence_refs=(*self.refs, "source:known"))
                self.assertTrue(result["report_valid"])
                self.assertFalse(result["evidence_valid"])
                self.assertFalse(review_gate_passed(result))

    def test_wrong_or_changed_subject_cannot_approve(self):
        wrong = self.parse(self.report(subject_hash="0" * 64))
        changed = self.parse(self.report(), subject_current=False)
        for result in (wrong, changed):
            self.assertFalse(result["subject_match"])
            self.assertEqual(result["verdict"], "UNVERIFIED")

    def test_dry_run_failed_transport_and_fenced_report(self):
        for options in ({"dry_run": True}, {"transport_ok": False}):
            result = self.parse(self.report(), **options)
            self.assertTrue(result["report_valid"])
            self.assertFalse(review_gate_passed(result))
        self.assertTrue(review_gate_passed(self.parse("```json\n" + self.report() + "\n```")))

    def test_empty_missing_and_conflicting_participants_fail_closed(self):
        variants = (
            [],
            [{"alias": "other", "ok": True, "output": self.report()}],
            [
                {"alias": "reviewer", "ok": True, "output": self.report()},
                {"alias": "other", "ok": True, "output": self.report(verdict="ISSUES")},
            ],
            [
                {"alias": "reviewer", "ok": True, "output": self.report()},
                {"alias": "other", "ok": False, "output": ""},
            ],
        )
        for raw in variants:
            with self.subTest(raw=raw):
                result = aggregate_review_results(
                    raw,
                    expected_subject_hash=self.subject,
                    evidence_refs=self.refs,
                    required_aliases=("reviewer",),
                )
                self.assertEqual(result["verdict"], "UNVERIFIED")
                self.assertFalse(review_gate_passed(result))

    def test_bare_ok_is_not_verification_evidence(self):
        complete = {"ok": True, "returncode": 0, "command": ["test-runner"], "stdout": "", "stderr": ""}
        self.assertTrue(verification_evidence_valid([complete]))
        for checks in ([], [{"ok": True}], [{**complete, "returncode": False}], [{**complete, "command": []}]):
            self.assertFalse(verification_evidence_valid(checks))

    def test_one_alias_cannot_silently_omit_a_required_role(self):
        expected = [("reviewer", "code"), ("reviewer", "quant")]
        code_review = {"alias": "reviewer", "role_id": "code", "ok": True, "output": self.report()}
        quant_review = {**code_review, "role_id": "quant"}
        for results in ([code_review], [code_review, code_review]):
            with self.subTest(results=results):
                summary = aggregate_review_results(
                    results,
                    expected_subject_hash=self.subject,
                    evidence_refs=self.refs,
                    required_participants=expected,
                )
                self.assertFalse(summary["report_valid"])
                self.assertEqual(summary["verdict"], "UNVERIFIED")
        complete = aggregate_review_results(
            [code_review, quant_review],
            expected_subject_hash=self.subject,
            evidence_refs=self.refs,
            required_participants=expected,
        )
        self.assertTrue(review_gate_passed(complete))

    def test_participant_manifest_includes_planner_and_configured_review_roles(self):
        runner = CommitteeRunner(
            {
                "settings": {"orchestrator_model": "one"},
                "providers": {"fixture": {"type": "openai_compatible", "base_url": "http://fixture.invalid"}},
                "models": {"one": {"provider": "fixture", "model": "fixture", "roles": ["code", "quant"]}},
            }
        )
        self.assertEqual(
            runner.expected_review_participants(["one"]), [("one", "planner"), ("one", "code"), ("one", "quant")]
        )


if __name__ == "__main__":
    unittest.main()
