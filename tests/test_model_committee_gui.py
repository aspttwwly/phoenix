import unittest

from model_committee_gui import format_semantic_gate_summary, semantic_gate_summary_from_patch_loop


class SemanticGateGuiSummaryTests(unittest.TestCase):
    def test_summary_surfaces_blocking_semantic_review(self) -> None:
        result = {
            "schema": "phoenix_autopilot_patch_loop_v1",
            "loop_id": "patch_loop_test",
            "status": "semantic_review_blocked",
            "semantic_review_required": True,
            "iterations": [
                {
                    "iteration": 1,
                    "session_id": "patch_1",
                    "status": "semantic_review_blocked",
                    "semantic_review": {
                        "required": True,
                        "ok": False,
                        "verdict": "BLOCK",
                        "reason": "Scope drift detected.",
                        "models": ["semantic_model"],
                        "dry_run": False,
                        "apply_blocked": True,
                    },
                    "artifacts": {
                        "semantic_review": {
                            "review_path": "patch_sessions/patch_1/semantic_review.json",
                            "summary_path": "patch_sessions/patch_1/semantic_review.md",
                        }
                    },
                }
            ],
        }

        summary = semantic_gate_summary_from_patch_loop(result)
        text = format_semantic_gate_summary(summary)

        self.assertEqual(summary["verdict"], "BLOCK")
        self.assertTrue(summary["apply_blocked"])
        self.assertEqual(summary["apply_blocked_text"], "Yes")
        self.assertEqual(summary["reason"], "Scope drift detected.")
        self.assertEqual(summary["models"], ["semantic_model"])
        self.assertIn("summary_path", [item["label"] for item in summary["evidence_files"]])
        self.assertIn("Apply blocked by gate: Yes", text)
        self.assertIn("Scope drift detected.", text)

    def test_summary_marks_missing_review_as_not_evaluated(self) -> None:
        result = {
            "schema": "phoenix_autopilot_patch_loop_v1",
            "status": "waiting_for_approval",
            "semantic_review_required": True,
            "next_action": "Open Patch Lab and approve deliberately.",
            "iterations": [{"iteration": 1, "session_id": "patch_1", "status": "waiting_for_approval"}],
        }

        summary = semantic_gate_summary_from_patch_loop(result)

        self.assertEqual(summary["verdict"], "NO REVIEW")
        self.assertIsNone(summary["apply_blocked"])
        self.assertEqual(summary["apply_blocked_text"], "Not evaluated")
        self.assertEqual(summary["reason"], "Open Patch Lab and approve deliberately.")


if __name__ == "__main__":
    unittest.main()
