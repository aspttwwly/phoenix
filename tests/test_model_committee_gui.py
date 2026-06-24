import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from execution_gatekeeper import run_execution_gate
from model_committee import collect_context_paths
from model_committee_gui import (
    format_semantic_gate_summary,
    patch_auto_repair_diff_format_allowed,
    patch_diff_check_failure_guidance,
    patch_repair_current_diff_enabled,
    resolve_patch_target_inputs,
    semantic_gate_summary_from_patch_loop,
    task_plan_patch_lab_inputs,
)
from task_plan_generator import generate_task_plan, resolve_task_plan_decision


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


class PatchLabRepairGuiTests(unittest.TestCase):
    def test_repair_current_diff_button_is_enabled_only_for_unchecked_diff(self) -> None:
        self.assertTrue(patch_repair_current_diff_enabled(diff_ready=True, diff_checked=False, busy=False))
        self.assertFalse(patch_repair_current_diff_enabled(diff_ready=False, diff_checked=False, busy=False))
        self.assertFalse(patch_repair_current_diff_enabled(diff_ready=True, diff_checked=True, busy=False))
        self.assertFalse(patch_repair_current_diff_enabled(diff_ready=True, diff_checked=False, busy=True))

    def test_patch_check_failure_guidance_points_to_visible_repair_action(self) -> None:
        guidance = patch_diff_check_failure_guidance()

        self.assertIn("Repair Current Diff", guidance)
        self.assertIn("Check Current Diff", guidance)
        self.assertIn("Do not approve or apply", guidance)

    def test_auto_diff_repair_only_runs_for_direct_diff(self) -> None:
        self.assertTrue(patch_auto_repair_diff_format_allowed("direct_diff"))
        self.assertFalse(patch_auto_repair_diff_format_allowed("patch_task_queue"))
        self.assertFalse(patch_auto_repair_diff_format_allowed("function_patch"))
        self.assertFalse(patch_auto_repair_diff_format_allowed(""))


class TaskPlanGuiHelperTests(unittest.TestCase):
    def test_relative_patch_target_inputs_resolve_under_allowed_root(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "strategy.py"
            target.write_text("print('ok')\n", encoding="utf-8")

            resolved = resolve_patch_target_inputs(root, ["strategy.py"])
            context_files, notes = collect_context_paths(resolved)

        self.assertEqual([str(target.resolve())], context_files)
        self.assertEqual([], notes)

    def test_task_plan_patch_lab_inputs_fill_stage_requirement(self) -> None:
        plan = generate_task_plan(
            user_task="Add task handoff checks.",
            committee_report="Patch Lab should execute the confirmed stage.",
            attachments=["D:/AI_APP/model_committee_v291/model_committee_gui.py"],
            project_root="D:/AI_APP/model_committee_v291",
        )
        plan["status"] = "ready_for_execution"
        plan["locked"] = True

        inputs = task_plan_patch_lab_inputs(plan)

        self.assertEqual(inputs["stage_id"], "S1")
        self.assertEqual(inputs["owner_role"], "patch_lab")
        self.assertTrue(inputs["confirmed"])
        self.assertIn("Task Plan Execution", inputs["requirement"])

    def test_unresolved_task_plan_conflict_blocks_gatekeeper(self) -> None:
        plan = generate_task_plan(
            user_task="优化寻优脚本性能，但保持回测结果不变。",
            committee_report="IndBank(tr_x_all) conflicts with IndBank(tr_x) for shared cache.",
            project_root="D:/AI_APP/model_committee_v291",
        )

        blocked = run_execution_gate(plan, stage_id="S1", require_clean_repo=False, require_tracked_targets=False)

        self.assertFalse(blocked.ok)
        self.assertTrue(any("Unresolved conflicts" in item for item in blocked.blockers))

        resolved = resolve_task_plan_decision(
            plan,
            prompt_id="conflict:C001",
            selected_option="strict_semantic_preservation",
        )
        resolved["status"] = "ready_for_execution"
        resolved["locked"] = True
        ready = run_execution_gate(resolved, stage_id="S1", require_clean_repo=False, require_tracked_targets=False)

        self.assertTrue(ready.ok, ready.to_dict())


if __name__ == "__main__":
    unittest.main()
