"""Tests for phoenix_metrics module."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from phoenix_metrics import (
    aggregate_mode_metrics,
    aggregate_model_metrics,
    aggregate_run_metrics,
    dashboard_summary,
)


def _make_run(run_dir: Path, **kwargs: object) -> None:
    """Create a minimal committee.json in run_dir."""
    payload = {
        "run_id": kwargs.get("run_id", "test_run"),
        "mode": kwargs.get("mode", "review"),
        "task": "test task",
        "dry_run": kwargs.get("dry_run", False),
        "elapsed_seconds": kwargs.get("elapsed_seconds", 10.0),
        "models": kwargs.get("models", ["model_a"]),
        "results": kwargs.get(
            "results",
            [
                {
                    "alias": "model_a",
                    "model": "qwen3:8b",
                    "provider": "ollama",
                    "ok": True,
                    "total_tokens": 100,
                    "elapsed_seconds": 5.0,
                    "cost_usd": 0.0,
                }
            ],
        ),
        "cost_summary": kwargs.get("cost_summary", {"total_cost_usd": kwargs.get("cost", 0.0)}),
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "committee.json").write_text(json.dumps(payload), encoding="utf-8")


class AggregateRunMetricsTests(unittest.TestCase):
    def test_empty_directory(self):
        with TemporaryDirectory() as tmp:
            metrics = aggregate_run_metrics(Path(tmp))
            self.assertEqual(metrics.total_runs, 0)
            self.assertEqual(metrics.total_tokens, 0)
            self.assertEqual(metrics.total_cost_usd, 0.0)

    def test_nonexistent_directory(self):
        metrics = aggregate_run_metrics(Path("/nonexistent/path"))
        self.assertEqual(metrics.total_runs, 0)

    def test_single_successful_run(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(
                runs / "run1",
                elapsed_seconds=15.0,
                results=[
                    {
                        "alias": "a",
                        "model": "m",
                        "provider": "p",
                        "ok": True,
                        "total_tokens": 500,
                        "elapsed_seconds": 5.0,
                        "cost_usd": 0.001,
                    }
                ],
                cost=0.001,
            )
            metrics = aggregate_run_metrics(runs)
            self.assertEqual(metrics.total_runs, 1)
            self.assertEqual(metrics.successful_runs, 1)
            self.assertEqual(metrics.failed_runs, 0)
            self.assertAlmostEqual(metrics.success_rate, 1.0)
            self.assertAlmostEqual(metrics.avg_elapsed_seconds, 15.0)
            self.assertEqual(metrics.total_tokens, 500)

    def test_mixed_success_and_failure(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "run1", results=[{"alias": "a", "ok": True, "total_tokens": 100}])
            _make_run(runs / "run2", results=[{"alias": "a", "ok": False, "total_tokens": 0}])
            metrics = aggregate_run_metrics(runs)
            self.assertEqual(metrics.total_runs, 2)
            self.assertEqual(metrics.successful_runs, 1)
            self.assertEqual(metrics.failed_runs, 1)
            self.assertAlmostEqual(metrics.success_rate, 0.5)

    def test_dry_run_counting(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "run1", dry_run=True)
            _make_run(runs / "run2", dry_run=False)
            _make_run(runs / "run3", dry_run=True)
            metrics = aggregate_run_metrics(runs)
            self.assertEqual(metrics.dry_run_count, 2)

    def test_cost_aggregation(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "run1", cost=0.01)
            _make_run(runs / "run2", cost=0.02)
            metrics = aggregate_run_metrics(runs)
            self.assertAlmostEqual(metrics.total_cost_usd, 0.03, places=5)
            self.assertAlmostEqual(metrics.avg_cost_per_run, 0.015, places=5)

    def test_to_dict(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "run1")
            metrics = aggregate_run_metrics(runs)
            d = metrics.to_dict()
            self.assertIn("total_runs", d)
            self.assertIn("success_rate", d)
            self.assertIsInstance(d["success_rate"], float)


class AggregateModelMetricsTests(unittest.TestCase):
    def test_single_model(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(
                runs / "run1",
                results=[
                    {
                        "alias": "qwen",
                        "model": "qwen3:8b",
                        "provider": "ollama",
                        "ok": True,
                        "total_tokens": 500,
                        "elapsed_seconds": 3.0,
                        "cost_usd": 0.0,
                    },
                    {
                        "alias": "qwen",
                        "model": "qwen3:8b",
                        "provider": "ollama",
                        "ok": True,
                        "total_tokens": 300,
                        "elapsed_seconds": 2.0,
                        "cost_usd": 0.0,
                    },
                ],
            )
            metrics = aggregate_model_metrics(runs)
            self.assertEqual(len(metrics), 1)
            self.assertEqual(metrics[0].alias, "qwen")
            self.assertEqual(metrics[0].call_count, 2)
            self.assertEqual(metrics[0].total_tokens, 800)
            self.assertAlmostEqual(metrics[0].avg_elapsed_seconds, 2.5)

    def test_multiple_models(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(
                runs / "run1",
                results=[
                    {
                        "alias": "qwen",
                        "model": "qwen3:8b",
                        "provider": "ollama",
                        "ok": True,
                        "total_tokens": 500,
                        "elapsed_seconds": 3.0,
                        "cost_usd": 0.0,
                    },
                    {
                        "alias": "deepseek",
                        "model": "deepseek-v3",
                        "provider": "deepseek",
                        "ok": False,
                        "total_tokens": 200,
                        "elapsed_seconds": 10.0,
                        "cost_usd": 0.001,
                    },
                ],
            )
            metrics = aggregate_model_metrics(runs)
            self.assertEqual(len(metrics), 2)
            by_alias = {m.alias: m for m in metrics}
            self.assertEqual(by_alias["qwen"].success_rate, 1.0)
            self.assertEqual(by_alias["deepseek"].success_rate, 0.0)

    def test_to_dict(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "run1")
            metrics = aggregate_model_metrics(runs)
            d = metrics[0].to_dict()
            self.assertIn("alias", d)
            self.assertIn("call_count", d)


class AggregateModeMetricsTests(unittest.TestCase):
    def test_mode_breakdown(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "run1", mode="review", elapsed_seconds=10.0)
            _make_run(runs / "run2", mode="review", elapsed_seconds=20.0)
            _make_run(runs / "run3", mode="debug", elapsed_seconds=30.0)
            metrics = aggregate_mode_metrics(runs)
            self.assertEqual(len(metrics), 2)
            by_mode = {m.mode: m for m in metrics}
            self.assertEqual(by_mode["review"].run_count, 2)
            self.assertAlmostEqual(by_mode["review"].avg_elapsed_seconds, 15.0)
            self.assertEqual(by_mode["debug"].run_count, 1)


class DashboardSummaryTests(unittest.TestCase):
    def test_complete_summary(self):
        with TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            _make_run(runs / "run1", mode="review")
            _make_run(runs / "run2", mode="debug")
            summary = dashboard_summary(runs)
            self.assertIn("runs", summary)
            self.assertIn("models", summary)
            self.assertIn("modes", summary)
            self.assertEqual(summary["runs"]["total_runs"], 2)
            self.assertIsInstance(summary["models"], list)
            self.assertIsInstance(summary["modes"], list)

    def test_empty_summary(self):
        with TemporaryDirectory() as tmp:
            summary = dashboard_summary(Path(tmp))
            self.assertEqual(summary["runs"]["total_runs"], 0)
            self.assertEqual(summary["models"], [])
            self.assertEqual(summary["modes"], [])


if __name__ == "__main__":
    unittest.main()
