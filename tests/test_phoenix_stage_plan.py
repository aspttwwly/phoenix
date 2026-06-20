import tempfile
import unittest
from pathlib import Path

from phoenix_stage_plan import PhoenixStagePlanStore


class PhoenixStagePlanStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.store = PhoenixStagePlanStore(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_create_and_list_plan(self) -> None:
        plan = self.store.create_plan(
            title="Phoenix v1.0",
            objective="Build autonomous R&D loop.",
            target_version="v1.0",
            stages=[{"id": "slice-one", "title": "Stage plan records"}],
        )

        plans = self.store.list_plans()

        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0]["plan_id"], plan["plan_id"])
        self.assertEqual(plans[0]["active_stage_id"], "slice-one")

    def test_upsert_stage_and_record_progress(self) -> None:
        plan = self.store.create_plan("Phoenix v1.0", "Build autonomous R&D loop.", plan_id="v1.0")
        self.store.upsert_stage(
            plan["plan_id"],
            stage_id="stage-plan-records",
            title="Stage-plan records",
            objective="Persist objectives and blockers.",
            acceptance_criteria=["Progress is written locally."],
            status="in_progress",
        )

        progress = self.store.record_progress(
            plan["plan_id"],
            stage_id="stage-plan-records",
            event_type="autopilot_cycle",
            summary="Verification passed.",
            details={"verification_passed": 2, "verification_total": 2},
            completed_work=["Added schema."],
            artifacts=["docs/verification/v1.0.md"],
        )
        state = self.store.current_state(plan["plan_id"])

        self.assertEqual(progress["event_type"], "autopilot_cycle")
        self.assertEqual(state["progress_count"], 1)
        self.assertFalse(state["open_blockers"])
        self.assertIn("Continue Stage-plan records", state["next_action"])

    def test_blocker_changes_stage_and_plan_state(self) -> None:
        plan = self.store.create_plan(
            "Phoenix v1.0",
            "Build autonomous R&D loop.",
            plan_id="v1.0",
            stages=[{"id": "stage-plan-records", "title": "Stage-plan records"}],
        )

        self.store.record_progress(
            plan["plan_id"],
            stage_id="stage-plan-records",
            event_type="autopilot_cycle",
            summary="DeepSeek gate failed.",
            blockers=["Required DeepSeek gate did not pass."],
        )
        state = self.store.current_state(plan["plan_id"])

        self.assertEqual(state["status"], "blocked")
        self.assertEqual(len(state["open_blockers"]), 1)
        self.assertIn("Required DeepSeek", state["next_action"])

    def test_resolve_blocker(self) -> None:
        plan = self.store.create_plan(
            "Phoenix v1.0",
            "Build autonomous R&D loop.",
            plan_id="v1.0",
            stages=[{"id": "stage-plan-records", "title": "Stage-plan records"}],
        )
        self.store.record_progress(
            plan["plan_id"],
            stage_id="stage-plan-records",
            event_type="autopilot_cycle",
            summary="Verification failed.",
            blockers=["Unit tests failed."],
        )
        blocker = self.store.current_state(plan["plan_id"])["open_blockers"][0]

        resolved = self.store.resolve_blocker(plan["plan_id"], blocker["id"], "Fixed failing test.")
        blockers = self.store.read_records(plan["plan_id"], "blockers")

        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(blockers[0]["resolution"], "Fixed failing test.")


if __name__ == "__main__":
    unittest.main()
