"""Tests for phoenix_report_index module."""

from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from phoenix_report_index import (
    ReportIndexEntry,
    build_report_index,
    latest_report_from_index,
    report_candidates_from_index,
    search_reports,
)


def _make_run(run_dir: Path, run_id: str, **kwargs: object) -> None:
    """Create a minimal committee.json in run_dir."""
    payload = {
        "run_id": run_id,
        "mode": kwargs.get("mode", "review"),
        "task": kwargs.get("task", "test task"),
        "dry_run": kwargs.get("dry_run", False),
        "elapsed_seconds": kwargs.get("elapsed_seconds", 10.0),
        "models": kwargs.get("models", ["model_a"]),
        "results": kwargs.get(
            "results",
            [
                {"alias": "model_a", "ok": True, "total_tokens": 100, "elapsed_seconds": 5.0},
            ],
        ),
        "cost_summary": kwargs.get("cost_summary", {"total_cost_usd": 0.001}),
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "committee.json").write_text(json.dumps(payload), encoding="utf-8")
    (run_dir / "report.md").write_text(f"# Report: {run_id}", encoding="utf-8")


class BuildReportIndexTests(unittest.TestCase):
    def test_empty_directory(self):
        with TemporaryDirectory() as tmp:
            index = build_report_index(Path(tmp))
            self.assertEqual(index, [])

    def test_nonexistent_directory(self):
        index = build_report_index(Path("/nonexistent/path/that/does/not/exist"))
        self.assertEqual(index, [])

    def test_single_run(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "20260621_130509", "20260621_130509", task="Review code")
            index = build_report_index(runs)
            self.assertEqual(len(index), 1)
            self.assertEqual(index[0].run_id, "20260621_130509")
            self.assertEqual(index[0].task, "Review code")
            self.assertEqual(index[0].mode, "review")
            self.assertEqual(index[0].success_count, 1)
            self.assertEqual(index[0].failure_count, 0)
            self.assertIsNotNone(index[0].report_path)
            self.assertIsNotNone(index[0].timestamp)

    def test_multiple_runs_sorted_by_time(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "20260621_100000", "20260621_100000", task="First")
            _make_run(runs / "20260621_150000", "20260621_150000", task="Second")
            _make_run(runs / "20260621_120000", "20260621_120000", task="Middle")
            index = build_report_index(runs)
            self.assertEqual(len(index), 3)
            # Newest first
            self.assertEqual(index[0].task, "Second")
            self.assertEqual(index[1].task, "Middle")
            self.assertEqual(index[2].task, "First")

    def test_run_with_failures(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(
                runs / "20260621_130509",
                "20260621_130509",
                results=[
                    {"alias": "a", "ok": True, "total_tokens": 100},
                    {"alias": "b", "ok": False, "total_tokens": 0},
                    {"alias": "c", "ok": True, "total_tokens": 200},
                ],
            )
            index = build_report_index(runs)
            self.assertEqual(index[0].success_count, 2)
            self.assertEqual(index[0].failure_count, 1)
            self.assertEqual(index[0].total_tokens, 300)

    def test_cost_aggregation(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(
                runs / "20260621_130509",
                "20260621_130509",
                cost_summary={"total_cost_usd": 0.005},
            )
            index = build_report_index(runs)
            self.assertAlmostEqual(index[0].total_cost_usd, 0.005)

    def test_skips_directories_without_committee_json(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            (runs / "empty_run").mkdir(parents=True)
            index = build_report_index(runs)
            self.assertEqual(len(index), 0)

    def test_entry_to_dict(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "20260621_130509", "20260621_130509")
            index = build_report_index(runs)
            d = index[0].to_dict()
            self.assertEqual(d["run_id"], "20260621_130509")
            self.assertIn("timestamp", d)
            self.assertIsInstance(d["models"], list)


class SearchReportsTests(unittest.TestCase):
    def _make_index(self, tmp: str) -> list[ReportIndexEntry]:
        runs = Path(tmp) / "runs"
        _make_run(runs / "20260621_100000", "20260621_100000", mode="review", task="Review auth module")
        _make_run(runs / "20260621_110000", "20260621_110000", mode="debug", task="Debug memory leak")
        _make_run(runs / "20260621_120000", "20260621_120000", mode="plan", task="Plan refactor")
        _make_run(
            runs / "20260621_130000",
            "20260621_130000",
            mode="review",
            task="Review auth again",
            dry_run=True,
        )
        return build_report_index(runs)

    def test_no_filter_returns_all(self):
        with TemporaryDirectory() as tmp:
            index = self._make_index(tmp)
            results = search_reports(index)
            self.assertEqual(len(results), 4)

    def test_query_filter(self):
        with TemporaryDirectory() as tmp:
            index = self._make_index(tmp)
            results = search_reports(index, query="auth")
            self.assertEqual(len(results), 2)

    def test_mode_filter(self):
        with TemporaryDirectory() as tmp:
            index = self._make_index(tmp)
            results = search_reports(index, mode="debug")
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].mode, "debug")

    def test_date_range_filter(self):
        with TemporaryDirectory() as tmp:
            index = self._make_index(tmp)
            dt_from = datetime(2026, 6, 21, 10, 30, 0)
            dt_to = datetime(2026, 6, 21, 12, 30, 0)
            results = search_reports(index, date_from=dt_from, date_to=dt_to)
            self.assertEqual(len(results), 2)  # 11:00 and 12:00

    def test_dry_run_filter(self):
        with TemporaryDirectory() as tmp:
            index = self._make_index(tmp)
            results = search_reports(index, dry_run=True)
            self.assertEqual(len(results), 1)

    def test_combined_filters(self):
        with TemporaryDirectory() as tmp:
            index = self._make_index(tmp)
            results = search_reports(index, query="auth", mode="review", dry_run=False)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].task, "Review auth module")


class IndexHelperTests(unittest.TestCase):
    def test_report_candidates(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "20260621_100000", "20260621_100000")
            _make_run(runs / "20260621_110000", "20260621_110000")
            index = build_report_index(runs)
            candidates = report_candidates_from_index(index)
            self.assertEqual(len(candidates), 2)

    def test_latest_report(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "20260621_100000", "20260621_100000")
            _make_run(runs / "20260621_150000", "20260621_150000")
            index = build_report_index(runs)
            latest = latest_report_from_index(index)
            self.assertIsNotNone(latest)
            self.assertIn("20260621_150000", str(latest))

    def test_empty_index_returns_none(self):
        latest = latest_report_from_index([])
        self.assertIsNone(latest)


if __name__ == "__main__":
    unittest.main()
