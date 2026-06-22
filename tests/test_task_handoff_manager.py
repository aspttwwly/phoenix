import json
import tempfile
import unittest
from pathlib import Path

from task_handoff_manager import (
    claim_stage,
    claim_stage_file,
    record_stage_result,
    record_stage_result_file,
)
from tests.test_execution_gatekeeper import ready_plan


class TaskHandoffManagerTests(unittest.TestCase):
    def test_owner_role_can_claim_pending_stage(self) -> None:
        plan = ready_plan(Path("D:/repo"))

        result = claim_stage(plan, stage_id="S2", role="engineer", model_alias="code_model")

        self.assertTrue(result.ok, result.to_dict())
        stage = result.task_plan["workflow"][0]
        self.assertEqual(stage["status"], "in_progress")
        self.assertEqual(len(stage["evidence"]), 1)
        self.assertEqual(stage["evidence"][0]["action"], "claim_stage")
        self.assertEqual(result.task_plan["execution_log"][0]["model_alias"], "code_model")
        self.assertEqual(plan["workflow"][0]["evidence"], [])

    def test_wrong_role_cannot_claim_stage(self) -> None:
        plan = ready_plan(Path("D:/repo"))

        result = claim_stage(plan, stage_id="S2", role="planner")

        self.assertFalse(result.ok)
        self.assertIn("owner_role is 'engineer'", result.message)
        self.assertEqual(plan["workflow"][0]["status"], "pending")

    def test_record_result_appends_evidence_without_overwriting_history(self) -> None:
        plan = ready_plan(Path("D:/repo"))
        claimed = claim_stage(plan, stage_id="S2", role="engineer", model_alias="code_model")

        completed = record_stage_result(
            claimed.task_plan,
            stage_id="S2",
            role="engineer",
            model_alias="code_model",
            action="implemented gatekeeper",
            result="completed",
            files_changed=["execution_gatekeeper.py"],
            artifacts=["tests/test_execution_gatekeeper.py"],
            notes="Gatekeeper blocks unresolved conflicts.",
        )

        self.assertTrue(completed.ok, completed.to_dict())
        stage = completed.task_plan["workflow"][0]
        self.assertEqual(stage["status"], "completed")
        self.assertEqual(len(stage["evidence"]), 2)
        self.assertEqual(stage["evidence"][0]["action"], "claim_stage")
        self.assertEqual(stage["evidence"][1]["action"], "implemented gatekeeper")
        self.assertEqual(stage["evidence"][1]["files_changed"], ["execution_gatekeeper.py"])
        self.assertEqual(len(completed.task_plan["execution_log"]), 2)

    def test_invalid_status_transition_is_blocked(self) -> None:
        plan = ready_plan(Path("D:/repo"))

        result = record_stage_result(
            plan,
            stage_id="S2",
            role="engineer",
            action="complete without claim",
            result="completed",
        )

        self.assertFalse(result.ok)
        self.assertIn("cannot move from 'pending' to 'completed'", result.message)

    def test_blocked_stage_requires_reason(self) -> None:
        plan = ready_plan(Path("D:/repo"))
        claimed = claim_stage(plan, stage_id="S2", role="engineer")

        result = record_stage_result(
            claimed.task_plan,
            stage_id="S2",
            role="engineer",
            action="block stage",
            result="blocked",
        )

        self.assertFalse(result.ok)
        self.assertIn("blocked_reason or notes is required", result.message)

    def test_blocked_stage_records_reason(self) -> None:
        plan = ready_plan(Path("D:/repo"))
        claimed = claim_stage(plan, stage_id="S2", role="engineer")

        result = record_stage_result(
            claimed.task_plan,
            stage_id="S2",
            role="engineer",
            action="block stage",
            result="blocked",
            blocked_reason="Provider unavailable.",
        )

        self.assertTrue(result.ok, result.to_dict())
        stage = result.task_plan["workflow"][0]
        self.assertEqual(stage["status"], "blocked")
        self.assertEqual(stage["blocked_reason"], "Provider unavailable.")
        self.assertEqual(stage["evidence"][-1]["result"], "blocked")

    def test_file_helpers_write_updated_plan(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "task_plan.json"
            path.write_text(json.dumps(ready_plan(Path("D:/repo"))), encoding="utf-8")

            claim = claim_stage_file(path, stage_id="S2", role="engineer", write=True)
            result = record_stage_result_file(
                path,
                stage_id="S2",
                role="engineer",
                action="finish",
                result="completed",
                write=True,
            )
            written = json.loads(path.read_text(encoding="utf-8"))

        self.assertTrue(claim.ok, claim.to_dict())
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(written["workflow"][0]["status"], "completed")
        self.assertEqual(len(written["workflow"][0]["evidence"]), 2)


if __name__ == "__main__":
    unittest.main()

