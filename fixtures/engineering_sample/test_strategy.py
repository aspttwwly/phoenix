"""Behavioral checks against independently specified delayed signals."""

import unittest

positions = None  # Supplied by the fixed harness after source hash verification.


class DelayedSignalTests(unittest.TestCase):
    def test_signal_uses_information_available_before_the_period(self):
        self.assertEqual(positions([100.0, 110.0, 99.0, 108.9]), [0, 0, 1, 0])

    def test_changing_current_price_cannot_change_current_position(self):
        first = positions([100.0, 102.0, 101.0, 104.0])
        changed = positions([100.0, 102.0, 101.0, 1.0])
        self.assertEqual(first[-1], changed[-1])

    def test_warmup_empty_and_flat_prices(self):
        self.assertEqual(positions([]), [])
        self.assertEqual(positions([100.0]), [0])
        self.assertEqual(positions([100.0, 100.0, 100.0]), [0, 0, 0])

    def test_signal_alignment_on_fixed_sequence(self):
        self.assertEqual(positions([100, 102, 101, 104, 103, 107]), [0, 0, 1, 0, 1, 0])
