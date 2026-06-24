import unittest
from pathlib import Path

from patch_result_recorder import record_patch_result, summarize_patch_result
from tests.test_execution_gatekeeper import ready_plan


class PatchResultRecorderTests(unittest.TestCase):
    def test_diff_missing_records_patch_blocked(self) -> None:
        plan = ready_plan(Path("D:/repo"))
        patch_result = {
            "diff_found": False,
            "patch_engine": {
                "ok": False,
                "message": "No structured patch payload found.",
                "candidate_count": 0,
            },
        }

        result = record_patch_result(plan, patch_result, stage_id="S2")

        self.assertFalse(result.ok)
        self.assertEqual(result.status, "patch_blocked")
        self.assertEqual(result.task_plan["status"], "patch_blocked")
        self.assertEqual(result.task_plan["workflow"][0]["status"], "blocked")
        self.assertIn("Patch payload did not contain a diff.", result.task_plan["workflow"][0]["blocked_reason"])
        self.assertEqual(len(result.task_plan["execution_log"]), 1)

    def test_zero_structured_candidates_records_patch_blocked(self) -> None:
        patch_result = {
            "diff_found": True,
            "diff": "diff --git a/a.py b/a.py\n",
            "patch_engine": {
                "ok": True,
                "candidate_count": 0,
            },
        }

        summary = summarize_patch_result(patch_result)

        self.assertEqual(summary["status"], "patch_blocked")
        self.assertEqual(summary["reason"], "Structured patch candidates were zero.")

    def test_direct_diff_fallback_allows_zero_structured_candidates(self) -> None:
        patch_result = {
            "diff_found": True,
            "diff": "diff --git a/a.py b/a.py\n",
            "direct_diff_fallback_used": True,
            "patch_engine": {
                "ok": True,
                "candidate_count": 0,
            },
        }

        summary = summarize_patch_result(patch_result)

        self.assertEqual(summary["status"], "execution_in_progress")

    def test_patch_check_failure_records_patch_blocked(self) -> None:
        plan = ready_plan(Path("D:/repo"))
        patch_result = {
            "diff_found": True,
            "diff": "diff --git a/a.py b/a.py\n",
            "patch_engine": {
                "ok": True,
                "candidate_count": 1,
            },
            "check": {
                "ok": False,
                "message": "Patch check failed: patch does not apply",
            },
        }

        result = record_patch_result(plan, patch_result, stage_id="S2")

        self.assertFalse(result.ok)
        self.assertEqual(result.status, "patch_blocked")
        self.assertEqual(result.task_plan["status"], "patch_blocked")
        self.assertEqual(result.task_plan["workflow"][0]["status"], "blocked")
        self.assertIn("patch does not apply", result.task_plan["workflow"][0]["blocked_reason"])

    def test_validation_failure_records_validation_failed(self) -> None:
        plan = ready_plan(Path("D:/repo"))
        patch_result = {
            "diff_found": True,
            "diff": "diff --git a/a.py b/a.py\n",
            "patch_engine": {
                "ok": True,
                "candidate_count": 1,
            },
            "apply_ok": True,
            "validation_ok": False,
            "validation_message": "Unit tests failed.",
        }

        result = record_patch_result(plan, patch_result, stage_id="S2")

        self.assertFalse(result.ok)
        self.assertEqual(result.status, "validation_failed")
        self.assertEqual(result.task_plan["workflow"][0]["status"], "failed")
        self.assertEqual(result.task_plan["workflow"][0]["blocked_reason"], "Unit tests failed.")

    def test_validation_success_records_validation_passed(self) -> None:
        plan = ready_plan(Path("D:/repo"))
        patch_result = {
            "diff_found": True,
            "diff": "diff --git a/a.py b/a.py\n",
            "patch_engine": {
                "ok": True,
                "candidate_count": 1,
            },
            "apply_ok": True,
            "validation_ok": True,
        }

        result = record_patch_result(plan, patch_result, stage_id="S2")

        self.assertTrue(result.ok)
        self.assertEqual(result.status, "validation_passed")
        self.assertEqual(result.task_plan["workflow"][0]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
