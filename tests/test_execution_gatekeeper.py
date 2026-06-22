import subprocess
import tempfile
import unittest
from pathlib import Path

from execution_gatekeeper import run_execution_gate


def init_repo(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
    (root / "src").mkdir()
    (root / "src" / "target.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/target.py"], cwd=root, check=True, capture_output=True, text=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-m",
            "initial",
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def ready_plan(root: Path):
    return {
        "schema_version": "0.1",
        "task_id": "TASK-20260622-000002",
        "task_title": "Gatekeeper test",
        "task_type": "system_workflow_refactor",
        "created_at": "2026-06-22T00:00:02",
        "created_by": "multi_model_committee",
        "status": "ready_for_execution",
        "background": {
            "user_goal": "Automate task execution safely.",
            "current_problem": "Patch can start before conflicts are resolved.",
            "design_principle": "Gate patch entry with task_plan.json.",
        },
        "source_assets": {
            "project_root": str(root),
            "target_files": ["src/target.py"],
            "reference_logs": [],
            "baseline_commit": None,
            "notes": "Temporary repository.",
        },
        "recognized_baseline": {
            "what_user_accepts": ["Current tests use git fixtures."],
            "what_user_wants_to_improve": ["Block unsafe patch entry."],
        },
        "semantic_invariants": [
            {
                "name": "unresolved_conflicts_block_patch",
                "description": "Conflicts must block execution.",
                "validation": "Gatekeeper returns blocked.",
            }
        ],
        "allowed_changes": ["Add gatekeeper."],
        "forbidden_changes": ["Patch unresolved conflicts."],
        "conflicts": [
            {
                "conflict_id": "C001",
                "conflict_type": "handoff_ambiguity",
                "description": "Resolved by task plan.",
                "status": "resolved_by_design",
            }
        ],
        "decision_points": [],
        "workflow": [
            {
                "stage_id": "S2",
                "stage_name": "Implement Gatekeeper",
                "owner_role": "engineer",
                "status": "pending",
                "objective": "Block unsafe patch execution.",
                "inputs": ["task_plan.json"],
                "outputs": ["execution_gatekeeper.py"],
                "acceptance_criteria": ["Unsafe patch entry is blocked."],
                "blocked_reason": None,
                "evidence": [],
            }
        ],
        "validation_plan": {
            "required": True,
            "validation_type": "unit_tests",
            "commands": ["python -m unittest tests.test_execution_gatekeeper"],
            "success_criteria": ["All tests pass."],
        },
        "handoff_protocol": {
            "single_source_of_truth": "task_plan.json",
            "rules": ["Each role reads the same task plan."],
        },
        "execution_log": [],
        "final_review": {
            "required": True,
            "review_questions": ["Did gatekeeper block unsafe execution?"],
            "status": "pending",
        },
    }


class ExecutionGatekeeperTests(unittest.TestCase):
    def test_ready_plan_with_clean_tracked_repo_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            init_repo(root)

            result = run_execution_gate(ready_plan(root), stage_id="S2")

        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(result.status, "ready")

    def test_unresolved_conflict_blocks_and_creates_short_decision_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            init_repo(root)
            plan = ready_plan(root)
            plan["conflicts"][0] = {
                "conflict_id": "C002",
                "conflict_type": "semantic_preservation_vs_shared_cache",
                "description": "Shared indicator cache may change strategy semantics.",
                "status": "requires_user_decision",
                "decision_options": [
                    {
                        "option": "strict_semantic_preservation",
                        "label": "保持原口径",
                        "consequence": "Do not reuse one full-window bank across different Lx windows.",
                        "recommended": True,
                    },
                    {
                        "option": "accept_new_shared_history_semantics",
                        "label": "接受新口径",
                        "consequence": "Treat shared-history bank as a new strategy version.",
                    },
                ],
            }

            result = run_execution_gate(plan, stage_id="S2")

        self.assertFalse(result.ok)
        self.assertTrue(any("Unresolved conflicts" in item for item in result.blockers))
        prompt = result.decision_prompts[0].to_dict()
        self.assertEqual(prompt["prompt_id"], "conflict:C002")
        self.assertEqual([item["label"] for item in prompt["options"]], ["保持原口径", "接受新口径"])
        self.assertIn("details", prompt)

    def test_required_user_decision_point_creates_click_options(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            init_repo(root)
            plan = ready_plan(root)
            plan["decision_points"].append(
                {
                    "decision_id": "D001",
                    "question": "是否允许执行阶段扩展范围？",
                    "default_answer": "no",
                    "requires_user_confirmation": True,
                    "consequence": "Execution stays within the current stage unless confirmed.",
                }
            )

            result = run_execution_gate(plan, stage_id="S2")

        self.assertFalse(result.ok)
        self.assertIn("User decision required before execution: D001", result.blockers)
        prompt = result.decision_prompts[0].to_dict()
        self.assertEqual(prompt["prompt_id"], "decision:D001")
        self.assertEqual([item["label"] for item in prompt["options"]], ["不允许", "允许"])

    def test_dirty_repo_blocks_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            init_repo(root)
            (root / "src" / "target.py").write_text("VALUE = 2\n", encoding="utf-8")

            result = run_execution_gate(ready_plan(root), stage_id="S2")

        self.assertFalse(result.ok)
        self.assertIn("Git work tree is not clean.", result.blockers)

    def test_untracked_target_file_blocks_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            init_repo(root)
            plan = ready_plan(root)
            plan["source_assets"]["target_files"] = ["src/not_tracked.py"]

            result = run_execution_gate(plan, stage_id="S2", require_clean_repo=False)

        self.assertFalse(result.ok)
        self.assertIn("Target file is not tracked by git: src/not_tracked.py", result.blockers)

    def test_required_provider_health_blocks_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            init_repo(root)

            result = run_execution_gate(
                ready_plan(root),
                stage_id="S2",
                provider_health={"deepseek_main": {"ok": False, "required": True}},
            )

        self.assertFalse(result.ok)
        self.assertIn("Required provider is unavailable: deepseek_main", result.blockers)


if __name__ == "__main__":
    unittest.main()
