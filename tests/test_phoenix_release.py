import subprocess
import tempfile
import unittest
from pathlib import Path

from phoenix_release import PhoenixReleasePreflight, format_release_preflight


def run_git(root: Path, args: list[str]) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


class PhoenixReleasePreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        run_git(self.root, ["init"])
        run_git(self.root, ["config", "user.email", "phoenix@example.test"])
        run_git(self.root, ["config", "user.name", "Phoenix Test"])
        self.write("README.md", "# Phoenix\n")
        self.write("docs/releases/v1.4-draft.md", "# Phoenix v1.4 Candidate Notes\n")
        self.write("docs/verification/v1.4-draft.md", "# Phoenix v1.4 Candidate Verification\n")
        self.write("docs/committee_reviews/v1.4-draft.md", "# Phoenix v1.4 Candidate Committee Review\n")
        run_git(self.root, ["add", "."])
        run_git(self.root, ["commit", "-m", "init"])

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_ready_when_drafts_exist_and_no_relevant_dirty_paths(self) -> None:
        result = PhoenixReleasePreflight(self.root).evaluate("v1.4")

        self.assertTrue(result["ok"])
        self.assertFalse(result["blockers"])
        self.assertIn("Run release gate", result["next_action"])

    def test_local_config_dirty_path_is_warning_not_blocker(self) -> None:
        self.write("committee_config.json", "{}\n")

        result = PhoenixReleasePreflight(self.root).evaluate("v1.4")

        self.assertTrue(result["ok"])
        self.assertIn("committee_config.json", result["dirty"]["local_only"])
        self.assertTrue(result["warnings"])

    def test_release_relevant_dirty_path_blocks_gate(self) -> None:
        self.write("model_committee_gui.py", "print('dirty')\n")

        result = PhoenixReleasePreflight(self.root).evaluate("v1.4")

        self.assertFalse(result["ok"])
        self.assertIn("model_committee_gui.py", result["dirty"]["release_relevant"])
        self.assertTrue(any("uncommitted" in item for item in result["blockers"]))

    def test_missing_draft_blocks_gate(self) -> None:
        (self.root / "docs" / "verification" / "v1.4-draft.md").unlink()
        run_git(self.root, ["add", "-A"])
        run_git(self.root, ["commit", "-m", "remove draft"])

        result = PhoenixReleasePreflight(self.root).evaluate("v1.4")

        self.assertFalse(result["ok"])
        self.assertTrue(any("Missing draft" in item for item in result["blockers"]))

    def test_existing_tag_blocks_gate_and_reports_head_match(self) -> None:
        run_git(self.root, ["tag", "-a", "v1.4", "-m", "release"])

        result = PhoenixReleasePreflight(self.root).evaluate("v1.4")

        self.assertFalse(result["ok"])
        self.assertTrue(result["tag_exists"])
        self.assertTrue(result["tag_points_at_head"])
        self.assertTrue(any("tag already exists" in item for item in result["blockers"]))

    def test_format_release_preflight_is_reader_friendly(self) -> None:
        result = PhoenixReleasePreflight(self.root).evaluate("v1.4")
        text = format_release_preflight(result)

        self.assertIn("Phoenix Release Preflight", text)
        self.assertIn("Status: READY", text)
        self.assertIn("docs/releases/v1.4-draft.md", text)


if __name__ == "__main__":
    unittest.main()
