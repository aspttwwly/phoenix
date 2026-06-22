import datetime as dt
import tempfile
import unittest
from pathlib import Path

from task_plan_generator import (
    build_patch_lab_requirement,
    first_executable_stage_id,
    generate_task_plan,
    resolve_task_plan_decision,
    summarize_task_plan,
    task_plan_decision_prompts,
)
from task_plan_schema import validate_task_plan


class TaskPlanGeneratorTests(unittest.TestCase):
    def test_generates_valid_plan_for_regular_system_task(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            target = root / "workflow.py"
            target.write_text("VALUE = 1\n", encoding="utf-8")

            plan = generate_task_plan(
                user_task="Add task handoff checks.",
                committee_report="The system should enforce stage ownership.",
                attachments=[str(target)],
                project_root=root,
                models=["planner"],
                now=dt.datetime(2026, 6, 22, 12, 0, 0),
            )

        result = validate_task_plan(plan)
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(plan["status"], "analysis_completed")
        self.assertEqual(plan["source_assets"]["target_files"], ["workflow.py"])
        self.assertEqual(first_executable_stage_id(plan), "S1")
        self.assertIn("python -m py_compile workflow.py", plan["validation_plan"]["commands"])

    def test_quant_indbank_conflict_requires_short_user_decision(self) -> None:
        report = (
            "The optimizer compares IndBank(tr_x_all) with IndBank(tr_x). "
            "A shared full-window cache may speed up the backtest but alter signals."
        )

        plan = generate_task_plan(
            user_task="优化寻优脚本性能，但保持回测结果不变。",
            committee_report=report,
            project_root="D:/AI_APP/model_committee_v291",
            now=dt.datetime(2026, 6, 22, 12, 0, 0),
        )

        result = validate_task_plan(plan)
        self.assertFalse(result.ok)
        self.assertEqual(plan["status"], "requires_user_decision")
        self.assertEqual(plan["conflicts"][0]["conflict_type"], "semantic_preservation_vs_shared_cache")
        prompts = task_plan_decision_prompts(plan)
        self.assertEqual(prompts[0]["prompt_id"], "conflict:C001")
        self.assertEqual([item["label"] for item in prompts[0]["options"]], ["保持原口径", "接受新口径"])

    def test_resolving_conflict_returns_analysis_completed_plan(self) -> None:
        plan = generate_task_plan(
            user_task="优化寻优脚本性能，但保持回测结果不变。",
            committee_report="IndBank(tr_x_all) conflicts with IndBank(tr_x) for shared cache.",
            project_root="D:/AI_APP/model_committee_v291",
            now=dt.datetime(2026, 6, 22, 12, 0, 0),
        )

        updated = resolve_task_plan_decision(
            plan,
            prompt_id="conflict:C001",
            selected_option="strict_semantic_preservation",
            resolved_by="user",
            now=dt.datetime(2026, 6, 22, 12, 5, 0),
        )

        result = validate_task_plan(updated)
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(updated["status"], "analysis_completed")
        self.assertEqual(updated["conflicts"][0]["status"], "resolved")
        self.assertEqual(updated["conflicts"][0]["selected_option"], "strict_semantic_preservation")

    def test_patch_lab_requirement_and_summary_are_human_readable(self) -> None:
        plan = generate_task_plan(
            user_task="Add task handoff checks.",
            committee_report="The patch stage should append evidence.",
            project_root="D:/AI_APP/model_committee_v291",
            now=dt.datetime(2026, 6, 22, 12, 0, 0),
        )

        requirement = build_patch_lab_requirement(plan, stage_id="S1")
        summary = summarize_task_plan(plan)

        self.assertIn("Task Plan Execution", requirement)
        self.assertIn("Stage: S1", requirement)
        self.assertIn("Task Plan", summary)
        self.assertIn("Decision prompts: 0", summary)


if __name__ == "__main__":
    unittest.main()
