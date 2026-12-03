"""A unified pilot entry must be read-only, explicit and safe to reuse."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import launch_phoenix as launcher


class PilotLauncherTests(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parents[1] / ".model_committee_backups/overnight_20261027/launcher_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pilot = self.root / ".model_committee_backups/p5_preview"
        database = self.pilot / "collaboration_data/phoenix.sqlite3"
        database.parent.mkdir(parents=True)
        database.write_bytes(b"launcher must not open or modify this database")
        self.receipt = self.pilot / "seed-receipt.json"
        self.saved = {"schema": "phoenix_p5_preparation_seed_receipt_v1", "adapter_id": "research_integrity_pilot_v1",
                      "project_id": "prj_" + "a" * 32, "task_id": "task_" + "b" * 32,
                      "deeplink": "https://untrusted.invalid/never-open"}
        self.receipt.write_text(json.dumps(self.saved), encoding="utf-8")

    def test_pilot_targets_the_registered_task_and_reuses_existing_isolated_identity(self):
        target = launcher.launch_target(self.root, pilot=True)
        previous_entry = launcher.launch_target(self.root, data_root=self.pilot, port=8782)
        self.assertEqual(target.identity, previous_entry.identity)
        self.assertEqual(target.port, 8782)
        self.assertEqual(target.data_root, self.pilot)
        self.assertIn(self.saved["task_id"], target.url)
        self.assertTrue(target.url.startswith("http://127.0.0.1:8782/tasks?"))
        self.assertNotIn("untrusted", target.url)
        self.assertEqual(launcher.launch_target(self.root).url, "http://127.0.0.1:8000/tasks")

    def test_check_does_not_create_a_store_start_a_process_or_change_records(self):
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with (
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=False),
            patch.object(launcher, "configure_app", side_effect=AssertionError("no store")),
            patch.object(launcher.subprocess, "run", side_effect=AssertionError("no process")),
            patch.object(launcher.webbrowser, "open", side_effect=AssertionError("no browser")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main(["--pilot", "--check"], project_root=self.root), 0)
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_invalid_receipt_is_rejected_without_falling_back_or_seeding(self):
        for field, value in (("schema", "foreign"), ("adapter_id", "arbitrary_project"), ("task_id", "../start?command=run")):
            with self.subTest(field=field):
                self.receipt.write_text(json.dumps({**self.saved, field: value}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "missing or invalid"):
                    launcher.launch_target(self.root, pilot=True)
        self.assertFalse((self.root / "collaboration_data").exists())

    def test_conflicting_modes_are_rejected_and_no_workers_remains_effective(self):
        for options in ({"pilot": True, "demo": True}, {"pilot": True, "data_root": self.pilot}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                launcher.launch_target(self.root, **options)
        target = launcher.launch_target(self.root, pilot=True, no_workers=True, port=8798)
        self.assertFalse(target.workers_enabled)
        self.assertEqual(target.port, 8798)
