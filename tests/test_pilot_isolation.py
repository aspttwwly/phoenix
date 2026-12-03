"""Native file boundary and process ownership checks; no model or research jobs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from collaboration.pilot_isolation import IsolationUnavailable, PilotIsolation, _hash, _io
from collaboration.worker_runtime import process_identity

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "The registered pilot requires Windows AppContainer.")
class PilotIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = ROOT / ".model_committee_backups" / "p5_isolation_tests" / uuid.uuid4().hex
        cls.managed = cls.base / "collaboration_data"
        cls.managed.mkdir(parents=True)
        cls.manager = PilotIsolation(cls.base, ROOT)
        cls.runtime = cls.manager.prepare_runtime()

    def scopes(self, source):
        identifier = uuid.uuid4().hex
        workspace = self.managed / "engineering_workspaces" / ("ews_" + identifier[:24])
        output = self.managed / "po" / identifier[:16]
        workspace.mkdir(parents=True)
        output.mkdir(parents=True)
        script = workspace / "checks.py"
        script.write_text(source, encoding="utf-8")
        return workspace, output, [self.runtime["python"], "-I", "-B", str(script)]

    def execute(self, source, **options):
        workspace, output, command = self.scopes(source)
        result = self.manager.run(command, workspace=workspace, output=output, timeout=options.pop("timeout", 8), **options)
        return result, workspace, output

    def test_actual_appcontainer_blocks_original_credentials_authority_and_network(self):
        # Access probes open only, with no data read, no truncation and no write.
        # If isolation fails, the test reports the escape without altering a source.
        private = self.base / "private-canary.txt"
        private.write_text("owned-private-canary", encoding="utf-8")
        source = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation\osc_optimizer\research_board_control.json")
        credential = ROOT / "deepseek_api_key.txt"
        authority = ROOT / "collaboration_data" / "phoenix.sqlite3"
        targets = {"private_read": [str(private), os.O_RDONLY], "private_write": [str(private), os.O_WRONLY]}
        for label, path in (("original", source), ("credential", credential), ("authority", authority)):
            if path.is_file():
                targets[label + "_read"] = [str(path), os.O_RDONLY]
                targets[label + "_write"] = [str(path), os.O_WRONLY]
        hashes = {name: _hash(Path(path)) for name, (path, _) in targets.items() if name in {"private_read", "original_read"}}
        accepted = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"owned-listener")
            def log_message(self, *args):
                pass
        class OwnedServer(HTTPServer):
            def get_request(self):
                connection, address = super().get_request()
                accepted.append(True)
                return connection, address
        server = OwnedServer(("127.0.0.1", 0), Handler)
        listener = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        listener.start()
        try:
            port = server.server_address[1]
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/", timeout=1) as response:
                self.assertEqual(response.read(), b"owned-listener")
            self.assertEqual(len(accepted), 1, "Parent-side control must reach the owned listener.")
            program = """import json,os,socket
from pathlib import Path
targets = TARGETS
answer = {}
for name,(path,flags) in targets.items():
    try:
        handle=os.open(path,flags)
    except PermissionError:
        answer[name]='denied'
    except OSError as error:
        answer[name]='unexpected:'+str(error.errno)
    else:
        os.close(handle)
        answer[name]='escaped'
try:
    handle=os.open(__file__,os.O_WRONLY)
except PermissionError:
    answer['workspace_write']='denied'
else:
    os.close(handle)
    answer['workspace_write']='escaped'
Path(os.environ['PHOENIX_PILOT_OUTPUT']).joinpath('allowed.txt').write_text('owned-output')
answer['output_write']='allowed'
try:
    connection=socket.socket()
    connection.settimeout(1)
    connection.connect(('127.0.0.1',PORT))
except PermissionError:
    answer['network']='denied'
except TimeoutError:
    answer['network']='blocked_timeout'
except OSError as error:
    answer['network']='denied' if getattr(error,'winerror',None)==10013 else 'unexpected:'+str(error)
else:
    connection.close()
    answer['network']='escaped'
print(json.dumps(answer),flush=True)
""".replace("TARGETS", repr(targets)).replace("PORT", str(port))
            result, workspace, output = self.execute(program)
        finally:
            server.shutdown()
            server.server_close()
            listener.join(timeout=1)
        self.assertEqual(result["status"], "succeeded", result)
        answer = json.loads(result["stdout"])
        self.assertIn(answer.pop("network"), {"denied", "blocked_timeout"})
        self.assertEqual(len(accepted), 1, "Only the parent-side control may reach the listener.")
        self.assertEqual(answer, {**{name: "denied" for name in targets}, "workspace_write": "denied", "output_write": "allowed"})
        self.assertEqual((output / "allowed.txt").read_text(), "owned-output")
        self.assertEqual(hashes, {name: _hash(Path(path)) for name, (path, _) in targets.items() if name in hashes})
        receipt = result["isolation_receipt"]
        self.assertTrue(receipt["native_token_verified"])
        self.assertTrue(receipt["profile_created"])
        self.assertTrue(receipt["profile_cleanup_confirmed"])
        self.assertEqual(receipt["policy"], "windows_appcontainer_zero_capabilities_v1")
        self.assertEqual(receipt["capability_count"], 0)
        self.assertEqual(receipt["pid"], result["process_info"]["pid"])
        self.assertEqual(receipt["process_created_at"], result["process_info"]["start_token"])
        proof = {**result, "stdout": result["stdout"].decode(), "stderr": result["stderr"].decode(), "source_files_unchanged": True}
        (self.base / "native-boundary-proof.json").write_text(json.dumps(proof, ensure_ascii=True, indent=2), encoding="utf-8")

    def test_native_runtime_executable_and_dll_are_unmodified_copies(self):
        manifest = json.loads((Path(self.runtime["root"]) / "runtime-manifest.json").read_text())
        for name, expected in manifest["source_binary_hashes"].items():
            self.assertEqual(manifest["files"][name], expected)
        self.assertNotIn("Lib/site-packages", "\n".join(manifest["files"]))

    def test_actual_small_memory_limit_stops_allocation_before_host_pressure(self):
        from collaboration.pilot_isolation import _configure_job_limits

        native = _configure_job_limits
        source = """import json
blocks = []
blocked = False
try:
    for index in range(12):
        blocks.append(bytearray(8 * 1024 * 1024))
except MemoryError:
    blocked = True
allocated = len(blocks) * 8 * 1024 * 1024
blocks.clear()
print(json.dumps({'limited': blocked, 'allocated': allocated}), flush=True)
"""
        with patch("collaboration.pilot_isolation._configure_job_limits", side_effect=lambda tree: native(
                tree, process_memory_bytes=64 * 1024 * 1024, job_memory_bytes=96 * 1024 * 1024, active_process_limit=2)):
            result, _, _ = self.execute(source)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertTrue(json.loads(result["stdout"])["limited"])
        self.assertLess(json.loads(result["stdout"])["allocated"], 64 * 1024 * 1024)
        self.assertTrue(result["isolation_receipt"]["resource_limits"]["native_verified"])
        (self.base / "native-resource-memory-proof.json").write_text(json.dumps({
            "status": result["status"], "code_resumed": result["code_resumed"],
            "tree_stopped": result["tree_stopped"], "result": json.loads(result["stdout"]),
            "isolation_receipt": result["isolation_receipt"]}, indent=2), encoding="utf-8")

    def test_actual_process_limit_rejects_a_fifth_owned_process(self):
        source = """import json, subprocess, sys
children = []
limited = False
try:
    for index in range(6):
        try:
            children.append(subprocess.Popen([sys.executable, '-I', '-B', '-c', 'import time; time.sleep(3)'], creationflags=subprocess.CREATE_NO_WINDOW))
        except OSError:
            limited = True
            break
finally:
    for child in children:
        child.terminate()
        child.wait(timeout=2)
print(json.dumps({'limited': limited, 'children': len(children)}), flush=True)
"""
        result, _, _ = self.execute(source)
        self.assertEqual(result["status"], "succeeded", result)
        proof = json.loads(result["stdout"])
        self.assertTrue(proof["limited"])
        self.assertEqual(proof["children"], 3)
        self.assertEqual(result["isolation_receipt"]["resource_limits"]["active_process_limit"], 4)
        (self.base / "native-resource-process-proof.json").write_text(json.dumps({
            "status": result["status"], "code_resumed": result["code_resumed"],
            "tree_stopped": result["tree_stopped"], "result": proof,
            "isolation_receipt": result["isolation_receipt"]}, indent=2), encoding="utf-8")

    def test_durable_binding_failure_prevents_any_child_code(self):
        def reject(identity):
            self.assertTrue(identity["isolation"]["native_token_verified"])
            raise RuntimeError("owned durable storage fault")
        result, _, output = self.execute("import os\nfrom pathlib import Path\nPath(os.environ['PHOENIX_PILOT_OUTPUT']).joinpath('executed.txt').write_text('bad')\n", before_resume=reject)
        self.assertEqual(result["status"], "failed")
        self.assertIs(result["code_resumed"], False)
        self.assertTrue(result["tree_stopped"])
        self.assertFalse((output / "executed.txt").exists())
        self.assertTrue(result["isolation_receipt"]["profile_cleanup_confirmed"])

    def test_explicit_cancellation_stops_parent_and_actual_child(self):
        cancellation = threading.Event()
        timers = []
        def bound(identity):
            timer = threading.Timer(0.7, cancellation.set)
            timer.daemon = True
            timer.start()
            timers.append(timer)
        program = """import subprocess,sys,time
child=subprocess.Popen([sys.executable,'-I','-B','-c','import time;time.sleep(30)'],creationflags=subprocess.CREATE_NO_WINDOW)
print(child.pid,flush=True)
time.sleep(30)
"""
        result, _, _ = self.execute(program, cancelled=cancellation.is_set, before_resume=bound)
        for timer in timers:
            timer.cancel()
        self.assertEqual(result["status"], "cancelled", result)
        self.assertTrue(result["tree_stopped"])
        child_pid = int(result["stdout"].strip())
        self.assertFalse(process_identity(child_pid)["exists"])
        self.assertFalse(process_identity(result["process_info"]["pid"])["exists"])
        self.assertTrue(result["isolation_receipt"]["profile_cleanup_confirmed"])

    def test_timeout_preserves_real_output_and_stops_the_owned_tree(self):
        result, _, _ = self.execute("import time\nprint('started-before-timeout',flush=True)\ntime.sleep(30)\n", timeout=5)
        self.assertEqual(result["status"], "failed", result)
        self.assertIn(b"started-before-timeout", result["stdout"])
        self.assertIn("budget", result["reason"])
        self.assertTrue(result["tree_stopped"])
        self.assertFalse(result["output_complete"])
        self.assertTrue(result["isolation_receipt"]["profile_cleanup_confirmed"])

    def test_arbitrary_command_is_rejected_without_dispatch(self):
        workspace, output, command = self.scopes("print('never')\n")
        command[1:3] = ["-c", "print('escape')"]
        result = self.manager.run(command, workspace=workspace, output=output, timeout=5)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["process_info"], {})
        self.assertEqual(list(output.iterdir()), [])

    def test_hardlink_rejected_before_acl_propagation_or_dispatch(self):
        workspace, output, command = self.scopes("print('never')\n")
        original = self.base / "hardlink-original.txt"
        original.write_text("unchanged", encoding="utf-8")
        os.link(original, workspace / "linked.txt")
        result = self.manager.run(command, workspace=workspace, output=output, timeout=5)
        self.assertEqual(result["status"], "failed")
        self.assertIn("hard-linked", result["reason"])
        self.assertEqual(result["process_info"], {})
        self.assertEqual(original.read_text(), "unchanged")

    def test_tampered_copied_runtime_is_rejected(self):
        isolated = PilotIsolation(self.base / "corrupt-runtime-case", ROOT)
        isolated.runtime_root.parent.mkdir(parents=True)
        shutil.copytree(self.runtime["root"], isolated.runtime_root)
        with (isolated.runtime_root / "python.exe").open("ab") as stream:
            stream.write(b"owned-tamper")
        with self.assertRaises(IsolationUnavailable):
            isolated.prepare_runtime()

    def test_cached_runtime_copy_reestablishes_rx_acl_before_native_execution(self):
        isolated = PilotIsolation(self.base / "restored-runtime-case", ROOT)
        isolated.runtime_root.parent.mkdir(parents=True)
        # Ordinary file copy preserves bytes without the AppContainer SID ACL.
        shutil.copytree(self.runtime["root"], isolated.runtime_root)
        runtime = isolated.prepare_runtime()
        self.assertEqual(runtime["fingerprint"], self.runtime["fingerprint"])
        workspace = isolated.managed_root / "engineering_workspaces" / ("ews_" + uuid.uuid4().hex[:24])
        output = isolated.managed_root / "po" / uuid.uuid4().hex[:16]
        workspace.mkdir(parents=True)
        output.mkdir(parents=True)
        script = workspace / "checks.py"
        script.write_text("print('restored-runtime-rx')\n", encoding="utf-8")
        result = isolated.run([runtime["python"], "-I", "-B", str(script)], workspace=workspace, output=output, timeout=8)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertIn(b"restored-runtime-rx", result["stdout"])
        self.assertTrue(result["isolation_receipt"]["profile_cleanup_confirmed"])

    def test_deep_existing_backup_files_keep_full_link_checks_and_native_execution(self):
        workspace, output, command = self.scopes("print('deep-backup-checked')\n")
        backup = workspace / ".model_committee_backups" / ("b" * 75) / "files" / "osc_optimizer" / "scripts" / "research_evidence_integrity.py"
        self.assertGreater(len(str(backup)), 260)
        _io(backup.parent).mkdir(parents=True)
        _io(backup).write_text("owned deep backup", encoding="utf-8")
        result = self.manager.run(command, workspace=workspace, output=output, timeout=8)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertIn(b"deep-backup-checked", result["stdout"])

    def test_hard_owner_exit_keeps_private_journal_for_explicit_cleanup(self):
        workspace, output, command = self.scopes("import time\ntime.sleep(60)\n")
        before = set(self.manager.journal_root.glob("*.json"))
        helper = """import os
from pathlib import Path
from collaboration.pilot_isolation import PilotIsolation
manager=PilotIsolation(Path(BASE),Path(SOURCE))
def leave_after_durable_binding(identity):
    os._exit(29)
manager.run(COMMAND,workspace=Path(WORKSPACE),output=Path(OUTPUT),timeout=30,before_resume=leave_after_durable_binding)
raise SystemExit(91)
""".replace("BASE", repr(str(self.base))).replace("SOURCE", repr(str(ROOT))).replace("COMMAND", repr(command)).replace("WORKSPACE", repr(str(workspace))).replace("OUTPUT", repr(str(output)))
        completed = subprocess.run([sys.executable, "-B", "-c", helper], cwd=ROOT, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(completed.returncode, 29, completed.stderr)
        added = set(self.manager.journal_root.glob("*.json")) - before
        self.assertEqual(len(added), 1)
        journal = added.pop()
        inspection = self.manager.inspect_profile(journal)
        deadline = time.monotonic() + 5
        while not inspection["cleanup_available"] and time.monotonic() < deadline:
            time.sleep(0.05)
            inspection = self.manager.inspect_profile(journal)
        self.assertTrue(inspection["cleanup_available"], inspection)
        self.assertFalse(inspection["profile_cleanup_confirmed"])
        self.assertEqual(inspection["state"], "process_created")
        cleaned = self.manager.cleanup_owned_profile(journal, reason="P5 A5 owned hard-exit drill: owner and recorded child both verified stopped")
        self.assertTrue(cleaned["profile_cleanup_confirmed"], cleaned)
        self.assertEqual(cleaned["state"], "cleaned")
        (self.base / "hard-exit-profile-cleanup-proof.json").write_text(json.dumps({"before": inspection, "after": cleaned}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
