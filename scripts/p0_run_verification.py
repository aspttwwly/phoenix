"""Run offline P0 unittest verification and optionally reconstruct the saved baseline."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


def reconstruct(project: Path, snapshot: Path) -> Path:
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    if not manifest.get("complete") or Path(manifest["root"]).resolve() != project:
        raise ValueError("Snapshot is incomplete or belongs to another worktree.")
    baseline = snapshot / "baseline_code"
    baseline.resolve().relative_to(project)
    if baseline.exists():
        raise FileExistsError("Baseline reconstruction already exists; refusing to overwrite it.")
    baseline.mkdir()
    items = subprocess.run(
        ["git", "ls-tree", "--name-only", "-z", manifest["head"]],
        cwd=project, check=True, capture_output=True,
    ).stdout.decode("utf-8").split("\0")
    selected = [item for item in items if item and item not in {"example", ".gitmodules"}]
    archive = snapshot / "baseline_source.tar"
    with archive.open("wb") as target:
        subprocess.run(
            ["git", "archive", "--format=tar", manifest["head"], "--", *selected],
            cwd=project, check=True, stdout=target, stderr=subprocess.PIPE,
        )
    with tarfile.open(archive) as source:
        for member in source.getmembers():
            (baseline / member.name).resolve().relative_to(baseline)
            if not (member.isdir() or member.isfile()):
                raise ValueError("Baseline archive contains an unsupported special file.")
        source.extractall(baseline, filter="data")
    for record in manifest["records"]:
        relative = Path(record["path"])
        if relative.parts[0] == "example":
            continue
        target = baseline / relative
        target.resolve().relative_to(baseline)
        if record.get("absent"):
            if target.is_file():
                target.unlink()
        elif "sha256" in record:
            saved = snapshot / "files" / relative
            if hashlib.sha256(saved.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError("Saved baseline file failed its hash check.")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(saved, target)
    return baseline


def blocked_network(*_args, **_kwargs):
    raise RuntimeError("P0 offline verification forbids real network connections.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--snapshot", type=Path, help="Reconstruct pre-edit code from this snapshot.")
    source.add_argument("--code-root", type=Path, help="Run an already reconstructed baseline.")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--label", required=True)
    parser.add_argument("--allow-owned-fixtures", action="store_true", help="Allow only ephemeral loopback HTTP servers bound by this test process.")
    parser.add_argument("--output", type=Path, default=Path(".model_committee_backups/p0_verification"))
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    if re.fullmatch(r"[A-Za-z0-9_.-]+", args.label) is None:
        parser.error("label must contain only letters, digits, dots, dashes, and underscores")
    output = (project / args.output).resolve()
    output.relative_to(project)
    output.mkdir(parents=True, exist_ok=True)
    temporary = output / "tmp"
    temporary.mkdir(exist_ok=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(temporary)
    tempfile.tempdir = str(temporary)
    root = reconstruct(project, args.snapshot.resolve()) if args.snapshot else (
        args.code_root.resolve(strict=True) if args.code_root else project
    )
    root.relative_to(project)
    os.chdir(root)
    sys.path.insert(0, str(root))
    log_path = output / f"{args.label}.log"
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_create_connection = socket.create_connection
    original_socketpair = socket.socketpair
    internal_state = threading.local()
    owned_endpoints = set()
    fixture_count = 0
    fixture_lock = threading.Lock()
    original_server_bind = http.server.HTTPServer.server_bind
    original_server_close = http.server.HTTPServer.server_close

    def fixture_endpoint(address):
        if not args.allow_owned_fixtures or not isinstance(address, tuple) or len(address) < 2:
            return False
        with fixture_lock:
            return (address[0], address[1]) in owned_endpoints

    def owned_server_bind(server):
        nonlocal fixture_count
        requested = server.server_address
        eligible = requested[0] in {"127.0.0.1", "::1"} and requested[1] == 0
        result = original_server_bind(server)
        if eligible:
            endpoint = (server.server_address[0], server.server_address[1])
            server._phoenix_offline_fixture_endpoint = endpoint
            with fixture_lock:
                owned_endpoints.add(endpoint)
                fixture_count += 1
        return result

    def owned_server_close(server):
        endpoint = getattr(server, "_phoenix_offline_fixture_endpoint", None)
        if endpoint is not None:
            with fixture_lock:
                owned_endpoints.discard(endpoint)
        return original_server_close(server)

    def guarded_connect(sock, address):
        # Windows builds socketpair using a private loopback connection.
        # Permit only this stdlib operation, not arbitrary localhost traffic.
        if getattr(internal_state, "creating_socketpair", False) or fixture_endpoint(address):
            return original_connect(sock, address)
        return blocked_network(sock, address)

    def guarded_connect_ex(sock, address):
        return original_connect_ex(sock, address) if fixture_endpoint(address) else blocked_network(sock, address)

    def guarded_create_connection(address, *connection_args, **connection_kwargs):
        if fixture_endpoint(address):
            return original_create_connection(address, *connection_args, **connection_kwargs)
        return blocked_network(address)

    def internal_socketpair(*pair_args, **pair_kwargs):
        previous = getattr(internal_state, "creating_socketpair", False)
        internal_state.creating_socketpair = True
        try:
            return original_socketpair(*pair_args, **pair_kwargs)
        finally:
            internal_state.creating_socketpair = previous

    with log_path.open("w", encoding="utf-8") as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        with contextlib.ExitStack() as guard:
            guard.enter_context(patch.object(socket.socket, "connect", guarded_connect))
            guard.enter_context(patch.object(socket.socket, "connect_ex", guarded_connect_ex))
            guard.enter_context(patch.object(socket, "socketpair", internal_socketpair))
            guard.enter_context(patch.object(socket, "create_connection", guarded_create_connection))
            if args.allow_owned_fixtures:
                guard.enter_context(patch.object(http.server.HTTPServer, "server_bind", owned_server_bind))
                guard.enter_context(patch.object(http.server.HTTPServer, "server_close", owned_server_close))
            suite = unittest.defaultTestLoader.discover(str(root / "tests"), pattern=args.pattern)
            result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    summary = {
        "label": args.label,
        "finished_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(),
        "code_root": str(root),
        "python": sys.version,
        "offline_network_guard": True,
        "internal_stdlib_socketpair_allowed": True,
        "owned_fixture_http_allowed": args.allow_owned_fixtures,
        "owned_fixture_server_count": fixture_count,
        "tests_run": result.testsRun,
        "failures": [str(test) for test, _ in result.failures],
        "errors": [str(test) for test, _ in result.errors],
        "skipped": [{"test": str(test), "reason": reason} for test, reason in result.skipped],
        "successful": result.wasSuccessful(),
        "log": str(log_path),
    }
    (output / f"{args.label}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False))
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
