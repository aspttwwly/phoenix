"""Real local Python process-tree fixtures; no provider, CLI account or model is contacted."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_engineering_store as store_fixtures

from collaboration.worker import ConversationWorker
from collaboration.worker_runtime import process_identity
from runners.base import RunnerRequest, RunnerResult
from runners.process import run_process

SOURCE_ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows Job Object ownership fixtures")
class WindowsProcessTreeTests(unittest.TestCase):
    def setUp(self):
        parent = SOURCE_ROOT / ".model_committee_backups" / "p3_process_tree_tests"
        parent.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.events = []

    def request(self, **changes):
        values = {
            "run_id": "fixture_run",
            "task_id": "fixture_task",
            "session_id": "fixture_session",
            "role": "reviewer",
            "profile": {},
            "native_session_id": None,
            "prompt": "Local fixture only",
            "messages": [],
            "work_dir": self.root / "work",
            "timeout_seconds": 5,
        }
        values.update(changes)
        return RunnerRequest(**values)

    def execute(self, script, emit=None, consume=None, **changes):
        return run_process(
            [sys.executable, "-B", "-u", "-c", script],
            os.environ.copy(),
            self.request(**changes),
            "fixture",
            consume or (lambda _line: True),
            emit or self.events.append,
            lambda: False,
        )

    def wait_stopped(self, pid, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if process_identity(pid).get("start_token") is None:
                return
            time.sleep(0.02)
        self.fail(f"Fixture process {pid} was still alive after tree termination.")

    def test_owner_and_job_are_persisted_before_any_child_code_can_execute(self):
        marker = self.root / "first_instruction.txt"
        persisted = self.root / "events.jsonl"

        def emit(event):
            if event["type"] == "process_started":
                self.assertFalse(marker.exists(), "Native code ran before durable Job Object ownership.")
                self.assertTrue(event["assignment_before_resume"])
                self.assertEqual(event["tree_control"], "windows_job_kill_on_close_v1")
                self.assertTrue(event["tree_owner"]["process_created_at"].isdigit())
                self.assertTrue(event["process_created_at"].isdigit())
            self.events.append(event)
            with persisted.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

        result = self.execute(
            f"from pathlib import Path; Path({str(marker)!r}).write_text('ran'); print('done',flush=True)", emit=emit
        )
        self.assertEqual(result["status"], "exited", result)
        self.assertTrue(marker.exists())
        saved = [json.loads(line) for line in persisted.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(saved[0]["type"], "process_started")
        self.assertEqual(saved[-1]["type"], "process_tree.stopped")
        self.assertIs(saved[-1]["tree_stopped"], True)
        self.assertGreater(saved[-1]["stdout_bytes"], 0)
        self.assertEqual(saved[-1]["stderr_bytes"], 0)

    def test_a_failed_persistence_callback_never_resumes_the_native_program(self):
        marker = self.root / "must_not_execute.txt"

        def emit(event):
            self.events.append(event)
            if event["type"] == "process_started":
                raise OSError("Fixture durable event sink is unavailable.")

        with self.assertRaises(OSError):
            self.execute(f"from pathlib import Path; Path({str(marker)!r}).write_text('unsafe')", emit=emit)
        self.assertFalse(marker.exists())
        self.assertEqual(self.events[-1]["type"], "process_tree.stopped")
        self.assertIs(self.events[-1]["tree_stopped"], True)
        self.wait_stopped(self.events[0]["pid"])

    def test_unowned_suspended_program_is_killed_without_being_resumed(self):
        marker = self.root / "unowned_must_not_execute.txt"

        class UnownedTree:
            owned = False

            def __init__(self, process):
                self.process = process

            def stop(self):
                self.process.kill()
                self.process.wait(timeout=3)
                return False

            def empty(self):
                return False

            def close(self):
                pass

        with patch("runners.process.ProcessTree", UnownedTree):
            result = self.execute(f"from pathlib import Path; Path({str(marker)!r}).write_text('unsafe')")
        self.assertEqual(result["status"], "dispatch_unknown")
        self.assertFalse(marker.exists())
        self.assertIs(self.events[-1]["tree_stopped"], False)

    def test_parent_exit_does_not_leave_a_live_grandchild_behind(self):
        ready = self.root / "grandchild.ready"
        descendant = f"from pathlib import Path; import os,time; Path({str(ready)!r}).write_text(str(os.getpid())); time.sleep(30)"
        parent = (
            "import subprocess,sys,json,time,os; from pathlib import Path; "
            f"p=subprocess.Popen([sys.executable,'-B','-c',{descendant!r}],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
            f"ready=Path({str(ready)!r}); "
            "\nwhile not ready.exists(): time.sleep(.01)\n"
            "print(json.dumps({'grandchild':p.pid}),flush=True); os._exit(0)"
        )
        grandchildren = []
        result = self.execute(parent, consume=lambda line: grandchildren.append(json.loads(line)["grandchild"]) or True)
        self.assertEqual(result["status"], "exited", result)
        self.assertTrue(ready.exists())
        self.assertEqual(len(grandchildren), 1)
        self.wait_stopped(grandchildren[0])
        self.assertIs(self.events[-1]["tree_stopped"], True)

    def test_hard_owner_exit_closes_job_and_kills_native_parent_and_grandchild(self):
        events_path = self.root / "hard_exit.events.jsonl"
        ready = self.root / "hard_exit.grandchild.ready"
        descendant = f"from pathlib import Path; import os,time; Path({str(ready)!r}).write_text(str(os.getpid())); time.sleep(30)"
        parent = (
            "import subprocess,sys,json,time,os; from pathlib import Path; "
            f"p=subprocess.Popen([sys.executable,'-B','-c',{descendant!r}],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
            f"ready=Path({str(ready)!r}); "
            "\nwhile not ready.exists(): time.sleep(.01)\n"
            "print(json.dumps({'grandchild':p.pid}),flush=True); time.sleep(30)"
        )
        helper = "\n".join(
            [
                "import os,sys,json",
                "from pathlib import Path",
                f"sys.path.insert(0,{str(SOURCE_ROOT)!r})",
                "from runners.process import run_process",
                "from runners.base import RunnerRequest",
                f"events_path=Path({str(events_path)!r})",
                "def emit(event):",
                "    with events_path.open('a',encoding='utf-8') as stream:",
                "        stream.write(json.dumps(event)+'\\n'); stream.flush(); os.fsync(stream.fileno())",
                "def consume(line):",
                "    emit({'type':'fixture.grandchild_ready',**json.loads(line)})",
                "    os._exit(77)",
                f"request=RunnerRequest('run','task','session','reviewer',{{}},None,'fixture',[],Path({str(self.root / 'owner_work')!r}),timeout_seconds=10)",
                f"run_process([sys.executable,'-B','-u','-c',{parent!r}],os.environ.copy(),request,'fixture',consume,emit,lambda:False)",
            ]
        )
        owner = subprocess.Popen(
            [sys.executable, "-B", "-u", "-c", helper],
            cwd=SOURCE_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            stdout, stderr = owner.communicate(timeout=15)
            self.assertEqual(owner.returncode, 77, (stdout, stderr))
        finally:
            if owner.poll() is None:
                owner.kill()
                owner.wait(timeout=5)
        saved = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
        started = next(event for event in saved if event["type"] == "process_started")
        descendant_pid = next(event["grandchild"] for event in saved if event["type"] == "fixture.grandchild_ready")
        self.assertEqual(started["tree_owner"]["pid"], owner.pid)
        self.assertTrue(started["assignment_before_resume"])
        self.assertEqual(started["tree_control"], "windows_job_kill_on_close_v1")
        self.assertFalse(
            any(event["type"] == "process_tree.stopped" for event in saved), "Hard exit must bypass Python cleanup."
        )
        self.wait_stopped(started["pid"])
        self.wait_stopped(descendant_pid)
        self.assertTrue(ready.exists())

    def test_real_p2_worker_persists_tree_proof_without_masking_process_identity(self):
        fixture = store_fixtures.EngineeringStoreTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        store, profile = fixture.store, {**fixture.profile(), "enabled": True}
        task_id = fixture.task["task_id"]
        session = store.create_agent_session(
            task_id,
            "reviewer",
            fixture.profile(),
            expected_version=store.get_task(task_id)["version"],
            **fixture.write(),
        )["data"]["session"]
        child = store.enqueue_message(
            task_id,
            session["session_id"],
            "Local process proof fixture.",
            expected_version=store.get_task(task_id)["version"],
            **fixture.write(),
        )["data"]["job"]

        class FixtureRunner:
            def run(self, request, emit, cancelled):
                lines = []
                result = run_process(
                    [sys.executable, "-B", "-u", "-c", "print('fixture-only',flush=True)"],
                    os.environ.copy(),
                    request,
                    "fixture",
                    lambda line: lines.append(line) or True,
                    emit,
                    cancelled,
                )
                return RunnerResult(
                    "completed" if result["status"] == "exited" else "failed",
                    text="\n".join(lines),
                    actual_model=profile["model"],
                    provider=profile["provider"],
                    exit_code=result.get("exit_code"),
                )

        worker = ConversationWorker(
            store, SOURCE_ROOT, runner_factory=lambda *_args: FixtureRunner(), profile_loader=lambda _root: [profile]
        )
        self.assertTrue(worker.run_once())
        with store._connection() as connection:
            events = [
                json.loads(row[0])
                for row in connection.execute(
                    "SELECT event_json FROM conversation_runner_events WHERE job_id=?", (child["job_id"],)
                )
            ]
        started = next(event for event in events if event["type"] == "process_started")
        stopped = next(event for event in events if event["type"] == "process_tree.stopped")
        self.assertTrue(started["process_created_at"].isdigit())
        self.assertTrue(started["tree_owner"]["process_created_at"].isdigit())
        self.assertTrue(started["assignment_before_resume"])
        self.assertIs(stopped["tree_stopped"], True)
        self.assertEqual(stopped["tree_owner"], started["tree_owner"])


if __name__ == "__main__":
    unittest.main()
