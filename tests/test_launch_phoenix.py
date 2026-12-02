"""Launcher selection, safe reuse and dependency checks; never start a real worker."""

import asyncio
import contextlib
import http.server
import importlib.util
import io
import json
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import launch_phoenix as launcher


class LauncherTests(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parents[1] / ".model_committee_backups/launcher_tests"
        parent.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def sample_pointer(self, **changes):
        sample = {"project_id": "prj_" + "a" * 32, "task_id": "task_" + "b" * 32, **changes}
        path = self.root / ".model_committee_backups/p3_verification/sample.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(sample), encoding="utf-8")
        return sample

    def board_entry(self, **changes):
        data_root = self.root / ".ex03/u"
        database = data_root / "collaboration_data/phoenix.sqlite3"
        database.parent.mkdir(parents=True, exist_ok=True)
        database.touch()
        entry = {"schema": "phoenix_board_entry_v1", "data_root": ".ex03/u", "port": 8786, **changes}
        (self.root / "phoenix_board.json").write_text(json.dumps(entry), encoding="utf-8")
        return data_root

    def test_daily_default_keeps_normal_data_and_workers_instead_of_selecting_the_demo(self):
        self.sample_pointer()
        target = launcher.launch_target(self.root)
        self.assertEqual(target.data_root, self.root)
        self.assertEqual(target.port, 8000)
        self.assertEqual(target.url, "http://127.0.0.1:8000/tasks")
        self.assertEqual(target.mode, "daily")
        self.assertIs(target.workers_enabled, True)

    def test_sample_is_explicit_and_uses_its_saved_selection_without_merging_data(self):
        sample = self.sample_pointer()
        target = launcher.launch_target(self.root, demo=True)
        self.assertEqual(target.data_root, self.root / ".model_committee_backups/p3_preview")
        self.assertEqual(target.port, 8769)
        self.assertIn("project_id=" + sample["project_id"], target.url)
        self.assertIn("task_id=" + sample["task_id"], target.url)
        self.assertFalse((self.root / "collaboration_data").exists())

    def test_configured_default_opens_existing_combined_board_without_creating_normal_data(self):
        data_root = self.board_entry()
        target = launcher.launch_target(self.root, no_workers=True)
        self.assertEqual(target.data_root, data_root)
        self.assertEqual(target.port, 8786)
        self.assertEqual(target.mode, "isolated")
        self.assertEqual(target.url, "http://127.0.0.1:8786/tasks")
        self.assertIs(target.workers_enabled, False)
        self.assertEqual(launcher.launch_target(self.root, port=8790).port, 8790)
        self.assertFalse((self.root / "collaboration_data").exists())

    def test_explicit_data_root_and_demo_bypass_even_an_invalid_default_entry(self):
        (self.root / "phoenix_board.json").write_text("not JSON", encoding="utf-8")
        daily = launcher.launch_target(self.root, data_root=Path("."))
        self.assertEqual(daily.data_root, self.root)
        self.assertEqual(daily.port, 8000)
        self.assertEqual(daily.mode, "daily")
        self.assertEqual(launcher.launch_target(self.root, demo=True).port, 8769)

    def test_explicit_pilot_bypasses_default_board_configuration(self):
        self.board_entry()
        pilot_root = self.root / ".model_committee_backups/p5_preview"
        (pilot_root / "collaboration_data").mkdir(parents=True)
        (pilot_root / "collaboration_data/phoenix.sqlite3").touch()
        (pilot_root / "seed-receipt.json").write_text(json.dumps({
            "schema": "phoenix_p5_preparation_seed_receipt_v1", "adapter_id": "research_integrity_pilot_v1",
            "project_id": "prj_" + "a" * 32, "task_id": "task_" + "b" * 32,
        }), encoding="utf-8")
        target = launcher.launch_target(self.root, pilot=True)
        self.assertEqual(target.data_root, pilot_root)
        self.assertEqual(target.port, 8782)

    def test_invalid_default_entry_never_falls_back_to_an_empty_board(self):
        for changes in (
            {"schema": "other"}, {"port": True}, {"port": 0}, {"port": 65536}, {"port": 8786.0},
            {"data_root": 3}, {"data_root": ""}, {"data_root": "../outside"},
            {"data_root": ".ex03/../u"}, {"data_root": ".ex03\\..\\u"},
            {"data_root": "C:/outside"}, {"data_root": "/outside"},
            {"data_root": ".ex03/u:stream"}, {"data_root": " .ex03/u"},
            {"data_root": "missing"}, {"extra": True},
        ):
            with self.subTest(changes=changes):
                self.board_entry(**changes)
                with self.assertRaisesRegex(ValueError, "Invalid phoenix_board.json"):
                    launcher.launch_target(self.root)
                self.assertFalse((self.root / "collaboration_data").exists())

    def test_linked_or_junction_board_paths_are_rejected(self):
        self.board_entry()
        original_lstat = Path.lstat
        for linked in (self.root / "phoenix_board.json", self.root / ".ex03", self.root / ".ex03/u/collaboration_data/phoenix.sqlite3"):
            def fake_lstat(path, **kwargs):
                info = original_lstat(path, **kwargs)
                if path == linked:
                    return SimpleNamespace(st_mode=info.st_mode, st_nlink=info.st_nlink,
                                           st_size=info.st_size, st_file_attributes=0x400)
                return info

            with self.subTest(linked=linked), patch.object(Path, "lstat", fake_lstat):
                with self.assertRaisesRegex(ValueError, "Invalid phoenix_board.json"):
                    launcher.launch_target(self.root)

    def test_bad_entry_check_stops_before_port_probe_or_app_creation(self):
        (self.root / "phoenix_board.json").write_text("{broken", encoding="utf-8")
        with (
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", side_effect=AssertionError("invalid entry must not probe")),
            patch.object(launcher, "configure_app", side_effect=AssertionError("invalid entry must not construct a store")),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(launcher.main(["--check"], project_root=self.root), 2)
        self.assertIn("no fallback board was selected", output.getvalue())

    def test_configured_default_reuses_current_board_without_reconfiguring_workers(self):
        self.board_entry()
        with (
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=True),
            patch.object(launcher, "existing_instance", return_value=True),
            patch.object(launcher, "configure_app", side_effect=AssertionError("reuse must not restart workers")),
            patch.object(launcher.webbrowser, "open") as browser,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main([], project_root=self.root), 0)
        browser.assert_called_once_with("http://127.0.0.1:8786/tasks")

    def test_malformed_sample_ids_cannot_add_paths_or_commands_to_the_browser_url(self):
        self.sample_pointer(task_id="../api/runs?action=start")
        self.assertEqual(launcher.launch_target(self.root, demo=True).board_path, "/tasks")
        self.assertFalse(launcher.launch_target(self.root, no_workers=True).workers_enabled)
        for port in (0, -1, 65536, True):
            with self.subTest(port=port), self.assertRaises(ValueError):
                launcher.launch_target(self.root, port=port)

    def test_reuse_requires_the_same_project_data_and_mode(self):
        daily = launcher.launch_target(self.root)
        self.assertTrue(launcher.existing_instance(daily, lambda _url: daily.identity))
        self.assertFalse(launcher.existing_instance(daily, lambda _url: {**daily.identity, "data_key": "different"}))
        self.assertFalse(launcher.existing_instance(daily, lambda _url: {"status": "ok", "version": "3.0.0"}))

    def test_existing_p3_preview_can_be_identified_by_its_exact_saved_task_pair_only(self):
        sample = self.sample_pointer()
        target = launcher.launch_target(self.root, demo=True)
        paths = []

        def read(url):
            paths.append(url)
            return sample if "/api/collaboration/tasks/" in url else None

        self.assertTrue(launcher.existing_instance(target, read))
        self.assertEqual(len(paths), 2)
        self.assertTrue(all("/api/" in path for path in paths))
        self.assertFalse(launcher.existing_instance(target, lambda _url: {**sample, "project_id": "another"}))

    def test_check_never_constructs_an_app_or_starts_server_worker_or_desktop(self):
        with (
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=False),
            patch.object(launcher, "configure_app", side_effect=AssertionError("check must not construct a store")),
            patch.object(launcher.subprocess, "run", side_effect=AssertionError("check must not start any process")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main(["--check", "--no-browser"], project_root=self.root), 0)
            self.assertEqual(launcher.main(["--desktop", "--check"], project_root=self.root), 0)
        self.assertFalse((self.root / "collaboration_data").exists())

    def test_occupied_unknown_port_is_reported_without_stopping_or_replacing_its_listener(self):
        with http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as listener:
            port = listener.server_port
            with (
                patch.object(launcher, "missing_requirements", return_value=[]),
                patch.object(launcher, "existing_instance", return_value=False),
                patch.object(
                    launcher, "configure_app", side_effect=AssertionError("occupied port must not start another server")
                ),
                patch.object(launcher.subprocess, "run", side_effect=AssertionError("do not stop the existing owner")),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(launcher.main(["--port", str(port), "--no-browser"], project_root=self.root), 2)
            self.assertIn("No process was stopped", output.getvalue())
            self.assertEqual(listener.socket.getsockname()[1], port)

    def test_second_launch_reuses_the_server_without_reconfiguring_workers(self):
        with (
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=True),
            patch.object(launcher, "existing_instance", return_value=True),
            patch.object(launcher, "configure_app", side_effect=AssertionError("reuse must not restart workers")),
            patch.object(launcher.webbrowser, "open") as browser,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main([], project_root=self.root), 0)
        browser.assert_called_once_with("http://127.0.0.1:8000/tasks")

    def test_no_workers_overrides_inherited_enabled_environment_during_server_lifespan(self):
        variables = {"PHOENIX_CONVERSATION_WORKER": "1", "PHOENIX_ENGINEERING_WORKER": "1"}
        observed = []
        server = types.ModuleType("uvicorn")

        def run(_app, **_options):
            observed.append({name: launcher.os.environ[name] for name in variables})

        server.run = run
        with (
            patch.dict(launcher.os.environ, variables),
            patch.dict(sys.modules, {"uvicorn": server}),
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=False),
            patch.object(launcher, "configure_app", return_value=object()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main(["--no-workers", "--no-browser"], project_root=self.root), 0)
            self.assertEqual({name: launcher.os.environ[name] for name in variables}, variables)
        self.assertEqual(observed, [{name: "0" for name in variables}])

    def test_default_workers_are_enabled_and_prior_environment_is_restored_after_server_failure(self):
        variables = {"PHOENIX_CONVERSATION_WORKER": "0", "PHOENIX_ENGINEERING_WORKER": "0"}
        server = types.ModuleType("uvicorn")

        def run(_app, **_options):
            self.assertTrue(all(launcher.os.environ[name] == "1" for name in variables))
            raise RuntimeError("Fixture server failed before serving requests.")

        server.run = run
        with (
            patch.dict(launcher.os.environ, variables),
            patch.dict(sys.modules, {"uvicorn": server}),
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=False),
            patch.object(launcher, "configure_app", return_value=object()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(RuntimeError):
                launcher.main(["--no-browser"], project_root=self.root)
            self.assertEqual({name: launcher.os.environ[name] for name in variables}, variables)

    def test_non_loopback_json_probe_never_sends_a_request_or_server_credential(self):
        with patch.object(
            launcher.urllib.request, "build_opener", side_effect=AssertionError("non-local probe forbidden")
        ):
            self.assertIsNone(launcher.read_local_json("https://example.invalid/api/collaboration/tasks/task_x"))
            self.assertIsNone(launcher.read_local_json("http://secret@127.0.0.1:8000/api/health"))

    def test_identity_probe_does_not_forward_a_key_or_follow_redirects(self):
        requests = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                self.send_response(302)
                self.send_header("Location", "/must-not-follow")
                self.end_headers()

            def log_message(self, *_args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict(launcher.os.environ, {"PHOENIX_API_KEY": "fixture-only-key"}):
                self.assertIsNone(
                    launcher.read_local_json(f"http://127.0.0.1:{server.server_port}/api/launcher/status")
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertEqual(requests, [("/api/launcher/status", None)])

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_app_configuration_preserves_worker_default_and_supports_explicit_no_workers(self):
        class FakeApp:
            def __init__(self):
                self.state = SimpleNamespace()
                self.dependency_overrides = {}
                self.handlers = []

            def middleware(self, _kind):
                def register(handler):
                    self.handlers.append(handler)
                    return handler

                return register

        for disabled in (False, True):
            app = FakeApp()
            module = types.ModuleType("web.api.app")
            module.app = app
            target = launcher.launch_target(self.root, no_workers=disabled)
            with patch.dict(sys.modules, {"web.api.app": module}):
                self.assertIs(launcher.configure_app(target), app)
            self.assertIs(app.state.conversation_worker_enabled, not disabled)
            self.assertIs(app.state.engineering_worker_enabled, not disabled)
            self.assertEqual(app.state.conversation_data_root, self.root)
            response = asyncio.run(
                app.handlers[0](SimpleNamespace(method="GET", url=SimpleNamespace(path="/api/launcher/status")), None)
            )
            self.assertEqual(json.loads(response.body), target.identity)
        self.assertFalse((self.root / "collaboration_data").exists())

    def test_start_batch_has_one_dispatcher_and_never_kills_a_port_owner(self):
        body = (Path(__file__).resolve().parents[1] / "start_phoenix.bat").read_text(encoding="utf-8")
        self.assertIn("scripts\\launch_phoenix.py", body)
        self.assertNotIn("taskkill", body.casefold())
        self.assertNotIn("netstat", body.casefold())

    def test_studio_flag_opens_studio_while_preserving_instance_reuse_identity(self):
        data_root = self.board_entry()
        normal = launcher.launch_target(self.root)
        studio = launcher.launch_target(self.root, studio=True)
        self.assertEqual(studio.data_root, data_root)
        self.assertEqual(studio.url, "http://127.0.0.1:8786/studio")
        self.assertEqual(studio.identity, normal.identity)

    def test_restart_if_stale_restarts_only_when_verified_instance_is_stale(self):
        self.board_entry()
        fake_uvicorn = types.ModuleType("uvicorn")
        fake_uvicorn.run = lambda *_args, **_kwargs: None
        # 1) Fresh instance -> reuses without stopping
        with (
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=True),
            patch.object(launcher, "existing_instance", return_value=True),
            patch.object(launcher, "instance_is_stale", return_value=False),
            patch.object(launcher, "stop_verified_instance", side_effect=AssertionError("fresh instance must not stop")),
            patch.object(launcher.webbrowser, "open") as browser,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main(["--studio", "--restart-if-stale"], project_root=self.root), 0)
        browser.assert_called_once_with("http://127.0.0.1:8786/studio")

        # 2) Stale instance -> stops verified instance & launches fresh app
        with (
            patch.object(launcher, "missing_requirements", return_value=[]),
            patch.object(launcher, "port_in_use", return_value=True),
            patch.object(launcher, "existing_instance", return_value=True),
            patch.object(launcher, "instance_is_stale", return_value=True),
            patch.object(launcher, "stop_verified_instance", return_value=True) as stopper,
            patch.object(launcher, "configure_app", return_value=object()) as cfg,
            patch.dict(sys.modules, {"uvicorn": fake_uvicorn}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main(["--studio", "--restart-if-stale", "--no-browser"], project_root=self.root), 0)
        stopper.assert_called_once()
        cfg.assert_called_once()

    def test_runtime_fingerprint_is_frozen_at_boot_so_disk_edits_trigger_stale(self):
        assets_dir = self.root / "web/frontend/dist/assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        index_html = self.root / "web/frontend/dist/index.html"
        index_html.write_text("<html>v1</html>", encoding="utf-8")
        studio_js = assets_dir / "StudioView-old111.js"
        studio_js.write_text("console.log('v1');", encoding="utf-8")

        fp_before = launcher.compute_code_fingerprint(self.root)
        target = launcher.launch_target(self.root, studio=True, port=8791)
        # Running server reports its boot-time fingerprint (not live disk fingerprint)
        self.assertFalse(
            launcher.instance_is_stale(
                target,
                read_json=lambda _url: {"pid": 99999, "code_fingerprint": fp_before},
            )
        )
        # After a Vite rebuild changes the StudioView chunk, instance_is_stale MUST return True
        studio_js.unlink()
        (assets_dir / "StudioView-new222.js").write_text("console.log('v2-larger');", encoding="utf-8")
        self.assertTrue(
            launcher.instance_is_stale(
                target,
                read_json=lambda _url: {"pid": 99999, "code_fingerprint": fp_before},
            )
        )


if __name__ == "__main__":
    unittest.main()
