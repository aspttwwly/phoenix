import tempfile
import unittest
from pathlib import Path

from phoenix_reliability import ProviderReliabilityStore


class ProviderReliabilityStoreTests(unittest.TestCase):
    def test_records_health_and_summarizes_recent_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProviderReliabilityStore(Path(tmp))
            store.record_health(
                "cycle_1",
                [
                    {"provider": "deepseek_main", "ok": True, "selected": True, "model_count": 2},
                    {"provider": "ollama_local", "ok": False, "selected": False, "error": "Service unavailable"},
                ],
            )
            store.record_health(
                "cycle_2",
                [
                    {"provider": "deepseek_main", "ok": False, "selected": True, "error": "Timeout"},
                ],
            )

            summary = store.summarize_provider("deepseek_main")

        self.assertEqual(summary["sample_size"], 2)
        self.assertEqual(summary["ok_count"], 1)
        self.assertEqual(summary["success_rate"], 0.5)
        self.assertFalse(summary["last_ok"])
        self.assertIn("1/2 recent health checks OK", summary["label"])
        self.assertIn("Timeout", summary["label"])

    def test_enrich_config_adds_reliability_history_to_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProviderReliabilityStore(Path(tmp))
            store.record_health("cycle_1", [{"provider": "deepseek_main", "ok": True, "selected": True}])
            config = {"providers": {"deepseek_main": {"local": False}}, "models": {}}

            enriched = store.enrich_config(config)

        provider = enriched["providers"]["deepseek_main"]
        self.assertIn("reliability", provider)
        self.assertEqual(provider["reliability_history"]["ok_count"], 1)
        self.assertNotIn("reliability", config["providers"]["deepseek_main"])


if __name__ == "__main__":
    unittest.main()
