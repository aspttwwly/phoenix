"""Do not turn a known pre-dispatch refusal into a missing validation report."""

import datetime as dt
import sys
import unittest
from unittest.mock import patch

import test_p5_executor as support

from collaboration.pilot_isolation import IsolationUnavailable


class UndispatchedPilotTests(unittest.TestCase):
    def setUp(self):
        self.fixture = support.PilotExecutorTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.prepare()

    def test_known_native_refusal_keeps_its_reason_and_creates_no_validation(self):
        refused = {"status": "failed", "code_resumed": False, "exit_code": None,
                   "tree_stopped": True, "output_complete": False, "process_info": {},
                   "stdout": b"", "stderr": b"", "reason": "Native input scope is not allowed.",
                   "finished_at": dt.datetime.now(dt.timezone.utc).isoformat()}
        with (patch("collaboration.pilot_isolation.PilotIsolation.prepare_runtime",
                    return_value={"python": sys.executable, "fingerprint": "a" * 64}),
              patch("collaboration.pilot_isolation.PilotIsolation.run", return_value=refused)):
            job = self.fixture.run_job("run_tests", expected="blocked")
        self.assertEqual(job["reason"], refused["reason"])
        self.assertIs(job["executed"], False)
        self.assertEqual(self.fixture.state()["validations"], [])
        self.assertEqual(len(self.fixture.state()["jobs"]), 2)
        self.assertTrue(any(item["kind"] == "stdout" for item in job["result"]["artifacts"]))

    def test_untrusted_runtime_is_blocked_before_dispatch_with_specific_reason(self):
        with (patch("collaboration.pilot_isolation.PilotIsolation.prepare_runtime",
                    side_effect=IsolationUnavailable("Trusted runtime fingerprint mismatch.")),
              patch("collaboration.pilot_isolation.PilotIsolation.run",
                    side_effect=AssertionError("Never dispatch an untrusted runtime."))):
            job = self.fixture.run_job("run_tests", expected="blocked")
        self.assertIn("Trusted runtime fingerprint mismatch", job["reason"])
        self.assertNotIn("validation_incomplete", job["reason"])
        self.assertEqual(self.fixture.state()["validations"], [])

    def test_unconfirmed_resume_is_unknown_without_false_validation_or_replay(self):
        uncertain = {"status": "failed", "code_resumed": None, "exit_code": None,
                     "tree_stopped": True, "output_complete": False, "process_info": {},
                     "stdout": b"", "stderr": b"", "reason": "Native resume result is unknown.",
                     "finished_at": dt.datetime.now(dt.timezone.utc).isoformat()}
        with (patch("collaboration.pilot_isolation.PilotIsolation.prepare_runtime",
                    return_value={"python": sys.executable, "fingerprint": "a" * 64}),
              patch("collaboration.pilot_isolation.PilotIsolation.run", return_value=uncertain)):
            job = self.fixture.run_job("run_tests", expected="state_unknown")
        self.assertIsNone(job["executed"])
        self.assertEqual(self.fixture.state()["validations"], [])
        self.assertEqual(len(self.fixture.state()["jobs"]), 2)
