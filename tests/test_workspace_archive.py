import json
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.maintenance import archive_workspace as archive_tool


class WorkspaceArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.archive = self.root / ".model_committee_backups" / "cleanup_fixture"
        self.archive.mkdir(parents=True)
        (self.archive / "before").mkdir()
        self.plan = self.archive / "plan.json"
        (self.root / "example" / "empty").mkdir(parents=True)
        (self.root / "example" / "historical.xlsx").write_bytes(b"opaque original workbook fixture\x00\x01")
        (self.root / "example" / "note.md").write_text("Original notes", encoding="utf-8")
        self.set_plan(["example"])

    def set_plan(self, candidates):
        self.plan.write_text(
            json.dumps(
                {
                    "schema": archive_tool.SCHEMA,
                    "root": str(self.root),
                    "archive": str(self.archive),
                    "candidates": candidates,
                }
            ),
            encoding="utf-8",
        )

    def run_tool(self, action):
        return archive_tool.run(action, self.root, self.plan, self.archive)

    def test_pack_and_fresh_verify_keep_every_source_and_round_trip_all_members(self):
        original = (self.root / "example/historical.xlsx").read_bytes()
        packed = self.run_tool("pack")
        self.assertFalse(packed["source_deleted_or_moved"])
        self.assertEqual((self.root / "example/historical.xlsx").read_bytes(), original)
        receipt = json.loads((self.archive / archive_tool.RECEIPT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(receipt["file_count"], 2)
        self.assertTrue(receipt["zip_members_verified"])
        self.assertTrue(receipt["fresh_source_tree_verified"])
        with zipfile.ZipFile(self.archive / archive_tool.ZIP_NAME) as zipped:
            self.assertEqual(
                set(zipped.namelist()), {"example/", "example/empty/", "example/historical.xlsx", "example/note.md"}
            )
            self.assertEqual(zipped.read("example/historical.xlsx"), original)
            self.assertEqual(zipped.getinfo("example/historical.xlsx").compress_type, zipfile.ZIP_DEFLATED)
        verified = self.run_tool("verify")
        self.assertEqual(packed["receipt_identity"], verified["receipt_identity"])
        self.assertTrue((self.archive / "before").is_dir())

    def test_known_modified_file_does_not_overwrite_inventory_or_create_zip(self):
        self.run_tool("plan")
        saved = (self.archive / archive_tool.INVENTORY_NAME).read_bytes()
        (self.root / "example/note.md").write_text("Changed source", encoding="utf-8")
        with self.assertRaises(archive_tool.ArchiveError):
            self.run_tool("pack")
        self.assertEqual((self.archive / archive_tool.INVENTORY_NAME).read_bytes(), saved)
        self.assertFalse((self.archive / archive_tool.ZIP_NAME).exists())
        self.assertFalse((self.archive / archive_tool.RECEIPT_NAME).exists())

    def test_new_file_after_zip_verification_refuses_removal_receipt(self):
        original_verify = archive_tool.verify_zip

        def verify_then_add(*arguments):
            result = original_verify(*arguments)
            (self.root / "example/arrived-later.txt").write_text("A concurrent writer", encoding="utf-8")
            return result

        with (
            patch.object(archive_tool, "verify_zip", side_effect=verify_then_add),
            self.assertRaises(archive_tool.ArchiveError),
        ):
            self.run_tool("pack")
        self.assertTrue((self.root / "example/arrived-later.txt").is_file())
        self.assertFalse((self.archive / archive_tool.RECEIPT_NAME).exists())

    def test_corrupted_or_duplicate_zip_members_fail_fresh_verify(self):
        self.run_tool("pack")
        receipt = (self.archive / archive_tool.RECEIPT_NAME).read_bytes()
        with zipfile.ZipFile(self.archive / archive_tool.ZIP_NAME, "a") as packed:
            packed.writestr("unexpected-file", b"not in the explicit source plan")
        with self.assertRaises(archive_tool.ArchiveError):
            self.run_tool("verify")
        self.assertEqual((self.archive / archive_tool.RECEIPT_NAME).read_bytes(), receipt)
        self.assertTrue((self.root / "example/historical.xlsx").is_file())

    def test_pack_never_overwrites_an_existing_zip(self):
        self.run_tool("pack")
        original = (self.archive / archive_tool.ZIP_NAME).read_bytes()
        with self.assertRaises(archive_tool.ArchiveError):
            self.run_tool("pack")
        self.assertEqual((self.archive / archive_tool.ZIP_NAME).read_bytes(), original)

    def test_rejects_runtime_git_source_tree_and_archive_ancestor_candidates(self):
        names = [
            ".git",
            "collaboration",
            "collaboration_data",
            ".model_committee_backups/p1_preview",
            ".model_committee_backups/p2_preview",
            ".model_committee_backups/p3_preview",
            ".model_committee_backups",
            ".model_committee_backups/cleanup_fixture",
        ]
        for name in names:
            path = self.root / name
            path.mkdir(parents=True, exist_ok=True)
            self.set_plan([name])
            with self.subTest(name=name), self.assertRaises(archive_tool.ArchiveError):
                self.run_tool("plan")

    def test_current_source_cache_exception_does_not_allow_runtime_cache(self):
        path = self.root / "collaboration/__pycache__"
        path.mkdir(parents=True)
        (path / "module.pyc").write_bytes(b"cache")
        self.set_plan(["collaboration/__pycache__"])
        result = self.run_tool("plan")
        self.assertEqual(result["file_count"], 1)
        other = self.root / "collaboration_data/__pycache__"
        other.mkdir(parents=True)
        self.set_plan(["collaboration_data/__pycache__"])
        with self.assertRaises(archive_tool.ArchiveError):
            self.run_tool("plan")

    def test_current_reports_and_latest_export_are_protected(self):
        reports = self.root / "docs/verification"
        final = reports / "P3_20261027/export-final"
        final.mkdir(parents=True)
        (reports / "P3_20261027.md").write_text("Current verified report", encoding="utf-8")
        (final / "summary.json").write_text("{}", encoding="utf-8")
        (final.parent / "latest-export.json").write_text(
            json.dumps({"summary": "docs/verification/P3_20261027/export-final/summary.json"}), encoding="utf-8"
        )
        for name in [
            "docs/verification/P3_20261027.md",
            "docs/verification/P3_20261027/export-final",
            "docs/verification",
        ]:
            self.set_plan([name])
            with self.subTest(name=name), self.assertRaises(archive_tool.ArchiveError):
                self.run_tool("plan")

    def test_rejects_traversal_drives_ads_and_overlapping_candidates(self):
        for candidates in [
            ["../outside"],
            ["C:\\outside"],
            ["example/note.md:stream"],
            ["example", "example/note.md"],
            ["example", "EXAMPLE"],
        ]:
            self.set_plan(candidates)
            with self.subTest(candidates=candidates), self.assertRaises((archive_tool.ArchiveError, OSError)):
                self.run_tool("plan")

    def test_nested_git_and_reparse_attributes_are_rejected_before_receipt(self):
        (self.root / "example/.git").mkdir()
        with self.assertRaises(archive_tool.ArchiveError):
            self.run_tool("plan")
        self.assertTrue(archive_tool.is_reparse(SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)))
        self.assertFalse((self.archive / archive_tool.RECEIPT_NAME).exists())

    def test_source_symlink_cannot_escape_root(self):
        link = self.root / "example/redirect"
        target = self.root / "outside-source.txt"
        target.write_text("must not be packed", encoding="utf-8")
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("This Windows account cannot create symlinks.")
        with self.assertRaises(archive_tool.ArchiveError):
            self.run_tool("plan")
        self.assertFalse((self.archive / archive_tool.RECEIPT_NAME).exists())


if __name__ == "__main__":
    unittest.main()
