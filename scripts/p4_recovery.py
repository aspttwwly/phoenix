"""Explicit local backup, verification and quarantined restore. Never activate workers."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from collaboration.recovery_backup import (  # noqa: E402
    create_backup,
    restore_backup,
    verify_backup,
    verify_restored,
)
from collaboration.domain import CollaborationError  # noqa: E402
from collaboration.recovery_guard import activate_restored_workspace  # noqa: E402


def anchored(value):
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    backup = commands.add_parser("backup", help="Create a new private consistent backup.")
    backup.add_argument("--data-root", type=anchored, default=ROOT)
    backup.add_argument("--output", type=anchored)
    verify = commands.add_parser("verify", help="Verify a backup using its trusted SHA-256 receipt.")
    verify.add_argument("--backup", type=anchored, required=True)
    verify.add_argument("--manifest-sha256", required=True)
    restore = commands.add_parser("restore", help="Restore to a new directory with workers quarantined.")
    restore.add_argument("--backup", type=anchored, required=True)
    restore.add_argument("--manifest-sha256", required=True)
    restore.add_argument("--target", type=anchored, required=True)
    check = commands.add_parser("check-restored", help="Check restored records, versions, and evidence.")
    check.add_argument("--target", type=anchored, required=True)
    check.add_argument("--manifest-sha256", required=True)
    activate = commands.add_parser("activate", help="Manually verify and activate restored data; never starts workers.")
    activate.add_argument("--target", type=anchored, required=True)
    activate.add_argument("--manifest-sha256", required=True)
    activate.add_argument("--reason", required=True)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            suffix = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
            output = args.output or ROOT / ".model_committee_backups" / "recovery" / (suffix + "_" + uuid.uuid4().hex[:8])
            result = create_backup(args.data_root, output, allowed_root=ROOT, code_root=ROOT)
        elif args.action == "verify":
            manifest = verify_backup(args.backup, expected_manifest_sha256=args.manifest_sha256, allowed_root=ROOT)
            result = {"complete": True, "manifest_sha256": args.manifest_sha256, "event_seq": manifest["event_seq"], "file_count": len(manifest["files"]), "unknown_jobs": manifest["unknown_jobs"]}
        elif args.action == "restore":
            result = restore_backup(args.backup, args.target, expected_manifest_sha256=args.manifest_sha256, allowed_root=ROOT)
        elif args.action == "activate":
            result = activate_restored_workspace(args.target, allowed_root=ROOT,
                expected_manifest_sha256=args.manifest_sha256, actor="local_owner_cli", reason=args.reason)
        else:
            result = verify_restored(args.target, expected_manifest_sha256=args.manifest_sha256, allowed_root=ROOT)
    except CollaborationError as error:
        print(json.dumps({"complete": False, "code": error.code, "message": error.message}, ensure_ascii=False))
        return 1
    except (OSError, sqlite3.Error):
        print(json.dumps({"complete": False, "code": "recovery_io_error", "message": "备份或恢复未完成；请核对目录权限、可用空间和SQLite状态，失败副本保留供核查。"}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
