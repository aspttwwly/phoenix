"""Reject self-certified cached runtimes; all inputs are owned D-drive copies."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from collaboration.pilot_isolation import (
    IsolationUnavailable,
    PilotIsolation,
    trusted_runtime_fingerprint,
    trusted_runtime_manifest,
)

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "The registered pilot uses the Windows Python runtime.")
class RuntimeAnchorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = ROOT / ".model_committee_backups" / "night_runtime_anchor" / uuid.uuid4().hex[:10]
        cls.manager = PilotIsolation(cls.base / "trusted", ROOT)
        cls.runtime = cls.manager.prepare_runtime()

    def copy(self):
        manager = PilotIsolation(self.base / uuid.uuid4().hex[:8], ROOT)
        manager.runtime_root.parent.mkdir(parents=True)
        shutil.copytree(self.runtime["root"], manager.runtime_root)
        path = manager.runtime_root / "runtime-manifest.json"
        return manager, path, json.loads(path.read_text(encoding="utf-8"))

    def test_foreign_version_or_origins_cannot_self_certify_a_cached_runtime(self):
        for field, value in (("python_version", "foreign-runtime"), ("source_binary_hashes", {"python.exe": "0" * 64})):
            with self.subTest(field=field):
                manager, path, manifest = self.copy()
                manifest[field] = value
                path.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(IsolationUnavailable, "complete trusted host"):
                    manager.prepare_runtime()

    def test_changed_stdlib_and_rewritten_manifest_are_not_trusted_inputs(self):
        manager, path, manifest = self.copy()
        relative = "Lib/json/__init__.py"
        module = manager.runtime_root / relative
        module.write_bytes(module.read_bytes() + b"\n# owned cache tamper\n")
        manifest["files"][relative] = hashlib.sha256(module.read_bytes()).hexdigest()
        path.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(IsolationUnavailable, "complete trusted host"):
            manager.prepare_runtime()

    def test_missing_or_extra_files_cannot_be_blessed_by_a_new_manifest(self):
        for extra in (False, True):
            with self.subTest(extra=extra):
                manager, path, manifest = self.copy()
                relative = "Lib/json/__init__.py"
                if extra:
                    relative = "Lib/owned_unregistered.py"
                    content = b"# inert owned extra input\n"
                    (manager.runtime_root / relative).write_bytes(content)
                    manifest["files"][relative] = hashlib.sha256(content).hexdigest()
                else:
                    (manager.runtime_root / relative).unlink()
                    manifest["files"].pop(relative)
                path.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(IsolationUnavailable, "complete trusted host"):
                    manager.prepare_runtime()

    def test_normal_cached_runtime_matches_the_independent_trusted_fingerprint(self):
        manager, _, _ = self.copy()
        cached = manager.prepare_runtime()
        self.assertEqual(cached["fingerprint"], trusted_runtime_fingerprint())
        self.assertEqual(json.loads((manager.runtime_root / "runtime-manifest.json").read_text()), trusted_runtime_manifest())

    def test_trusted_input_cache_tracks_bytes_and_file_set_changes(self):
        # This inert host fixture verifies cache invalidation without replacing
        # or executing installed Python or touching its permissions.
        host = self.base / ("host-" + uuid.uuid4().hex[:8])
        (host / "Lib").mkdir(parents=True)
        (host / "DLLs").mkdir()
        (host / "python.exe").write_bytes(b"inert executable fixture")
        (host / "python311.dll").write_bytes(b"inert DLL fixture")
        module = host / "Lib" / "owned.py"
        module.write_bytes(b"first")
        with patch.object(sys, "executable", str(host / "python.exe")):
            before = trusted_runtime_fingerprint()
            module.write_bytes(b"second-longer")
            self.assertNotEqual(before, trusted_runtime_fingerprint())
            before = trusted_runtime_fingerprint()
            (host / "Lib" / "extra.py").write_bytes(b"extra input")
            self.assertNotEqual(before, trusted_runtime_fingerprint())


if __name__ == "__main__":
    unittest.main()
