import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import candidate_commit


def run_git(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


class CandidateCommitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        run_git(self.root, ["init"])
        run_git(self.root, ["config", "user.email", "phoenix@example.test"])
        run_git(self.root, ["config", "user.name", "Phoenix Test"])
        self.write("README.md", "# Phoenix\n")
        self.write("docs/releases/v1.5-draft.md", "# Phoenix v1.5 Candidate Notes\n")
        self.write("docs/verification/v1.5-draft.md", "# Phoenix v1.5 Candidate Verification\n")
        self.write("docs/committee_reviews/v1.5-draft.md", "# Phoenix v1.5 Candidate Committee Review\n")
        run_git(self.root, ["add", "."])
        run_git(self.root, ["commit", "-m", "init"])
        self.root_patch = mock.patch.object(candidate_commit, "ROOT", self.root)
        self.root_patch.start()
        self.verify_patch = mock.patch.object(candidate_commit, "run_local_verification", return_value=[])
        self.verify_patch.start()

    def tearDown(self) -> None:
        self.verify_patch.stop()
        self.root_patch.stop()
        self.temp_dir.cleanup()

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_commit_candidate_stages_release_relevant_files_only(self) -> None:
        self.write("model_committee_gui.py", "print('candidate')\n")
        self.write("committee_config.json", "{}\n")

        result = candidate_commit.commit_candidate("v1.5", verify=True)
        status = run_git(self.root, ["status", "--porcelain=v1", "--untracked-files=all"]).stdout
        committed = run_git(self.root, ["show", "--name-only", "--pretty=", "HEAD"]).stdout.splitlines()

        self.assertEqual(result["status"], "committed")
        self.assertIn("model_committee_gui.py", committed)
        self.assertNotIn("committee_config.json", committed)
        self.assertIn("committee_config.json", status)

    def test_commit_candidate_blocks_when_no_candidate_files_are_dirty(self) -> None:
        result = candidate_commit.commit_candidate("v1.5", verify=False)

        self.assertEqual(result["status"], "blocked")
        self.assertTrue(any("nothing to commit" in item for item in result["blockers"]))

    def test_commit_candidate_blocks_when_draft_missing(self) -> None:
        (self.root / "docs" / "verification" / "v1.5-draft.md").unlink()
        self.write("model_committee_gui.py", "print('candidate')\n")

        result = candidate_commit.commit_candidate("v1.5", verify=False)

        self.assertEqual(result["status"], "blocked")
        self.assertTrue(any("Missing draft" in item for item in result["blockers"]))

    def test_commit_candidate_blocks_when_verification_fails(self) -> None:
        self.verify_patch.stop()
        self.verify_patch = mock.patch.object(
            candidate_commit,
            "run_local_verification",
            return_value=[{"ok": False, "command": ["python", "-m", "unittest"], "stderr": "boom"}],
        )
        self.verify_patch.start()
        self.write("model_committee_gui.py", "print('candidate')\n")

        result = candidate_commit.commit_candidate("v1.5", verify=True)

        self.assertEqual(result["status"], "blocked")
        self.assertIn("Local verification failed.", result["blockers"])


if __name__ == "__main__":
    unittest.main()
