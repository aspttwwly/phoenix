"""The manual sample script's proposal default; no HTTP, models, or stored sample data."""

import json
import unittest

from scripts.p3_sample_step import model_proposal_payload


class SampleModelProposalTests(unittest.TestCase):
    def test_default_uses_flash_via_qwen_and_binds_the_current_fixed_delivery(self):
        state = {"current_delivery_id": "delivery_current", "deliveries": [
            {"delivery_id": "delivery_current", "tree_hash": "a" * 64},
            {"delivery_id": "delivery_unrelated", "tree_hash": "b" * 64},
        ]}
        payload = model_proposal_payload(state)
        self.assertEqual(payload["profile_id"], "qwen-deepseek-flash-committee")
        self.assertNotIn("pro", payload["profile_id"].split("-"))
        self.assertIn(json.dumps({"base_delivery_id": "delivery_current", "base_tree_hash": "a" * 64}), payload["instruction"])
        self.assertNotIn("delivery_unrelated", payload["instruction"])
        self.assertNotIn("deepseek-v4-pro", str(payload))
        self.assertEqual(set(payload), {"profile_id", "instruction"})

    def test_missing_current_delivery_never_falls_back_to_an_unrelated_proposal(self):
        with self.assertRaises(ValueError):
            model_proposal_payload({"current_delivery_id": "missing", "deliveries": [
                {"delivery_id": "other", "tree_hash": "b" * 64},
            ]})


if __name__ == "__main__":
    unittest.main()
