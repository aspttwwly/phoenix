import tempfile
import unittest
from pathlib import Path

from phoenix_research import PhoenixResearchStore


class PhoenixResearchStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.store = PhoenixResearchStore(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_create_and_list_project(self) -> None:
        project = self.store.create_project("GPU Optimization", "How can runtime improve?", tags=["code", "gpu"])
        self.assertTrue(project["project_id"])
        projects = self.store.list_projects()
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["title"], "GPU Optimization")

    def test_hypothesis_evidence_decision_summary(self) -> None:
        project = self.store.create_project("Routing", "Which model should review patches?")
        evidence = self.store.add_evidence(project["project_id"], "DeepSeek caught API key errors.", source_type="report")
        hypothesis = self.store.add_hypothesis(project["project_id"], "Remote reviewer should gate releases.", evidence_ids=[evidence["id"]])
        decision = self.store.add_decision(
            project["project_id"],
            "Require DeepSeek on milestone gates.",
            rationale="The evidence shows local-only checks miss provider failures.",
            evidence_ids=[evidence["id"]],
        )
        summary = self.store.project_summary(project["project_id"])
        self.assertEqual(summary["counts"]["hypotheses"], 1)
        self.assertEqual(summary["counts"]["evidence"], 1)
        self.assertEqual(summary["counts"]["decisions"], 1)
        self.assertEqual(hypothesis["evidence_ids"], [evidence["id"]])
        self.assertEqual(summary["latest_decisions"][0]["id"], decision["id"])

    def test_decision_change_explanation(self) -> None:
        project = self.store.create_project("Context", "How much context is enough?")
        first = self.store.add_decision(project["project_id"], "Use 20k chars.", rationale="Start conservatively.")
        evidence = self.store.add_evidence(project["project_id"], "Large folder reviews need more context.")
        self.store.add_decision(
            project["project_id"],
            "Use 200k chars per file.",
            rationale="New folder review evidence exceeded the old budget.",
            evidence_ids=[evidence["id"]],
            replaces_decision_id=first["id"],
        )
        explanation = self.store.explain_decision_change(project["project_id"])
        self.assertIn("Previous decision: Use 20k chars.", explanation)
        self.assertIn("Current decision: Use 200k chars per file.", explanation)
        self.assertIn(evidence["id"], explanation)

    def test_failure_becomes_eval_case(self) -> None:
        project = self.store.create_project("Vision", "Can image routing work?")
        failure = self.store.add_failure(
            project["project_id"],
            task="Describe the camera image.",
            output="I cannot access the image path.",
            expected="Describe visible objects from actual pixels.",
            reason="The model received a path instead of image data.",
            model="qwen-vl",
        )
        case = self.store.add_eval_case_from_failure(project["project_id"], failure["id"])
        cases = self.store.read_records(project["project_id"], "eval_cases")
        self.assertEqual(len(cases), 1)
        self.assertEqual(case["source_failure_id"], failure["id"])
        self.assertIn("camera image", case["input"])


if __name__ == "__main__":
    unittest.main()
