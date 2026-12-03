import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.domain import CollaborationError
from collaboration.engineering_store import EngineeringStore
from collaboration.project_adapter import ADAPTER_ID, BOARD_URL, ProjectAdapterService


class ProjectAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.source = self.base / "source"
        self.data = self.base / "phoenix"
        self.osc = self.source / "osc_optimizer"
        (self.osc / "scripts").mkdir(parents=True)
        (self.osc / "research_board_events").mkdir()
        self.run_id = "123456789abc"
        self.output = self.osc / "outputs/research_board_runs" / self.run_id
        self.output.mkdir(parents=True)
        self.registry = {"version": "fixture-v1", "jobs": [{"id": "REGISTERED", "taskId": "EXTERNAL",
                         "enabled": True, "script": "osc_optimizer/scripts/job.py"}]}
        self.dump(self.osc / "research_board_control.json", self.registry)
        for name in ["research_board_service.py", "research_board.py", "job.py"]:
            (self.osc / "scripts" / name).write_text("# A fixture, never execute this file.\n", encoding="utf-8")
        self.dump(self.output / "metrics.json", {"externalCalls": 0, "cost": None, "api_key": "do-not-copy-secret"})
        (self.output / "code_snapshot.py").write_text("# Frozen source fixture\n", encoding="utf-8")
        self.completion = {"status": "COMPLETE_NO_NEW_RETURNS", "holdoutConsumed": False,
                           "productionApproved": False, "financialBenefitStatus": "UNKNOWN",
                           "artifacts": {name: self.sha(self.output / name) for name in ["metrics.json", "code_snapshot.py"]}}
        self.dump(self.output / "completion.json", self.completion)
        self.event_path = self.osc / "research_board_events" / f"run_{self.run_id}.json"
        self.event = {"kind": "run", "id": self.run_id, "controlJobId": "REGISTERED", "taskId": "EXTERNAL",
                      "status": "完成", "stage": "Frozen diagnostics", "exitCode": 0,
                      "startedAt": "2026-01-01T00:00:00+08:00", "finishedAt": "2026-01-01T00:00:01+08:00",
                      "scriptPath": str(self.osc / "scripts/job.py"), "outputPath": str(self.output),
                      "csrfToken": "never-export-control-token"}
        self.dump(self.event_path, self.event)
        self.store = EngineeringStore(self.data)
        self.serial = 0
        self.project = self.store.create_project({"name": "Connected project"}, **self.write())["data"]["project"]
        goal = self.store.create_goal_revision(self.project["project_id"], {"content": {
            "objective": "Link saved evidence", "success_criteria": ["Keep original claims separate."]}},
            expected_version=self.project["version"], **self.write())
        self.project = self.store.decide_revision("goal", goal["data"]["goal_revision"]["goal_revision_id"], "approve",
                        expected_version=goal["data"]["project"]["version"], **self.write())["data"]["project"]
        self.calls = []
        self.service = ProjectAdapterService(self.store, self.data,
                       catalog={ADAPTER_ID: self.source}, fetch_state=self.state)
        connected = self.service.connect(self.project["project_id"], ADAPTER_ID,
                    expected_version=self.project["version"], **self.write())
        self.connection = connected["data"]["connection"]
        self.project = connected["data"]["project"]
        self.task = self.store.create_task(self.project["project_id"], {"title": "Existing run observer"},
                         **self.write())["data"]["task"]

    @staticmethod
    def dump(path, value):
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def write(self, key=None):
        self.serial += 1
        return {"actor": "local_owner", "idempotency_key": key or f"adapter-{self.serial}"}

    def state(self, url):
        self.calls.append(url)
        return {"kind": "research-board-control-v1", "closed": False, "error": "", "activeRunCount": 0,
                "csrfToken": "never-export-live-token", "servedAt": "2026-01-01T00:00:00Z",
                "serviceSha256": self.sha(self.osc / "scripts/research_board_service.py"),
                "recorderSha256": self.sha(self.osc / "scripts/research_board.py"),
                "jobs": [{"id": "REGISTERED", "title": "Frozen job", "canRun": True, "secret": "not-a-job-field"}],
                "runs": [dict(self.event)], "externalRuns": [], "artifactRows": {"secret": "not-exported"}}

    def attach(self, **changes):
        arguments = {"expected_version": self.task["version"], **self.write(), **changes}
        return self.service.attach_existing_run(self.connection["connection_id"], self.task["task_id"], self.run_id, **arguments)

    def assert_error(self, code, operation):
        with self.assertRaises(CollaborationError) as failure:
            operation()
        self.assertEqual(failure.exception.code, code)

    def test_catalog_and_persistent_connection_never_offer_second_execution_owner(self):
        catalog = self.service.catalog()
        self.assertTrue(catalog[0]["available"])
        self.assertFalse(catalog[0]["can_execute"])
        self.assertFalse(catalog[0]["ownership_transfer_available"])
        self.assertEqual(self.service.connections(self.project["project_id"]), [self.connection])
        reopened = ProjectAdapterService(EngineeringStore(self.data), self.data, catalog={ADAPTER_ID: self.source})
        self.assertEqual(reopened.connections()[0]["execution_owner"], "legacy_4173")

    def test_registration_requires_known_adapter_and_current_project_version(self):
        another = self.store.create_project({"name": "Another"}, **self.write())["data"]["project"]
        self.assert_error("unknown_project_adapter", lambda: self.service.connect(another["project_id"], "../../arbitrary",
                          expected_version=another["version"], **self.write()))
        self.assert_error("version_conflict", lambda: self.service.connect(another["project_id"], ADAPTER_ID,
                          expected_version=another["version"] + 1, **self.write()))

    def test_live_observation_is_allowlisted_and_drops_control_tokens_and_nested_payloads(self):
        with patch("subprocess.Popen", side_effect=AssertionError("No process may be launched")):
            observed = self.service.observe(self.connection["connection_id"])
        self.assertTrue(observed["live"]["available"])
        self.assertTrue(observed["jobs"][0]["legacy_can_run"])
        self.assertFalse(observed["jobs"][0]["can_execute"])
        self.assertEqual(self.calls, [BOARD_URL + "/api/control/state"])
        for secret in ["never-export", "not-a-job-field", "not-exported", "csrfToken"]:
            self.assertNotIn(secret, json.dumps(observed))
        self.assert_error("external_execution_owner", lambda: self.service.assert_can_execute(self.connection["connection_id"]))

    def test_offline_or_wrong_controller_stays_unverified_without_replay(self):
        self.service._fetch_state = lambda _url: (_ for _ in ()).throw(OSError("private URL/token detail"))
        result = self.service.observe(self.connection["connection_id"])
        self.assertFalse(result["live"]["available"])
        self.assertEqual(result["jobs"], [])
        self.assertNotIn("private", str(result))
        self.service._fetch_state = lambda _url: {"kind": "other-app"}
        self.assertEqual(self.service.observe(self.connection["connection_id"])["live"]["error"], "project_controller_mismatch")

    def test_live_code_and_registered_source_drift_are_not_trusted(self):
        state = self.state(BOARD_URL)
        state["serviceSha256"] = "0" * 64
        self.service._fetch_state = lambda _url: state
        self.assertEqual(self.service.observe(self.connection["connection_id"])["live"]["error"], "project_controller_changed")
        (self.osc / "scripts/research_board.py").write_text("# Changed", encoding="utf-8")
        self.assertEqual(self.service.observe(self.connection["connection_id"])["live"]["error"], "project_registration_changed")

    def test_manual_registration_refresh_keeps_old_capture_and_never_changes_execution_owner(self):
        linked = self.attach()["data"]["link"]
        (self.osc / "scripts/research_board.py").write_text("# Changed registration\n", encoding="utf-8")
        result = self.service.refresh_connection(self.connection["connection_id"],
                 expected_version=self.connection["version"], **self.write())
        refreshed = result["data"]["connection"]
        self.assertEqual(refreshed["version"], 2)
        self.assertEqual(len(refreshed["registration_history"]), 1)
        self.assertEqual(refreshed["execution_owner"], "legacy_4173")
        self.assertFalse(refreshed["can_execute"])
        self.assertEqual(self.service.links(self.task["task_id"])[0], linked)
        self.assertTrue(self.service.observe(refreshed["connection_id"])["live"]["available"])

    def test_archived_tasks_cannot_receive_new_evidence_links(self):
        with self.store._connection() as connection:
            task = self.store._read(connection, "tasks", self.task["task_id"])
            task["status"] = "completed"
            self.store._save(connection, "tasks", task)
        self.assert_error("gate_blocked", self.attach)
        self.assertEqual(self.service.links(self.task["task_id"]), [])

    def test_explicit_attachment_copies_verified_sanitized_evidence_without_acceptance(self):
        source_before = self.sha(self.output / "metrics.json")
        with patch("subprocess.Popen", side_effect=AssertionError("No execution")):
            result = self.attach()
        link = result["data"]["link"]
        self.assertEqual(link["external_run_id"], self.run_id)
        self.assertEqual(link["binding"]["goal_revision_id"], self.task["goal_revision_id"])
        self.assertIsNone(link["binding"]["delivery_id"])
        self.assertEqual(link["engineering_result"], "unverified")
        self.assertFalse(link["release_authorized"])
        self.assertFalse(link["input_references_verified"])
        self.assertEqual(link["external_declaration"]["financialBenefitStatus"], "UNKNOWN")
        self.assertEqual(result["data"]["task"]["status"], "planning")
        for artifact in link["artifacts"]:
            target = self.data / artifact["path"]
            self.assertEqual(self.sha(target), artifact["sha256"])
            self.assertNotIn("do-not-copy-secret", target.read_text(encoding="utf-8"))
            self.assertNotIn("never-export-control-token", target.read_text(encoding="utf-8"))
        self.assertEqual(self.sha(self.output / "metrics.json"), source_before)
        self.assertEqual(self.calls, [])  # Capture can use frozen files while the observer is offline.
        self.assertEqual(self.service.verify_link(link["link_id"])["artifact_integrity"], "verified")

    def test_lost_ack_replay_keeps_one_link_one_capture_and_one_event(self):
        first = self.attach(idempotency_key="same")
        again = self.attach(idempotency_key="same")
        self.assertTrue(again["replayed"])
        self.assertEqual(first["data"]["link"], again["data"]["link"])
        self.assertEqual(len(self.service.links(self.task["task_id"])), 1)
        directories = list((self.store.root / "project_connections" / self.connection["connection_id"]).iterdir())
        self.assertEqual(len(directories), 1)
        reopened = ProjectAdapterService(EngineeringStore(self.data), self.data, catalog={ADAPTER_ID: self.source})
        self.assertEqual(reopened.links(self.task["task_id"]), self.service.links(self.task["task_id"]))

    def test_changed_or_missing_artifacts_cannot_be_linked_or_promoted(self):
        (self.output / "metrics.json").write_text("{}", encoding="utf-8")
        self.assert_error("external_evidence_hash_mismatch", self.attach)
        self.assertEqual(self.service.links(self.task["task_id"]), [])
        self.assertEqual(self.store.get_task(self.task["task_id"])["version"], self.task["version"])

    def test_traversal_and_credential_manifest_paths_are_rejected(self):
        for name, expected in [("../outside.txt", "unsafe_project_path"), ("api_key.txt", "credential_path_blocked")]:
            with self.subTest(name=name):
                altered = dict(self.completion, artifacts={name: "0" * 64})
                self.dump(self.output / "completion.json", altered)
                self.assert_error(expected, self.attach)
        self.assertEqual(self.service.links(self.task["task_id"]), [])

    def test_nonterminal_run_and_output_redirection_are_rejected(self):
        event = dict(self.event, finishedAt=None)
        self.dump(self.event_path, event)
        self.assert_error("external_run_not_terminal", self.attach)
        self.dump(self.event_path, dict(self.event, outputPath=str(self.base)))
        self.assert_error("external_output_mismatch", self.attach)

    def test_different_task_or_script_identity_cannot_be_attached(self):
        self.dump(self.event_path, dict(self.event, taskId="wrong"))
        self.assert_error("unregistered_external_run", self.attach)
        self.dump(self.event_path, dict(self.event, scriptPath=str(self.base / "other.py")))
        self.assert_error("external_script_mismatch", self.attach)
        self.dump(self.event_path, self.event)
        another = self.store.create_project({"name": "Not linked"}, **self.write())["data"]["project"]
        # A raw task still needs a goal, so use an independent valid task from a second store fixture.
        with self.store._connection() as connection:
            record = self.store._read(connection, "tasks", self.task["task_id"])
            record["project_id"] = another["project_id"]
            self.store._save(connection, "tasks", record)
        self.assert_error("cross_project_attachment", self.attach)

    def test_tampered_capture_is_visible_and_never_becomes_engineering_pass(self):
        linked = self.attach()["data"]["link"]
        (self.data / linked["artifacts"][0]["path"]).write_text("tampered", encoding="utf-8")
        check = self.service.verify_link(linked["link_id"])
        self.assertEqual(check["artifact_integrity"], "failed")
        self.assertEqual(check["engineering_result"], "unverified")
        self.assertFalse(check["release_authorized"])

    def test_new_approved_goal_expires_the_attachment_binding(self):
        linked = self.attach()["data"]["link"]
        project = self.store.get_project(self.project["project_id"])
        goal = self.store.create_goal_revision(project["project_id"], {"content": {
            "objective": "Different goal", "success_criteria": ["New criteria"]}},
            expected_version=project["version"], **self.write())
        self.store.decide_revision("goal", goal["data"]["goal_revision"]["goal_revision_id"], "approve",
              expected_version=goal["data"]["project"]["version"], **self.write())
        self.assertFalse(self.service.verify_link(linked["link_id"])["binding_current"])

    def test_hardlinked_artifact_is_rejected(self):
        original = self.output / "metrics.json"
        alias = self.base / "outside-alias.json"
        try:
            os.link(original, alias)
        except OSError:
            self.skipTest("Hard links unavailable on this fixture filesystem")
        self.assert_error("unsupported_project_file", self.attach)

    def test_source_changed_during_capture_leaves_no_authority_link(self):
        from collaboration import project_adapter
        real_read = project_adapter._read_file
        count = 0
        def changed(root, relative, **kwargs):
            nonlocal count
            data = real_read(root, relative, **kwargs)
            if relative.endswith("metrics.json"):
                count += 1
                if count == 2:
                    return data + b" "
            return data
        with patch.object(project_adapter, "_read_file", side_effect=changed):
            self.assert_error("project_file_changed", self.attach)
        self.assertEqual(self.service.links(self.task["task_id"]), [])


if __name__ == "__main__":
    unittest.main()
