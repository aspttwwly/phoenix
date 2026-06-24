import json
import tempfile
import unittest
from pathlib import Path

from task_plan_schema import (
    is_valid_stage_status_transition,
    is_valid_task_status_transition,
    unresolved_conflicts,
    validate_task_plan,
    validate_task_plan_file,
)


def valid_plan():
    return {
        "schema_version": "0.1",
        "task_id": "TASK-20260622-000001",
        "task_title": "Task plan workflow",
        "task_type": "system_workflow_refactor",
        "created_at": "2026-06-22T00:00:01",
        "created_by": "multi_model_committee",
        "status": "analysis_completed",
        "background": {
            "user_goal": "Build an AI R&D workflow.",
            "current_problem": "Natural language handoff loses constraints.",
            "design_principle": "Use task_plan.json as the execution contract.",
        },
        "source_assets": {
            "project_root": "D:/AI_APP/model_committee_v291",
            "target_files": [],
            "reference_logs": [],
            "baseline_commit": None,
            "notes": "Do not assume target files exist.",
        },
        "recognized_baseline": {
            "what_user_accepts": ["Existing committee analysis is useful."],
            "what_user_wants_to_improve": ["Reduce handoff ambiguity."],
        },
        "semantic_invariants": [
            {
                "name": "unresolved_conflicts_block_patch",
                "description": "Unresolved conflicts block patch execution.",
                "validation": "Gatekeeper returns blocked.",
            }
        ],
        "allowed_changes": ["Add task plan schema module."],
        "forbidden_changes": ["Patch blocked tasks."],
        "conflicts": [
            {
                "conflict_id": "C001",
                "conflict_type": "handoff_ambiguity",
                "description": "Natural language may be reinterpreted.",
                "status": "resolved_by_design",
                "resolution": "Use a JSON task plan.",
            }
        ],
        "decision_points": [],
        "workflow": [
            {
                "stage_id": "S1",
                "stage_name": "Generate Task Plan Schema",
                "owner_role": "architect",
                "status": "pending",
                "objective": "Define required fields and state machine.",
                "inputs": ["Codex_Engineering_Task_Brief.md"],
                "outputs": ["task_plan_schema.py"],
                "acceptance_criteria": ["Required fields are validated."],
                "blocked_reason": None,
                "evidence": [],
            }
        ],
        "validation_plan": {
            "required": True,
            "validation_type": "unit_tests",
            "commands": ["python -m unittest tests.test_task_plan_schema"],
            "success_criteria": ["All tests pass."],
        },
        "handoff_protocol": {
            "single_source_of_truth": "task_plan.json",
            "rules": ["Each role reads the same task_plan.json."],
        },
        "execution_log": [],
        "final_review": {
            "required": True,
            "review_questions": ["Did schema validation work?"],
            "status": "pending",
        },
    }


class TaskPlanSchemaTests(unittest.TestCase):
    def test_valid_plan_passes(self) -> None:
        result = validate_task_plan(valid_plan())

        self.assertTrue(result.ok, result.to_dict())
        self.assertFalse(result.blocked)
        self.assertEqual(result.unresolved_conflicts, [])

    def test_missing_required_field_fails(self) -> None:
        plan = valid_plan()
        del plan["semantic_invariants"]

        result = validate_task_plan(plan)

        self.assertFalse(result.ok)
        self.assertIn("task_plan.semantic_invariants is required.", result.errors)

    def test_invalid_task_and_stage_statuses_fail(self) -> None:
        plan = valid_plan()
        plan["status"] = "almost_done"
        plan["workflow"][0]["status"] = "waiting"

        result = validate_task_plan(plan)

        self.assertFalse(result.ok)
        self.assertIn("task_plan.status has invalid value: almost_done", result.errors)
        self.assertIn("workflow[0].status has invalid value: waiting", result.errors)

    def test_unresolved_conflict_blocks_execution_ready_plan(self) -> None:
        plan = valid_plan()
        plan["status"] = "ready_for_execution"
        plan["conflicts"][0]["status"] = "requires_user_decision"

        result = validate_task_plan(plan)

        self.assertFalse(result.ok)
        self.assertTrue(result.blocked)
        self.assertEqual(result.unresolved_conflicts[0]["conflict_id"], "C001")
        self.assertIn("Unresolved conflicts block execution: C001", result.blockers)
        self.assertIn(
            "task_plan.status=ready_for_execution is not allowed with unresolved conflicts.",
            result.errors,
        )

    def test_required_validation_plan_without_commands_blocks(self) -> None:
        plan = valid_plan()
        plan["validation_plan"]["commands"] = []

        result = validate_task_plan(plan)

        self.assertFalse(result.ok)
        self.assertIn("Required validation_plan has no commands.", result.blockers)

    def test_blocked_stage_requires_blocked_reason(self) -> None:
        plan = valid_plan()
        plan["workflow"][0]["status"] = "blocked"

        result = validate_task_plan(plan)

        self.assertFalse(result.ok)
        self.assertIn("workflow[0].blocked_reason is required when stage status is blocked.", result.errors)

    def test_optional_stage_scope_validates_related_symbols(self) -> None:
        plan = valid_plan()
        plan["workflow"][0]["scope"] = {
            "editable_files": ["model_committee_gui.py"],
            "must_review_symbols": ["model_committee_gui.py:1-10 run"],
            "related_symbols": [
                {
                    "symbol": "run",
                    "file": "model_committee_gui.py",
                    "start_line": 1,
                    "end_line": 10,
                }
            ],
        }

        result = validate_task_plan(plan)

        self.assertTrue(result.ok, result.to_dict())

    def test_malformed_stage_scope_is_rejected(self) -> None:
        plan = valid_plan()
        plan["workflow"][0]["scope"] = {"related_symbols": [{"symbol": "run"}]}

        result = validate_task_plan(plan)

        self.assertFalse(result.ok)
        self.assertIn("workflow[0].scope.related_symbols[0].file is required.", result.errors)

    def test_transition_helpers_follow_protocol(self) -> None:
        self.assertTrue(is_valid_task_status_transition("draft", "analysis_completed"))
        self.assertTrue(is_valid_task_status_transition("analysis_completed", "requires_user_decision"))
        self.assertTrue(is_valid_task_status_transition("execution_in_progress", "blocked_requires_replanning"))
        self.assertTrue(is_valid_task_status_transition("blocked_requires_replanning", "analysis_completed"))
        self.assertFalse(is_valid_task_status_transition("draft", "completed"))
        self.assertTrue(is_valid_stage_status_transition("pending", "in_progress"))
        self.assertTrue(is_valid_stage_status_transition("in_progress", "blocked"))
        self.assertFalse(is_valid_stage_status_transition("pending", "completed"))

    def test_unresolved_conflicts_helper_returns_open_conflicts(self) -> None:
        plan = valid_plan()
        plan["conflicts"].append(
            {
                "conflict_id": "C002",
                "conflict_type": "semantic_preservation_vs_shared_cache",
                "description": "Shared cache may alter indicators.",
                "status": "unresolved",
            }
        )

        items = unresolved_conflicts(plan)

        self.assertEqual([item["conflict_id"] for item in items], ["C002"])

    def test_decision_options_must_remain_concise(self) -> None:
        plan = valid_plan()
        plan["decision_points"].append(
            {
                "decision_id": "D001",
                "question": "Choose a mode.",
                "requires_user_confirmation": True,
                "options": [
                    {"option": "a", "label": "A", "consequence": "Use A."},
                    {"option": "b", "label": "B", "consequence": "Use B."},
                    {"option": "c", "label": "C", "consequence": "Use C."},
                    {"option": "d", "label": "D", "consequence": "Use D."},
                ],
            }
        )

        result = validate_task_plan(plan)

        self.assertFalse(result.ok)
        self.assertIn("decision_points[0].options must contain at most 3 concise options.", result.errors)

    def test_validate_task_plan_file_loads_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "task_plan.json"
            path.write_text(json.dumps(valid_plan()), encoding="utf-8")

            result = validate_task_plan_file(path)

        self.assertTrue(result.ok, result.to_dict())


if __name__ == "__main__":
    unittest.main()
