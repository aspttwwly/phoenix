import importlib
import json
import unittest
from unittest.mock import patch

from review_result import REVIEW_SCHEMA, review_subject_hash

try:
    import httpx  # noqa: F401 - TestClient requires this optional dependency.
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from web.api.auth import verify_api_key

    WEB_AVAILABLE = True
except ImportError:
    WEB_AVAILABLE = False


@unittest.skipUnless(WEB_AVAILABLE, "optional FastAPI/httpx dependencies are not installed")
class PatchApiTests(unittest.TestCase):
    diff = "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-old\n+new\n"

    def setUp(self):
        self.router_module = importlib.import_module("web.api.routers.patch")
        app = FastAPI()
        app.include_router(self.router_module.router, prefix="/api/patch")
        app.dependency_overrides[verify_api_key] = lambda: None
        self.client = TestClient(app)
        self.subject = review_subject_hash({"kind": "patch_proposal", "diff": self.diff})

    def tearDown(self):
        self.client.close()

    def report(self, **changes):
        report = {
            "schema": REVIEW_SCHEMA,
            "subject_hash": self.subject,
            "verdict": "APPROVE",
            "reason": "The proposed source change is within the supplied diff; behavior tests remain separate.",
            "evidence_refs": [f"diff:{self.subject}"],
        }
        report.update(changes)
        return json.dumps(report)

    def request_review(self, output, *, transport_ok=True, results=None, dry_run=False, diff=None):
        payload = {
            "run_id": "fixture-review",
            "dry_run": dry_run,
            "models": ["reviewer"],
            "results": results
            if results is not None
            else [{"alias": "reviewer", "role_id": "general", "ok": transport_ok, "output": output}],
        }
        with patch.object(self.router_module, "get_committee_runner") as get_runner:
            get_runner.return_value.run.return_value = payload
            get_runner.return_value.expected_review_participants.return_value = [("reviewer", "general")]
            response = self.client.post(
                "/api/patch/review", json={"diff": self.diff if diff is None else diff, "model_aliases": ["reviewer"]}
            )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_request_success_does_not_approve_denial_or_prose(self):
        for output, expected in ((self.report(verdict="ISSUES"), "ISSUES"), ("I reject this patch.", "UNVERIFIED")):
            result = self.request_review(output)
            self.assertTrue(result["transport_ok"])
            self.assertTrue(result["reviews"][0]["ok"])
            self.assertEqual(result["verdict"], expected)

    def test_positive_report_requires_binding_evidence_and_live_request(self):
        result = self.request_review(self.report())
        self.assertEqual(result["verdict"], "APPROVE")
        for key in ("transport_ok", "report_valid", "subject_match", "evidence_valid"):
            self.assertIs(result[key], True)
            self.assertIs(result["reviews"][0][key], True)
        for output, options in (
            (self.report(evidence_refs=[]), {}),
            (self.report(), {"diff": self.diff + "changed"}),
            (self.report(), {"dry_run": True}),
            (self.report(), {"transport_ok": False}),
        ):
            with self.subTest(options=options):
                self.assertEqual(self.request_review(output, **options)["verdict"], "UNVERIFIED")

    def test_empty_or_partial_results_do_not_vacuously_approve(self):
        for results in ([], [{"alias": "wrong", "ok": True, "output": self.report()}]):
            self.assertEqual(self.request_review("", results=results)["verdict"], "UNVERIFIED")

    def test_blank_diff_is_rejected_before_calling_a_model(self):
        with patch.object(self.router_module, "get_committee_runner") as get_runner:
            response = self.client.post("/api/patch/review", json={"diff": " \n\t"})
        self.assertEqual(response.status_code, 422)
        get_runner.assert_not_called()

    def test_unimplemented_actions_return_501(self):
        requests = (
            ("/api/patch/apply", {"json": {"session_id": "fixture"}}),
            ("/api/patch/verify?session_id=fixture", {}),
            ("/api/patch/rollback?session_id=fixture", {}),
        )
        for path, kwargs in requests:
            with self.subTest(path=path):
                response = self.client.post(path, **kwargs)
                self.assertEqual(response.status_code, 501)
                self.assertEqual(response.json()["detail"]["code"], "not_implemented")


if __name__ == "__main__":
    unittest.main()
