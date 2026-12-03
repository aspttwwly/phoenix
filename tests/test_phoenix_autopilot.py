import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from model_committee import CommitteeRunner
from model_committee_patch import ControlledPatchWorkflow
from phoenix_autopilot import AutopilotRecord, PhoenixAutopilot
from review_result import REVIEW_SCHEMA


def semantic_approval_fixture(autopilot, diff, *, reason, models, work_order=None, inputs=None, manifest=None):
    """Bound test double; production model reports are exercised in review-gate tests."""
    work_order = work_order or autopilot.patch_plan_store.read_latest_work_order()
    inputs = inputs or autopilot.patch_plan_store.patch_lab_inputs(work_order)
    diff = diff.strip() + "\n"
    manifest = manifest or ControlledPatchWorkflow(autopilot.root).build_patch_manifest(
        diff, requirement=inputs["requirement"], allowed_paths=inputs["target_files"], approved=True
    )
    subject_hash, evidence, _snapshot = autopilot._patch_review_materials(work_order, inputs, diff, manifest)
    raw_report = json.dumps(
        {
            "schema": REVIEW_SCHEMA,
            "subject_hash": subject_hash,
            "verdict": "APPROVE",
            "reason": reason,
            "evidence_refs": list(evidence),
        }
    )
    selected_models = autopilot._patch_loop_semantic_review_models()
    runner = CommitteeRunner(autopilot._committee_config_for_models(selected_models), autopilot.committee_config_path)
    participants = runner.expected_review_participants(selected_models)
    return {
        "ok": True,
        "transport_ok": True,
        "report_valid": True,
        "subject_match": True,
        "evidence_valid": True,
        "subject_hash": subject_hash,
        "evidence_refs": list(evidence),
        "verdict": "APPROVE",
        "reason": reason,
        "models": models,
        "dry_run": False,
        "expected_participants": participants,
        "reviews": [
            {"alias": alias, "role_id": role, "ok": True, "output": raw_report} for alias, role in participants
        ],
    }


def sample_config():
    return {
        "settings": {},
        "providers": {
            "deepseek_main": {
                "type": "openai_compatible",
                "base_url": "https://api.deepseek.com",
                "local": False,
            },
            "deepseek_proxy_do_not_use": {
                "type": "openai_compatible",
                "base_url": "https://proxy.example/deepseek-compatible",
                "local": False,
            },
            "ollama_local": {
                "type": "openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "local": True,
            },
        },
        "roles": {
            "planner": {"name": "Planner", "prompt": "Plan."},
        },
        "models": {
            "deepseek_v4_pro_remote": {
                "provider": "deepseek_main",
                "model": "deepseek-v4-pro",
                "roles": ["planner"],
            },
            "local_reasoner": {
                "provider": "ollama_local",
                "model": "qwen3:30b",
                "roles": ["planner"],
            },
        },
    }


class PhoenixAutopilotTests(unittest.TestCase):
    def test_deepseek_key_file_targets_explicit_provider_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key_file = root / "deepseek_api_key.txt"
            key_file.write_text("temporary-test-key", encoding="utf-8")
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "deepseek_key_file": "deepseek_api_key.txt",
                    "deepseek_provider_ids": ["deepseek_main"],
                },
            )

            effective = autopilot._config_with_deepseek_key_file()

        self.assertEqual(effective["providers"]["deepseek_main"]["api_key_file"], str(key_file))
        self.assertNotIn("api_key_file", effective["providers"]["deepseek_proxy_do_not_use"])

    def test_dry_run_missing_deepseek_needs_attention_not_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                sample_config(),
                Path(tmp) / "committee_config.json",
                {"require_deepseek": True},
            )

            decision = autopilot._decision(
                verification=[{"ok": True, "command": ["fixture-test"], "returncode": 0, "stdout": "", "stderr": ""}],
                committee={"ok": True, "deepseek_ok": False, "dry_run": True},
            )

        self.assertEqual(decision["status"], "NEEDS_ATTENTION")
        self.assertIn("live DeepSeek", decision["summary"])

    def test_live_missing_deepseek_still_blocks_when_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                sample_config(),
                Path(tmp) / "committee_config.json",
                {"require_deepseek": True},
            )

            decision = autopilot._decision(
                verification=[{"ok": True, "command": ["fixture-test"], "returncode": 0, "stdout": "", "stderr": ""}],
                committee={"ok": True, "deepseek_ok": False, "dry_run": False},
            )

        self.assertEqual(decision["status"], "BLOCKED")

    def test_selected_models_use_explicit_deepseek_provider_ids(self):
        config = sample_config()
        config["models"]["deepseek_proxy_alias"] = {
            "provider": "deepseek_proxy_do_not_use",
            "model": "deepseek-compatible-proxy",
            "roles": ["planner"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                config,
                Path(tmp) / "committee_config.json",
                {"deepseek_provider_ids": ["deepseek_main"]},
            )

            selected = autopilot._selected_models()

        self.assertIn("deepseek_v4_pro_remote", selected)
        self.assertIn("local_reasoner", selected)
        self.assertNotIn("deepseek_proxy_alias", selected)

    def test_invalid_verification_command_reports_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                sample_config(),
                Path(tmp) / "committee_config.json",
                {"verification_commands": [123]},
            )

            checks = autopilot._run_verification()

        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0]["ok"])
        self.assertIn("Invalid verification command type", checks[0]["stderr"])

    def test_autopilot_records_cycle_in_stage_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"stage_plan_id": "test-v1-plan"},
            )
            plan = autopilot._ensure_stage_plan("v1.0", "v1.0")
            records = AutopilotRecord(
                cycle_id="autopilot_test",
                stage="v1.0",
                target_version="v1.0",
                status="PASS",
                summary="Verification and committee gates passed.",
                verification_path=str(root / "docs" / "verification" / "v1.0.md"),
                committee_review_path=str(root / "docs" / "committee_reviews" / "v1.0.md"),
                state_path=str(root / "docs" / "autopilot" / "autopilot_test.json"),
                report_path=str(root / "runs" / "autopilot_test" / "report.md"),
            )

            state = autopilot._record_stage_plan_cycle(
                plan=plan,
                stage="v1.0",
                target="v1.0",
                cycle_id="autopilot_test",
                selected_models=["deepseek_v4_pro_remote"],
                health=[{"provider": "deepseek_main", "ok": True, "selected": True}],
                verification=[{"ok": True, "command": ["python", "-m", "unittest"]}],
                committee={"ok": True, "deepseek_ok": True, "error": ""},
                decision={
                    "status": "PASS",
                    "summary": "Verification and committee gates passed.",
                    "verification_ok": True,
                    "deepseek_required": True,
                    "deepseek_ok": True,
                    "committee_ok": True,
                },
                records=records,
            )

        self.assertEqual(state["plan_id"], "test-v1-plan")
        self.assertEqual(state["progress_count"], 1)
        self.assertFalse(state["open_blockers"])
        self.assertIn("Continue v1.0 Autonomous R&D Loop", state["next_action"])

    def test_stop_request_persists_loop_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = PhoenixAutopilot(root, sample_config(), root / "committee_config.json", {})

            state = autopilot.request_stop("User pause")
            self.assertTrue(state["requested_stop"])
            self.assertEqual(state["status"], "stopped")
            self.assertEqual(state["stop_reason"], "User pause")
            self.assertTrue((root / "docs" / "autopilot" / "loop_state.json").exists())

    def test_run_loop_stops_after_blocked_cycle(self):
        class FakeAutopilot(PhoenixAutopilot):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.calls = 0

            def run_cycle(self):
                self.calls += 1
                return {
                    "cycle_id": f"cycle_{self.calls}",
                    "decision": {"status": "BLOCKED", "summary": "Verification failed."},
                    "records": {},
                    "checkpoint": {"status": "SKIPPED"},
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = FakeAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"max_cycles_per_start": 3},
            )

            result = autopilot.run_loop()

        self.assertEqual(autopilot.calls, 1)
        self.assertEqual(result["loop"]["status"], "blocked")
        self.assertEqual(result["loop"]["cycles_completed"], 1)

    def test_run_loop_honors_max_cycles_when_passing(self):
        class FakeAutopilot(PhoenixAutopilot):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.calls = 0

            def run_cycle(self):
                self.calls += 1
                return {
                    "cycle_id": f"cycle_{self.calls}",
                    "decision": {"status": "PASS", "summary": "OK."},
                    "records": {},
                    "checkpoint": {"status": "SKIPPED"},
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = FakeAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"max_cycles_per_start": 2},
            )

            result = autopilot.run_loop()

        self.assertEqual(autopilot.calls, 2)
        self.assertEqual(result["loop"]["status"], "completed")
        self.assertEqual(result["loop"]["cycles_completed"], 2)

    def test_git_checkpoint_rejects_private_config_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"git_checkpoint_paths": ["committee_config.json"]},
            )

            with self.assertRaises(ValueError):
                autopilot._git_checkpoint_paths()

    def test_git_checkpoint_commits_explicit_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            subprocess.run(["git", "config", "user.email", "phoenix@example.test"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Phoenix Test"], cwd=root, check=True)
            (root / "tracked.txt").write_text("checkpoint\n", encoding="utf-8")
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "allow_git_commit": True,
                    "git_checkpoint_paths": ["tracked.txt"],
                    "git_commit_message": "test: checkpoint",
                },
            )

            result = autopilot._git_checkpoint("cycle_1", {"status": "PASS"})
            log = subprocess.run(
                ["git", "log", "-1", "--pretty=%s"], cwd=root, check=True, capture_output=True, text=True
            )

        self.assertEqual(result["status"], "PASS")
        self.assertTrue(result["commit"])
        self.assertEqual(log.stdout.strip(), "test: checkpoint")

    def test_git_checkpoint_preview_reports_changes_without_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            (root / "tracked.txt").write_text("checkpoint\n", encoding="utf-8")
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "allow_git_commit": True,
                    "git_checkpoint_paths": ["tracked.txt"],
                },
            )

            preview = autopilot.preview_git_checkpoint()
            staged = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=root, check=False)

        self.assertEqual(preview["status"], "READY")
        self.assertIn("tracked.txt", preview["paths"])
        self.assertIn("tracked.txt", preview["changed_paths"])
        self.assertEqual(staged.returncode, 0)

    def test_git_checkpoint_preview_rejects_private_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "allow_git_commit": True,
                    "git_checkpoint_paths": ["committee_config.json"],
                },
            )

            preview = autopilot.preview_git_checkpoint()

        self.assertEqual(preview["status"], "ERROR")
        self.assertEqual(preview["rejected_paths"][0]["path"], "committee_config.json")

    def test_run_cycle_survives_record_write_failure(self):
        class RecordFailingAutopilot(PhoenixAutopilot):
            def _ensure_stage_plan(self, stage, target):
                return {}

            def _provider_health(self, selected_models):
                return [{"provider": "local", "ok": True, "selected": True}]

            def _run_verification(self):
                return [{"command": ["python", "-m", "compileall"], "ok": True}]

            def _run_committee_review(self, stage, target, cycle_id, models, health, verification):
                return {
                    "ok": True,
                    "deepseek_ok": False,
                    "dry_run": True,
                    "report_path": "",
                    "models": models,
                    "error": "",
                }

            def _write_records(self, *args, **kwargs):
                raise OSError("disk is full")

            def _git_checkpoint(self, cycle_id, decision):
                return {"status": "SKIPPED", "details": [], "error": ""}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = RecordFailingAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"require_deepseek": False},
            )

            result = autopilot.run_cycle()

        self.assertIn("Autopilot record write failed", result["runtime_errors"][0])
        self.assertEqual(result["decision"]["status"], "BLOCKED")
        self.assertIn("Runtime issues", result["text"])

    def test_review_files_include_configured_self_iteration_files_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "custom.py").write_text("print('phoenix')\n", encoding="utf-8")
            (root / "README.md").write_text("# Phoenix\n", encoding="utf-8")
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"self_iteration_files": ["custom.py"]},
            )

            files = autopilot._review_files("v1.1")

        self.assertEqual(files[0], str(root / "custom.py"))

    def test_patch_loop_writes_manifest_and_waits_for_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            target = root / "app.py"
            target.write_text("print('old')\n", encoding="utf-8")
            diff = (
                "diff --git a/app.py b/app.py\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1,1 +1,1 @@\n"
                "-print('old')\n"
                "+print('new')\n"
            )
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "auto_stage_plan": False,
                    "patch_work_order_files": ["app.py"],
                    "patch_loop_allow_apply": False,
                    "patch_loop_require_approval": True,
                },
            )
            autopilot.create_patch_work_order("Change app.py output.")

            result = autopilot.run_patch_repair_loop(proposal_diff=diff)
            target_text = target.read_text(encoding="utf-8")
            manifest_exists = Path(result["iterations"][0]["artifacts"]["manifest"]["manifest_path"]).exists()
            pipeline_exists = Path(result["iterations"][0]["artifacts"]["pipeline"]["pipeline_path"]).exists()

        self.assertEqual(result["status"], "waiting_for_approval")
        self.assertEqual(target_text, "print('old')\n")
        iteration = result["iterations"][0]
        self.assertTrue(manifest_exists)
        self.assertTrue(pipeline_exists)
        self.assertFalse(iteration["manifest"]["approved"])

    def test_patch_loop_verify_failure_creates_repair_work_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            target = root / "app.py"
            target.write_text("def value():\n    return 1\n", encoding="utf-8")
            diff = (
                "diff --git a/app.py b/app.py\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1,2 +1,2 @@\n"
                "-def value():\n"
                "+def value(:\n"
                "     return 1\n"
            )
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "auto_stage_plan": False,
                    "patch_work_order_files": ["app.py"],
                    "patch_loop_max_iterations": 1,
                    "patch_loop_allow_apply": True,
                    "patch_loop_require_approval": False,
                },
            )
            autopilot.create_patch_work_order("Introduce a controlled compile failure.")

            result = autopilot.run_patch_repair_loop(
                proposal_diff=diff,
                semantic_review=semantic_approval_fixture(
                    autopilot, diff, reason="Test semantic gate approval.", models=["semantic_test_model"]
                ),
            )
            latest = autopilot.patch_plan_store.read_latest_work_order()
            failure_exists = Path(result["iterations"][0]["artifacts"]["verification_failure"]["failure_path"]).exists()
            target_text = target.read_text(encoding="utf-8")
            memory = result.get("research_memory") or {}
            memory_project = memory.get("project_id", "")
            memory_summary = autopilot.research_store.project_summary(memory_project)
            memory_kinds = {item.get("kind") for item in memory.get("records") or []}
            record_payload = json.loads(Path(result["records"]["json_path"]).read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "blocked")
        iteration = result["iterations"][0]
        self.assertEqual(iteration["status"], "repair_work_order_created")
        self.assertFalse(iteration["semantic_review"]["apply_blocked"])
        self.assertEqual(iteration["semantic_review"]["verdict"], "APPROVE")
        self.assertFalse(iteration["verify_result"]["ok"])
        self.assertTrue(failure_exists)
        self.assertEqual(latest["source"], "verification_failure_repair")
        self.assertIn("def value(:", target_text)
        self.assertTrue(memory["enabled"])
        self.assertTrue(memory_project)
        self.assertIn("evidence", memory_kinds)
        self.assertIn("failure", memory_kinds)
        self.assertIn("eval_case", memory_kinds)
        self.assertIn("hypothesis", memory_kinds)
        self.assertIn("decision", memory_kinds)
        self.assertGreaterEqual(memory_summary["counts"]["evidence"], 4)
        self.assertEqual(memory_summary["counts"]["failures"], 1)
        self.assertEqual(memory_summary["counts"]["eval_cases"], 1)
        self.assertIn("research_memory", record_payload)

    def test_patch_loop_research_memory_feeds_generation_and_semantic_review(self):
        class MemoryAwareAutopilot(PhoenixAutopilot):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.generated_task = ""
                self.semantic_task = ""
                self.generated_memory = {}
                self.semantic_memory = {}

            def _generate_patch_loop_diff(self, **kwargs):
                self.generated_memory = kwargs.get("memory_context") or {}
                self.generated_task = self._patch_loop_task(
                    kwargs["work_order"],
                    kwargs["inputs"],
                    kwargs["iteration"],
                    memory_context=self.generated_memory,
                )
                return {
                    "ok": True,
                    "diff": (
                        "diff --git a/app.py b/app.py\n"
                        "--- a/app.py\n"
                        "+++ b/app.py\n"
                        "@@ -1,2 +1,2 @@\n"
                        " def value():\n"
                        "-    return 1\n"
                        "+    return 2\n"
                    ),
                    "dry_run": False,
                    "models": ["memory_model"],
                    "report_path": "",
                    "error": "",
                }

            def _run_patch_semantic_review(self, **kwargs):
                self.semantic_memory = kwargs.get("memory_context") or {}
                self.semantic_task = self._patch_semantic_review_task(
                    kwargs["work_order"],
                    kwargs["inputs"],
                    kwargs["diff_text"],
                    kwargs["manifest"],
                    memory_context=self.semantic_memory,
                )
                return semantic_approval_fixture(
                    self,
                    kwargs["diff_text"],
                    reason="Memory-aware semantic approval.",
                    models=["semantic_memory_model"],
                    work_order=kwargs["work_order"],
                    inputs=kwargs["inputs"],
                    manifest=kwargs["manifest"],
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            (root / "app.py").write_text("def value():\n    return 1\n", encoding="utf-8")
            autopilot = MemoryAwareAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "active_stage": "v2.6",
                    "target_version": "v2.6",
                    "auto_stage_plan": False,
                    "patch_work_order_files": ["app.py"],
                    "patch_loop_allow_apply": True,
                    "patch_loop_require_approval": False,
                    "patch_loop_semantic_review_required": True,
                },
            )
            project = autopilot.research_store.create_project(
                "Phoenix v2.6 Patch Loop Memory",
                "What should guide v2.6 patch loops?",
                tags=["phoenix", "patch-loop", "target:v2.6"],
            )
            evidence = autopilot.research_store.add_evidence(
                project["project_id"],
                "app.py should return 2 after the controlled patch.",
                source_type="note",
            )
            failure = autopilot.research_store.add_failure(
                project["project_id"],
                task="Repair app.py value regression.",
                output="return 999",
                expected="return 2",
                reason="Previous repair returned the wrong value.",
                model="old_model",
            )
            autopilot.research_store.add_eval_case_from_failure(project["project_id"], failure["id"])
            autopilot.research_store.add_hypothesis(
                project["project_id"],
                "Patch loops should prefer the smallest app.py change.",
                evidence_ids=[evidence["id"]],
            )
            autopilot.research_store.add_decision(
                project["project_id"],
                "Use return 2 as the safe target behavior.",
                rationale="The prior bad output was return 999.",
                evidence_ids=[evidence["id"]],
            )
            autopilot.create_patch_work_order("Update app.py value while avoiding prior regression.")

            result = autopilot.run_patch_repair_loop()

        self.assertEqual(result["status"], "verified")
        self.assertGreater(autopilot.generated_memory["hit_count"], 0)
        self.assertGreater(autopilot.semantic_memory["hit_count"], 0)
        self.assertIn("Relevant Research Memory", autopilot.generated_task)
        self.assertIn("Prior failures", autopilot.generated_task)
        self.assertIn("Eval cases", autopilot.semantic_task)
        self.assertIn("return 999", autopilot.generated_task)
        self.assertIn("return 2", autopilot.semantic_task)
        self.assertGreater(result["iterations"][0]["memory_context"]["hit_count"], 0)
        self.assertIn("eval_regression", result["iterations"][0])

    def test_patch_loop_memory_context_dedupes_duplicate_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "active_stage": "v2.8",
                    "target_version": "v2.8",
                    "auto_stage_plan": False,
                    "patch_work_order_files": ["app.py"],
                },
            )
            project = autopilot.research_store.create_project(
                "Phoenix v2.8 Patch Loop Memory",
                "What should guide v2.8 patch loops?",
                tags=["phoenix", "patch-loop", "target:v2.8"],
            )
            for _ in range(2):
                autopilot.research_store.add_failure(
                    project["project_id"],
                    task="Repair app.py value regression.",
                    output="return 999",
                    expected="return 2",
                    reason="Previous repair returned the wrong value.",
                    model="old_model",
                )
            work_order = {
                "work_order_id": "v2.8-memory",
                "requirement": "Repair app.py without returning 999.",
                "objective": "Keep memory lookup concise.",
                "next_action": "Generate patch.",
            }
            inputs = {
                "requirement": "Repair app.py without returning 999.",
                "editable_paths": ["app.py"],
            }

            context = autopilot._patch_loop_memory_context(work_order, inputs, target="v2.8", stage="v2.8")
            prompt = autopilot._format_patch_loop_memory_prompt(context)

        self.assertEqual(context["deduped_count"], 1)
        self.assertEqual(len(context["hits"]["failures"]), 1)
        self.assertEqual(prompt.count("return 999"), 1)
        self.assertIn("Deduped records: 1", prompt)

    def test_patch_loop_eval_regression_flags_repeated_bad_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            target = root / "app.py"
            target.write_text("print('old')\n", encoding="utf-8")
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "active_stage": "v2.6",
                    "target_version": "v2.6",
                    "auto_stage_plan": False,
                    "patch_work_order_files": ["app.py"],
                    "patch_loop_allow_apply": True,
                    "patch_loop_require_approval": False,
                    "patch_loop_semantic_review_required": True,
                    "patch_loop_eval_regression_blocking": False,
                },
            )
            project = autopilot.research_store.create_project(
                "Phoenix v2.6 Patch Loop Memory",
                "What should guide v2.6 patch loops?",
                tags=["phoenix", "patch-loop", "target:v2.6"],
            )
            failure = autopilot.research_store.add_failure(
                project["project_id"],
                task="Update app.py output safely.",
                output="print('unsafe')",
                expected="print('safe')",
                reason="Unsafe output was accepted once.",
                model="old_model",
            )
            autopilot.research_store.add_eval_case_from_failure(project["project_id"], failure["id"])
            autopilot.create_patch_work_order("Update app.py output safely.")
            diff = (
                "diff --git a/app.py b/app.py\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1,1 +1,1 @@\n"
                "-print('old')\n"
                "+print('unsafe')\n"
            )

            result = autopilot.run_patch_repair_loop(
                proposal_diff=diff,
                semantic_review=semantic_approval_fixture(
                    autopilot,
                    diff,
                    reason="Approval is supplied to isolate eval regression.",
                    models=["semantic_test_model"],
                ),
            )

        self.assertEqual(result["status"], "verified")
        eval_result = result["iterations"][0]["eval_regression"]
        self.assertFalse(eval_result["ok"])
        self.assertEqual(eval_result["failed"], 1)
        self.assertIn("bad output appeared again", eval_result["cases"][0]["reason"])
        memory_kinds = {item.get("kind") for item in (result.get("research_memory") or {}).get("records") or []}
        self.assertIn("evidence", memory_kinds)

    def test_patch_loop_auto_repair_attempt_verifies_after_failure(self):
        class SequencedRepairAutopilot(PhoenixAutopilot):
            def __init__(self, *args, repair_diff: str, **kwargs):
                super().__init__(*args, **kwargs)
                self.repair_diff = repair_diff
                self.generated_repairs = 0
                self.semantic_reviews = 0

            def _generate_patch_loop_diff(self, **_kwargs):
                self.generated_repairs += 1
                return {
                    "ok": True,
                    "diff": self.repair_diff,
                    "dry_run": False,
                    "models": ["repair_model"],
                    "report_path": "",
                    "error": "",
                }

            def _run_patch_semantic_review(self, **kwargs):
                self.semantic_reviews += 1
                return semantic_approval_fixture(
                    self,
                    kwargs["diff_text"],
                    reason="Automated test approval.",
                    models=["semantic_model"],
                    work_order=kwargs["work_order"],
                    inputs=kwargs["inputs"],
                    manifest=kwargs["manifest"],
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            target = root / "app.py"
            target.write_text("def value():\n    return 1\n", encoding="utf-8")
            failing_diff = (
                "diff --git a/app.py b/app.py\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1,2 +1,2 @@\n"
                "-def value():\n"
                "+def value(:\n"
                "     return 1\n"
            )
            repair_diff = (
                "diff --git a/app.py b/app.py\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1,2 +1,2 @@\n"
                "-def value(:\n"
                "+def value():\n"
                "     return 1\n"
            )
            autopilot = SequencedRepairAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "auto_stage_plan": False,
                    "patch_work_order_files": ["app.py"],
                    "patch_loop_max_iterations": 2,
                    "patch_loop_allow_apply": True,
                    "patch_loop_require_approval": False,
                    "patch_loop_auto_repair": True,
                    "patch_loop_max_repair_attempts": 1,
                    "patch_loop_semantic_review_required": True,
                },
                repair_diff=repair_diff,
            )
            autopilot.create_patch_work_order("Keep app.py compiling.")

            result = autopilot.run_patch_repair_loop(proposal_diff=failing_diff)
            target_text = target.read_text(encoding="utf-8")

        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["repair_attempts_used"], 1)
        self.assertEqual(result["max_repair_attempts"], 1)
        self.assertTrue(result["auto_repair"])
        self.assertEqual(len(result["iterations"]), 2)
        first, second = result["iterations"]
        self.assertEqual(first["status"], "repair_work_order_created")
        self.assertTrue(first["repair"]["will_retry"])
        self.assertEqual(first["repair"]["next_iteration"], 2)
        self.assertEqual(second["attempt_type"], "repair")
        self.assertEqual(second["repair_attempt"], 1)
        self.assertEqual(second["status"], "verified")
        self.assertEqual(second["work_order_source"], "verification_failure_repair")
        self.assertEqual(target_text, "def value():\n    return 1\n")
        self.assertEqual(autopilot.generated_repairs, 1)
        self.assertEqual(autopilot.semantic_reviews, 2)

    def test_patch_loop_semantic_review_blocks_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            target = root / "app.py"
            target.write_text("print('old')\n", encoding="utf-8")
            diff = (
                "diff --git a/app.py b/app.py\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1,1 +1,1 @@\n"
                "-print('old')\n"
                "+print('new')\n"
            )
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "auto_stage_plan": False,
                    "patch_work_order_files": ["app.py"],
                    "patch_loop_allow_apply": True,
                    "patch_loop_require_approval": False,
                    "patch_loop_semantic_review_required": True,
                },
            )
            autopilot.create_patch_work_order("Change app.py output.")

            result = autopilot.run_patch_repair_loop(
                proposal_diff=diff,
                semantic_review={
                    "ok": False,
                    "verdict": "BLOCK",
                    "reason": "Semantic risk was found.",
                    "models": ["semantic_test_model"],
                },
            )
            target_text = target.read_text(encoding="utf-8")
            review_exists = Path(result["iterations"][0]["artifacts"]["semantic_review"]["review_path"]).exists()

        self.assertEqual(result["status"], "semantic_review_blocked")
        iteration = result["iterations"][0]
        self.assertEqual(iteration["status"], "semantic_review_blocked")
        self.assertTrue(iteration["semantic_review"]["apply_blocked"])
        self.assertIn("evidence_files", iteration["semantic_review"])
        self.assertEqual(iteration["semantic_review"]["reason"], "Semantic risk was found.")
        self.assertEqual(iteration["semantic_review"]["models"], ["semantic_test_model"])
        self.assertEqual(target_text, "print('old')\n")
        self.assertNotIn("apply_result", iteration)
        self.assertTrue(review_exists)


if __name__ == "__main__":
    unittest.main()
