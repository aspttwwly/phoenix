"""Recompute the fixed EX03 preservation baseline without executing tools or SQL writes.

This is host-side byte and logical-row verification. It does not promote imported
reports, execute native tests, certify database DDL, or decide acceptance.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

PHOENIX_ROOT = Path(__file__).resolve().parents[1]
ORIGINAL_ROOT = Path(r"D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation")
GIT_WORKTREE = Path(r"D:\AI_APP\model_committee\.git\worktrees\model_committee_v291")
PRE_PATH = ".ex03/proof/pre.json"
BASELINE_SHA256 = "6e42b277ab86fb2f00cc125cdd336e7ecbc2fbad1976e87f0dc4de9d7f2931e4"
SNAPSHOT_MANIFEST_SHA256 = "3488bd9e1e36bc8960a62ebc26aaEcca28abd136e4a88f74b74e485cf7aeb29a".lower()
EXPECTED_COUNTS = {"original_files": 44, "databases": 6, "tables": 219, "rows": 4165,
                   "parent_runtime": 8, "snapshot_files": 338, "archives": 5}
EXPECTED_ABSENT = 3283
DATABASE_NAMES = frozenset({"daily", "p3", "p4", "p5", "ex01", "ex02"})
ARCHIVE_NAMES = frozenset({"index.patch.gz", "worktree.patch.gz", "git_status.z", "git_index_entries.z", "git_index"})
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
HEX40 = re.compile(r"[0-9a-f]{40}\Z")


def _require(condition, reason):
    if not condition:
        raise ValueError("EX03 preservation check failed: " + reason)


def _no_links(path):
    for item in (path, *path.parents):
        _require(not item.is_symlink(), "linked path")
        if item.exists():
            _require(not (getattr(item.lstat(), "st_file_attributes", 0) & 0x400), "reparse point")


def _relative(value):
    _require(isinstance(value, str) and value and ":" not in value and "\0" not in value, "invalid relative path")
    parts = value.replace("\\", "/").split("/")
    _require(all(part and part not in {".", ".."} for part in parts), "escaping relative path")
    return Path(*parts)


def _under(root, value):
    path = root / _relative(value)
    _no_links(path)
    _require(path.resolve().is_relative_to(root.resolve()), "path outside registration")
    return path


def _absolute_under(root, value):
    _require(isinstance(value, str) and Path(value).is_absolute(), "absolute registration required")
    path = Path(value)
    _no_links(path)
    try:
        relative = path.absolute().relative_to(root.absolute())
    except ValueError as error:
        raise ValueError("EX03 preservation check failed: absolute path outside registration") from error
    return _under(root, relative.as_posix())


def _digest(path):
    _no_links(path)
    _require(path.is_file(), "missing regular file")
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(data)
    after = path.stat()
    _no_links(path)
    _require((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
             == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns), "file changed during read")
    return digest.hexdigest()


def _bytes(path, maximum):
    _no_links(path)
    _require(path.is_file() and path.stat().st_size <= maximum, "missing or oversized metadata")
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    _require(len(raw) <= maximum, "oversized metadata")
    _no_links(path)
    return raw


def _json(path, maximum=2 * 1024 * 1024):
    raw = _bytes(path, maximum)
    value = json.loads(raw.decode("utf-8"))
    _require(isinstance(value, dict), "metadata object required")
    return value, hashlib.sha256(raw).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _check_file(path, expected):
    _require(isinstance(expected, dict) and HEX64.fullmatch(expected.get("sha256", "")), "invalid registered digest")
    observed = _digest(path)
    _require(observed == expected["sha256"], "registered file bytes changed")
    if "size" in expected or "size_bytes" in expected:
        size = expected.get("size", expected.get("size_bytes"))
        _require(type(size) is int and path.stat().st_size == size, "registered file size changed")
    return observed


def _git_identity(root):
    """The only outside-checkout reads are this fixed registered Git metadata tree."""
    gitfile = _bytes(_under(root, ".git"), 4096).decode("utf-8").strip()
    _require(gitfile.startswith("gitdir: "), "worktree metadata missing")
    selected = Path(gitfile[8:])
    if not selected.is_absolute():
        selected = root / selected
    _no_links(selected)
    _require(selected.resolve() == GIT_WORKTREE.resolve(), "Git worktree registration changed")
    common = GIT_WORKTREE.parent.parent
    marker = _bytes(_under(GIT_WORKTREE, "commondir"), 4096).decode("utf-8").strip()
    _require((GIT_WORKTREE / marker).resolve() == common.resolve(), "Git common directory changed")
    head = _bytes(_under(GIT_WORKTREE, "HEAD"), 4096).decode("ascii").strip()
    if head.startswith("ref: "):
        reference = head[5:]
        _require(reference.startswith("refs/heads/"), "unsupported symbolic HEAD")
        loose = _under(common, reference)
        if loose.is_file():
            head = _bytes(loose, 4096).decode("ascii").strip()
        else:
            packed = _bytes(_under(common, "packed-refs"), 2 * 1024 * 1024).decode("ascii")
            matches = [line.split(" ", 1)[0] for line in packed.splitlines()
                       if not line.startswith(("#", "^")) and " " in line and line.split(" ", 1)[1] == reference]
            _require(len(matches) == 1, "HEAD reference cannot be resolved")
            head = matches[0]
    _require(HEX40.fullmatch(head), "invalid Git HEAD")
    return {"head": head, "index_sha256": _digest(_under(GIT_WORKTREE, "index"))}


def _database(root, registered):
    database = _absolute_under(root, registered["path"])
    _require(database.is_file(), "missing historical database")
    expected = registered["tables"]
    _require(isinstance(expected, dict), "table baseline missing")
    observed = {}
    # mode=ro plus query_only prevents all SQL writes. A transaction retains one
    # consistent WAL-aware read snapshot; immutable=1 would incorrectly ignore WAL.
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        _require(tables == set(expected), "historical table-name set changed")
        for table, previous in expected.items():
            _require(type(previous.get("rows")) is int and previous["rows"] >= 0, "invalid baseline row count")
            quoted = '"' + table.replace('"', '""') + '"'
            count = connection.execute("SELECT count(*) FROM " + quoted).fetchone()[0]
            _require(count == previous["rows"], "historical row count changed")
            rows = connection.execute("SELECT * FROM " + quoted).fetchall()
            # Exact pre.json algorithm: default JSON separators, tuple rows sorted
            # by repr. BLOB/unsupported types fail closed, never coerced to text.
            encoded = json.dumps(sorted(rows, key=repr), sort_keys=True, ensure_ascii=True)
            digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
            _require(digest == previous["sha256"], "historical logical rows changed")
            observed[table] = {"rows": len(rows), "sha256": digest}
    _no_links(database)
    return observed


def _parent(root, parent):
    source = _absolute_under(root, parent["code_path"])
    _require(_digest(source) == parent["code_sha256"], "EX02 parent source changed")
    database = _under(root, ".ex02/collaboration_data/phoenix.sqlite3")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")

        def record(table, field, key):
            row = connection.execute(f"SELECT data_json FROM {table} WHERE {field}=?", (key,)).fetchone()
            _require(row is not None, "EX02 parent authority missing")
            return json.loads(row[0])

        task = record("tasks", "task_id", parent["task_id"])
        state = record("engineering_tasks", "task_id", parent["task_id"])
        delivery = record("engineering_deliveries", "delivery_id", parent["delivery_id"])
        acceptance = record("engineering_acceptances", "acceptance_id", parent["acceptance_id"])
    binding = state.get("approval_binding")
    _require(task.get("status") == "completed" and task.get("completion_kind") == "engineering_delivery"
             and task.get("engineering_result") == "passed" and state.get("state") == "completed"
             and state.get("engineering_result") == "passed" and state.get("current_delivery_id") == parent["delivery_id"]
             and delivery.get("task_id") == parent["task_id"] and delivery.get("code_hash") == parent["code_sha256"]
             and acceptance.get("task_id") == parent["task_id"] and acceptance.get("verdict") == "pass"
             and acceptance.get("delivery_id") == parent["delivery_id"]
             and acceptance.get("delivery_bundle_hash") == delivery.get("delivery_bundle_hash") == parent["delivery_bundle_hash"]
             and isinstance(binding, dict) and bool(binding)
             and _canonical(binding) == _canonical(delivery.get("approval_binding")) == _canonical(acceptance.get("approval_binding"))
             and task.get("goal_revision_id") == binding.get("goal_revision_id")
             and task.get("plan_revision_id") == binding.get("plan_revision_id"), "EX02 accepted binding changed")
    workspace = _absolute_under(root, state["workspace"]["root"])
    _require(workspace.resolve() == source.parent.resolve(), "EX02 parent workspace changed")
    manifest = delivery.get("manifest")
    _require(isinstance(manifest, dict) and len(manifest) == EXPECTED_COUNTS["parent_runtime"], "EX02 runtime manifest changed")
    return {name: _check_file(_under(workspace, name), expected) for name, expected in manifest.items()}


def _snapshot(root, pre):
    folder = _under(root, pre["snapshot"])
    manifest, digest = _json(_under(folder, "manifest.json"))
    _require(digest == SNAPSHOT_MANIFEST_SHA256, "snapshot manifest bytes changed")
    _require(manifest.get("complete") is True and Path(manifest.get("root", "")) == root
             and manifest.get("head") == pre["head"], "snapshot registration changed")
    records, archives = manifest.get("records"), manifest.get("archives")
    _require(isinstance(records, list) and isinstance(archives, dict) and set(archives) == ARCHIVE_NAMES, "snapshot enumeration changed")
    copies, absent = {}, 0
    for item in records:
        _require(isinstance(item, dict), "invalid snapshot item")
        relative = _relative(item.get("path"))
        if "sha256" in item:
            _require(relative.as_posix() not in copies, "duplicate snapshot file")
            copies[relative.as_posix()] = _check_file(_under(folder, "files/" + relative.as_posix()), item)
        elif item.get("absent") is True:
            _require(not _under(root, relative.as_posix()).exists(), "originally absent path reappeared")
            absent += 1
        else:
            raise ValueError("EX03 preservation check failed: unsupported snapshot record")
    _require(len(copies) == EXPECTED_COUNTS["snapshot_files"] and absent == EXPECTED_ABSENT, "snapshot file counts changed")
    archive_digests = {name: _check_file(_under(folder, name), expected) for name, expected in archives.items()}
    return {"manifest_sha256": digest, "copies": copies, "archives": archive_digests, "absent": absent}


def verify_preservation(source_root, current_delivery, approval_binding):
    """Read and compare every fixed baseline on every call; never trust an audit report."""
    try:
        root = Path(source_root).absolute()
        _no_links(root)
        _require(root.resolve() == PHOENIX_ROOT.resolve(), "unregistered Phoenix root")
        _require(type(current_delivery) is dict and type(approval_binding) is dict and bool(approval_binding), "current delivery binding required")
        _require(isinstance(current_delivery.get("delivery_id"), str) and current_delivery["delivery_id"].startswith("edel_")
                 and HEX64.fullmatch(current_delivery.get("delivery_bundle_hash", ""))
                 and all(isinstance(approval_binding.get(key), str) and approval_binding[key] for key in ("goal_revision_id", "plan_revision_id"))
                 and _canonical(current_delivery.get("approval_binding")) == _canonical(approval_binding), "current delivery binding mismatch")
        pre, baseline_digest = _json(_under(root, PRE_PATH), 512 * 1024)
        _require(baseline_digest == BASELINE_SHA256, "baseline bytes changed")
        _require(pre.get("schema") == "phoenix_ex03_preservation_v1" and Path(pre.get("source_root", "")) == ORIGINAL_ROOT,
                 "baseline source registration changed")
        sources = pre.get("original_files")
        _require(isinstance(sources, dict) and len(sources) == EXPECTED_COUNTS["original_files"], "original source count changed")
        observed_sources = {relative: _check_file(_under(ORIGINAL_ROOT, relative), expected) for relative, expected in sources.items()}
        databases = pre.get("old_databases")
        _require(isinstance(databases, dict) and set(databases) == DATABASE_NAMES, "historical database registration changed")
        observed_databases = {name: _database(root, registered) for name, registered in databases.items()}
        _require(sum(len(tables) for tables in observed_databases.values()) == EXPECTED_COUNTS["tables"]
                 and sum(item["rows"] for tables in observed_databases.values() for item in tables.values()) == EXPECTED_COUNTS["rows"],
                 "historical logical counts changed")
        git = _git_identity(root)
        _require(git["head"] == pre.get("head") and git["index_sha256"] == pre.get("index_sha256"), "Git HEAD or index changed")
        parent_runtime = _parent(root, pre["parent"])
        snapshot = _snapshot(root, pre)
        observation = {"original_sources": observed_sources, "historical_databases": observed_databases,
                       "git": git, "parent_runtime": parent_runtime, "snapshot": snapshot}
        result = {"schema": "phoenix_ex03_preservation_verification_v1",
                  "verification_status": "host_byte_and_logical_fingerprints_verified_read_only",
                  "baseline_sha256": baseline_digest,
                  "checked_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(),
                  "delivery_id": current_delivery["delivery_id"], "delivery_bundle_hash": current_delivery["delivery_bundle_hash"],
                  "approval_binding": json.loads(_canonical(approval_binding)), "counts": dict(EXPECTED_COUNTS),
                  "observation_sha256": hashlib.sha256(_canonical(observation).encode("utf-8")).hexdigest(),
                  "verifier_path": "collaboration/ex03_preservation.py",
                  "verifier_sha256": _digest(_under(root, "collaboration/ex03_preservation.py")),
                  "read_only": True, "native_test_verification": False, "engineering_acceptance": False, "release_authorized": False,
                  "scope": "Registered bytes and table-name/canonical-row fingerprints; no schema-DDL baseline, native tests, report promotion or acceptance. Git reads use fixed registered worktree metadata."}
        return result
    except (OSError, sqlite3.Error, KeyError, TypeError, UnicodeError, ValueError) as error:
        if isinstance(error, ValueError) and str(error).startswith("EX03 preservation check failed:"):
            raise
        raise ValueError("EX03 preservation check failed: registered evidence could not be read or encoded") from error
