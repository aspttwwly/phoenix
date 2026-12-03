"""Offline EX01 role routing; never contact an account or change native settings."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.conversation_service import ConversationService
from collaboration.conversation_store import ConversationStore
from collaboration.worker import ConversationWorker
from runners.base import RunnerRequest, RunnerResult
from runners.cli import codex_command
from runners.profiles import _finish, load_profiles, permission_subject

ROOT = Path(__file__).resolve().parents[1]


class Ex01ProfileTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".model_committee_backups" / "ex01_profile_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "native"
        self.home.mkdir()
        self.config = self.home / "config.toml"
        self.config.write_text('model="gpt-6-astra"\n[features]\nrespect_system_proxy=true\n', encoding="utf-8")
        (self.home / "auth.json").write_text("{}", encoding="utf-8")
        self.executable = self.root / "fixture-codex.exe"
        self.executable.write_bytes(b"offline identity fixture; never executed")
        self.environ = patch.dict(os.environ, {
            "CODEX_HOME": str(self.home), "QWEN_HOME": str(self.root / "qwen"),
            "PHOENIX_CODEX_MODEL": "gpt-6-astra",
        })
        self.environ.start()
        self.addCleanup(self.environ.stop)
        self.runtime = patch("runners.profiles._runtime_paths", return_value=(str(self.executable), None, None))
        self.runtime.start()
        self.addCleanup(self.runtime.stop)
        self.sequence = 0

    def profiles(self):
        return {item["profile_id"]: item for item in load_profiles(self.root)}

    def verified_sol(self):
        profile = self.profiles()["codex-sol-discussion"]
        proof = self.root / "collaboration_data" / "runner_probes" / "codex-sol-discussion.json"
        proof.parent.mkdir(parents=True, exist_ok=True)
        proof.write_text(json.dumps({
            "permission_subject": permission_subject(profile), "read_only": "supported", "tools_empty": True,
        }), encoding="utf-8")
        profile = self.profiles()["codex-sol-discussion"]
        self.assertTrue(profile["enabled"], profile["blocked_reasons"])
        return profile

    def write(self):
        self.sequence += 1
        return {"actor": "local_owner", "idempotency_key": "ex01-profile-" + str(self.sequence)}

    def test_explicit_sol_retains_native_default_and_settings_bytes(self):
        before = self.config.read_bytes()
        profiles = self.profiles()
        sol = profiles["codex-sol-discussion"]
        default = profiles["codex-discussion"]
        self.assertEqual(sol["model"], "gpt-6-sol")
        self.assertEqual(sol["roles"], ["planner", "reviewer", "acceptor"])
        self.assertEqual(default["model"], "gpt-6-astra")
        self.assertEqual(default["roles"], ["planner", "acceptor"])
        self.assertEqual(sol["credential_ref"], {"kind": "native_codex"})
        self.assertEqual(sol["codex_network_policy"], default["codex_network_policy"])
        self.assertEqual(self.config.read_bytes(), before)

    def test_exact_sol_is_pinned_for_new_and_resumed_commands(self):
        profile = self.profiles()["codex-sol-discussion"]
        for native in (None, "ex01-existing-sol-session"):
            with self.subTest(native=native):
                request = RunnerRequest("run", "task", "agent", "reviewer", profile, native,
                                        "Only discuss", [], self.root / "agent")
                command = codex_command(profile, request)
                self.assertEqual(command[command.index("--model") + 1], "gpt-6-sol")
                self.assertIn("--ignore-user-config", command)
                self.assertIn("features.shell_tool=false", command)
                self.assertIn("mcp_servers={}", command)
                self.assertEqual(command[command.index("--sandbox") + 1], "read-only")
                self.assertNotIn("gpt-6-astra", command)
                self.assertNotIn("gpt-6.1-sol", command)
                self.assertEqual("resume" in command, native is not None)

    def test_sol_needs_its_own_model_bound_permission_proof(self):
        profiles = self.profiles()
        sol, default = profiles["codex-sol-discussion"], profiles["codex-discussion"]
        self.assertNotEqual(permission_subject(sol), permission_subject(default))
        self.assertEqual(sol["capabilities"]["read_only"], "unverified")
        self.assertFalse(sol["enabled"])
        proof_dir = self.root / "collaboration_data" / "runner_probes"
        proof_dir.mkdir(parents=True, exist_ok=True)
        (proof_dir / "codex-sol-discussion.json").write_text(json.dumps({
            "permission_subject": permission_subject(default), "read_only": "supported", "tools_empty": True,
        }), encoding="utf-8")
        self.assertFalse(self.profiles()["codex-sol-discussion"]["enabled"])
        self.verified_sol()

    def test_role_or_model_changes_invalidate_session_fingerprint(self):
        sol = self.verified_sol()
        changed_roles = _finish({**copy.deepcopy(sol), "roles": ["planner", "acceptor"]}, self.root)
        self.assertEqual(permission_subject(sol), permission_subject(changed_roles))
        self.assertNotEqual(sol["fingerprint"], changed_roles["fingerprint"])
        changed_model = _finish({**copy.deepcopy(sol), "model": "gpt-6.1-sol"}, self.root)
        self.assertNotEqual(sol["fingerprint"], changed_model["fingerprint"])
        self.assertFalse(changed_model["enabled"])

    def test_three_roles_keep_separate_native_sessions_and_continuation(self):
        profile = self.verified_sol()
        store = ConversationStore(self.root)
        project = store.create_project({"name": "EX01 offline role fixture"}, **self.write())["data"]["project"]
        goal = store.create_goal_revision(project["project_id"], {"content": {
            "objective": "Discuss one synthetic role fixture", "success_criteria": ["Separate role history"],
        }}, expected_version=project["version"], **self.write())["data"]
        store.decide_revision("goal", goal["goal_revision"]["goal_revision_id"], "approve",
                              expected_version=goal["project"]["version"], **self.write())
        task = store.create_task(project["project_id"], {"title": "Role isolation"}, **self.write())["data"]["task"]
        service = ConversationService(store, self.root)
        sessions, requests = {}, []
        with patch.object(service, "_profiles", return_value=[profile]):
            for role in ("planner", "reviewer", "acceptor"):
                sessions[role] = service.create_session(task["task_id"], role, profile["profile_id"],
                    expected_version=store.get_task(task["task_id"])["version"], **self.write())["data"]["session"]
                service.send(task["task_id"], sessions[role]["session_id"], "role-only-" + role,
                             expected_version=store.get_task(task["task_id"])["version"], **self.write())

        class Runner:
            def run(inner_self, request, emit, cancelled):
                requests.append(request)
                return RunnerResult("completed", text="reply-for-" + request.role,
                                    native_session_id="ex01-native-" + request.role,
                                    actual_model="gpt-6-sol", provider="codex", exit_code=0)

        worker = ConversationWorker(store, self.root, runner_factory=lambda *_: Runner(),
                                    profile_loader=lambda _: [profile])
        for _ in sessions:
            self.assertTrue(worker.run_once())
        self.assertEqual(len({item["session_id"] for item in sessions.values()}), 3)
        observed = store.list_agent_sessions(task["task_id"])
        self.assertEqual(len({item["native_session_id"] for item in observed}), 3)
        for role in sessions:
            service.send(task["task_id"], sessions[role]["session_id"], "continue-role-" + role,
                         expected_version=store.get_task(task["task_id"])["version"], **self.write())
        for _ in sessions:
            self.assertTrue(worker.run_once())
        for request in requests[3:]:
            self.assertEqual(request.profile["model"], "gpt-6-sol")
            self.assertEqual(request.native_session_id, "ex01-native-" + request.role)
            messages = json.dumps(request.messages)
            self.assertIn("reply-for-" + request.role, messages)
            for other in set(sessions) - {request.role}:
                self.assertNotIn("role-only-" + other, messages)
                self.assertNotIn("reply-for-" + other, messages)
        self.assertFalse(worker.run_once())
        self.assertEqual(store.get_task(task["task_id"])["engineering_result"], "unverified")


if __name__ == "__main__":
    unittest.main()
