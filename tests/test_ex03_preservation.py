"""Owned miniature registrations exercise real read-only preservation comparisons."""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from collaboration import ex03_preservation as verifier

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Ex03PreservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pv3_", dir=ROOT / "proof")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root, self.original, self.git = base / "phoenix", base / "original", base / "git/worktrees/owned"
        self.root.mkdir()
        self.original.mkdir()
        self.git.mkdir(parents=True)
        self.source = self.original / "module.py"
        self.source.write_bytes(b"baseline source\n")
        self.parent_source = self.write(".ex02/accepted/execute.py", b"def run_day():\n    return 1\n")
        self.write(".ex02/accepted/config.json", b"{}\n")
        self.write("collaboration/ex03_preservation.py", b"# owned verifier identity fixture\n")
        self.head = "a" * 40
        (self.git / "HEAD").write_text("ref: refs/heads/owned\n", encoding="ascii")
        (self.git / "commondir").write_text("../..\n", encoding="ascii")
        (self.git / "index").write_bytes(b"owned index bytes\n")
        reference = self.git.parent.parent / "refs/heads/owned"
        reference.parent.mkdir(parents=True)
        reference.write_text(self.head + "\n", encoding="ascii")
        self.write(".git", ("gitdir: " + self.git.as_posix() + "\n").encode())
        self.binding = {"goal_revision_id": "goal_current", "plan_revision_id": "plan_current"}
        self.current = {"delivery_id": "edel_current", "delivery_bundle_hash": "c" * 64,
                        "approval_binding": copy.deepcopy(self.binding)}
        parent_binding = {"goal_revision_id": "goal_parent", "plan_revision_id": "plan_parent"}
        self.parent = {"task_id": "task_parent", "delivery_id": "edel_parent", "acceptance_id": "acceptance_parent",
                       "code_path": str(self.parent_source), "code_sha256": sha(self.parent_source),
                       "delivery_bundle_hash": "b" * 64}
        self.records = {
            "tasks": {"task_id": "task_parent", "status": "completed", "completion_kind": "engineering_delivery",
                      "engineering_result": "passed", **parent_binding},
            "engineering_tasks": {"task_id": "task_parent", "state": "completed", "engineering_result": "passed",
                                  "current_delivery_id": "edel_parent", "approval_binding": parent_binding,
                                  "workspace": {"root": str(self.parent_source.parent)}},
            "engineering_deliveries": {"delivery_id": "edel_parent", "task_id": "task_parent",
                                       "code_hash": self.parent["code_sha256"], "delivery_bundle_hash": "b" * 64,
                                       "approval_binding": parent_binding,
                                       "manifest": {name: {"sha256": sha(self.parent_source.parent / name)}
                                                    for name in ("execute.py", "config.json")}},
            "engineering_acceptances": {"acceptance_id": "acceptance_parent", "task_id": "task_parent", "verdict": "pass",
                                        "delivery_id": "edel_parent", "delivery_bundle_hash": "b" * 64,
                                        "approval_binding": parent_binding},
        }
        self.database = self.root / ".ex02/collaboration_data/phoenix.sqlite3"
        self.database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            for table, item in self.records.items():
                field = {"engineering_deliveries": "delivery_id", "engineering_acceptances": "acceptance_id"}.get(table, "task_id")
                connection.execute(f"CREATE TABLE {table} ({field} TEXT PRIMARY KEY, data_json TEXT)")
                connection.execute(f"INSERT INTO {table} VALUES (?,?)", (item[field], json.dumps(item)))
        tables = {}
        with closing(sqlite3.connect(self.database)) as connection:
            for table in self.records:
                values = connection.execute("SELECT * FROM " + table).fetchall()
                tables[table] = {"rows": len(values), "sha256": hashlib.sha256(json.dumps(sorted(values, key=repr),
                                    sort_keys=True, ensure_ascii=True).encode()).hexdigest()}
        self.snapshot = self.root / "snapshot"
        preserved = self.write("snapshot/files/preserved.py", b"preserved original bytes\n")
        archives = {}
        for name in verifier.ARCHIVE_NAMES:
            archive = self.write("snapshot/" + name, ("owned " + name).encode())
            archives[name] = {"sha256": sha(archive), "size": archive.stat().st_size}
        manifest = {"complete": True, "root": str(self.root), "head": self.head,
                    "records": [{"path": "preserved.py", "sha256": sha(preserved), "size": preserved.stat().st_size},
                                {"path": "deleted.py", "absent": True}], "archives": archives}
        self.write("snapshot/manifest.json", json.dumps(manifest).encode())
        self.pre = {"schema": "phoenix_ex03_preservation_v1", "source_root": str(self.original),
                    "original_files": {"module.py": {"sha256": sha(self.source), "size": self.source.stat().st_size}},
                    "old_databases": {"ex02": {"path": str(self.database), "tables": tables}},
                    "parent": self.parent, "head": self.head, "index_sha256": sha(self.git / "index"), "snapshot": "snapshot"}
        self.prepath = self.write(verifier.PRE_PATH, json.dumps(self.pre).encode())
        settings = {"PHOENIX_ROOT": self.root, "ORIGINAL_ROOT": self.original, "GIT_WORKTREE": self.git,
                    "BASELINE_SHA256": sha(self.prepath), "SNAPSHOT_MANIFEST_SHA256": sha(self.snapshot / "manifest.json"),
                    "DATABASE_NAMES": frozenset({"ex02"}), "EXPECTED_ABSENT": 1,
                    "EXPECTED_COUNTS": {"original_files": 1, "databases": 1, "tables": 4, "rows": 4,
                                        "parent_runtime": 2, "snapshot_files": 1, "archives": 5}}
        registration = patch.multiple(verifier, **settings)
        registration.start()
        self.addCleanup(registration.stop)

    def write(self, relative, raw):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def verify(self):
        return verifier.verify_preservation(self.root, self.current, self.binding)

    def test_real_recomputation_is_read_only_bounded_bound_and_not_native_or_acceptance(self):
        watched = (self.source, self.database, self.parent_source, self.prepath, self.snapshot / "manifest.json", self.git / "index")
        before = {str(path): path.read_bytes() for path in watched}
        current, binding = copy.deepcopy(self.current), copy.deepcopy(self.binding)
        connections, writes = [], []
        real_connect = sqlite3.connect
        write_actions = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
                         sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_ALTER_TABLE}

        def connect(*args, **kwargs):
            connections.append((args, kwargs))
            connection = real_connect(*args, **kwargs)

            def authorizer(action, *_args):
                if action in write_actions:
                    writes.append(action)
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            connection.set_authorizer(authorizer)
            return connection

        with patch.object(verifier.sqlite3, "connect", side_effect=connect), patch("subprocess.run", side_effect=AssertionError("No external tools")):
            first, second = self.verify(), self.verify()
        self.assertTrue(all(args[0].startswith("file:") and args[0].endswith("?mode=ro") and kw.get("uri") is True for args, kw in connections))
        self.assertEqual(writes, [])
        self.assertEqual({str(path): path.read_bytes() for path in watched}, before)
        self.assertEqual(self.current, current)
        self.assertEqual(self.binding, binding)
        self.assertEqual(first["delivery_bundle_hash"], self.current["delivery_bundle_hash"])
        self.assertEqual(first["approval_binding"], self.binding)
        self.assertIsNot(first["approval_binding"], self.binding)
        self.assertEqual(first["observation_sha256"], second["observation_sha256"])
        self.assertLess(len(json.dumps(first)), 2500)
        self.assertEqual(first["verification_status"], "host_byte_and_logical_fingerprints_verified_read_only")
        for key in ("native_test_verification", "engineering_acceptance", "release_authorized"):
            self.assertIs(first[key], False)
        self.assertIn("no schema-DDL baseline", first["scope"])

    def test_each_call_reads_fresh_bytes_instead_of_using_a_cached_pass(self):
        self.verify()
        self.source.write_bytes(b"tampered source\n")
        with self.assertRaisesRegex(ValueError, "registered file"):
            self.verify()

    def test_baseline_byte_tampering_is_rejected_even_if_json_meaning_is_unchanged(self):
        self.prepath.write_bytes(self.prepath.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "baseline bytes"):
            self.verify()

    def test_table_names_counts_and_logical_row_changes_fail_closed(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE tasks SET data_json=?", ('{"changed":true}',))
        with self.assertRaisesRegex(ValueError, "logical rows"):
            self.verify()
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("DELETE FROM tasks")
        with self.assertRaisesRegex(ValueError, "row count"):
            self.verify()
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TABLE extra (value TEXT)")
        with self.assertRaisesRegex(ValueError, "table-name"):
            self.verify()

    def test_blob_values_are_not_silently_stringified_to_change_the_baseline_algorithm(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE tasks SET data_json=?", (b"binary fixture",))
        with self.assertRaises(ValueError):
            self.verify()

    def test_git_head_or_index_changes_are_rejected_without_running_git(self):
        (self.git / "HEAD").write_text("b" * 40 + "\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "Git HEAD or index"):
            self.verify()
        (self.git / "HEAD").write_text(self.head + "\n", encoding="ascii")
        (self.git / "index").write_bytes(b"modified index")
        with self.assertRaisesRegex(ValueError, "Git HEAD or index"):
            self.verify()

    def test_snapshot_copy_archive_and_manifest_tampering_are_all_rejected(self):
        archive = self.snapshot / "index.patch.gz"
        archive.write_bytes(b"modified archive")
        with self.assertRaisesRegex(ValueError, "registered file bytes"):
            self.verify()
        archive.write_bytes(b"owned index.patch.gz")
        preserved = self.snapshot / "files/preserved.py"
        preserved.write_bytes(b"modified copy")
        with self.assertRaisesRegex(ValueError, "registered file bytes"):
            self.verify()
        manifest = json.loads((self.snapshot / "manifest.json").read_text())
        manifest["records"][0].update(sha256=sha(preserved), size=preserved.stat().st_size)
        (self.snapshot / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "snapshot manifest bytes"):
            self.verify()

    def test_recreating_an_originally_deleted_file_is_rejected(self):
        self.write("deleted.py", b"recreated")
        with self.assertRaisesRegex(ValueError, "absent path"):
            self.verify()

    def test_parent_authority_and_each_accepted_runtime_file_are_checked(self):
        verifier._parent(self.root, self.parent)
        self.records["engineering_acceptances"]["approval_binding"] = {"goal_revision_id": "other", "plan_revision_id": "plan_parent"}
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE engineering_acceptances SET data_json=?", (json.dumps(self.records["engineering_acceptances"]),))
        with self.assertRaisesRegex(ValueError, "EX02 accepted binding"):
            verifier._parent(self.root, self.parent)
        self.records["engineering_acceptances"]["approval_binding"] = copy.deepcopy(self.records["engineering_tasks"]["approval_binding"])
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE engineering_acceptances SET data_json=?", (json.dumps(self.records["engineering_acceptances"]),))
        self.write(".ex02/accepted/config.json", b"changed frozen runtime")
        with self.assertRaisesRegex(ValueError, "registered file bytes"):
            verifier._parent(self.root, self.parent)

    def test_wrong_current_binding_or_source_root_is_rejected_before_baseline_io(self):
        self.current["approval_binding"]["plan_revision_id"] = "other"
        with patch.object(verifier, "_json", side_effect=AssertionError("Must reject before baseline read")):
            with self.assertRaisesRegex(ValueError, "current delivery binding"):
                self.verify()
            with self.assertRaisesRegex(ValueError, "unregistered Phoenix"):
                verifier.verify_preservation(self.original, self.current, self.binding)

    def test_relative_escape_and_registered_absolute_paths_outside_root_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "escaping relative"):
            verifier._under(self.root, "../outside")
        with self.assertRaisesRegex(ValueError, "outside registration"):
            verifier._absolute_under(self.root, str(self.original / "module.py"))

    def test_links_and_reparse_points_are_rejected_without_needing_os_link_privileges(self):
        original = Path.is_symlink
        with patch.object(Path, "is_symlink", lambda path: path == self.source or original(path)):
            with self.assertRaisesRegex(ValueError, "linked path"):
                self.verify()
        original_lstat = Path.lstat

        def reparse(path):
            value = original_lstat(path)
            if path != self.source.parent:
                return value
            fields = {name: getattr(value, name) for name in dir(value) if name.startswith("st_")}
            fields["st_file_attributes"] = 0x400
            return SimpleNamespace(**fields)

        with patch.object(Path, "lstat", reparse):
            with self.assertRaisesRegex(ValueError, "reparse point"):
                self.verify()


if __name__ == "__main__":
    unittest.main()
