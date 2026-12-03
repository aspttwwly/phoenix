"""Preserve the current Git worktree without staging, resetting, or printing content."""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import shutil
import subprocess
import uuid
from pathlib import Path


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def preserve_diff(root: Path, destination: Path, *, cached: bool) -> None:
    command = ["git", "--no-optional-locks", "diff"]
    if cached:
        command.append("--cached")
    command += ["--binary", "--full-index", "--no-ext-diff", "--no-textconv"]
    with subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        assert process.stdout is not None
        with gzip.open(destination, "wb") as target:
            shutil.copyfileobj(process.stdout, target, 1024 * 1024)
        errors = process.stderr.read() if process.stderr is not None else b""
        if process.wait() != 0:
            raise RuntimeError(f"Git diff preservation failed ({len(errors)} error bytes).")


def snapshot(root: Path) -> Path:
    root = root.resolve(strict=True)
    repo = Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    if root != repo:
        raise ValueError("The selected directory must be the worktree root.")
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    destination = root / ".model_committee_backups" / (
        "p0_" + now.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
    )
    destination.resolve().relative_to(root)
    destination.mkdir(parents=True, exist_ok=False)
    status = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    (destination / "git_status.z").write_bytes(status)
    (destination / "git_index_entries.z").write_bytes(git(root, "ls-files", "--stage", "-z"))
    index_path = Path(git(root, "rev-parse", "--git-path", "index").decode().strip())
    if not index_path.is_absolute():
        index_path = root / index_path
    if index_path.exists():
        shutil.copy2(index_path, destination / "git_index")
    records = []
    parts = status.split(b"\0")
    position = 0
    while position < len(parts) and parts[position]:
        item = parts[position].decode("utf-8", errors="surrogateescape")
        position += 1
        record = {"status": item[:2], "path": item[3:]}
        if "R" in item[:2] or "C" in item[:2]:
            record["original_path"] = parts[position].decode("utf-8", errors="surrogateescape")
            position += 1
        source = root / record["path"]
        try:
            source.resolve().relative_to(root)
        except ValueError as exc:
            raise ValueError("Refusing to copy a changed path outside the worktree.") from exc
        if source.is_file():
            target = destination / "files" / record["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            record["size"] = target.stat().st_size
            record["sha256"] = digest(target)
            if record["sha256"] != digest(source):
                raise RuntimeError("A file changed during preservation; snapshot is incomplete.")
        else:
            record["absent"] = not source.exists()
        records.append(record)
    preserve_diff(root, destination / "index.patch.gz", cached=True)
    preserve_diff(root, destination / "worktree.patch.gz", cached=False)
    if status != git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all"):
        raise RuntimeError("Worktree status changed during preservation; snapshot is incomplete.")
    for record in records:
        if "sha256" in record and digest(root / record["path"]) != record["sha256"]:
            raise RuntimeError("A preserved file changed during snapshot creation.")
    manifest = {
        "schema": "phoenix_p0_worktree_snapshot_v1",
        "created_at": now.isoformat(),
        "root": str(root),
        "head": git(root, "rev-parse", "HEAD").decode().strip(),
        "branch": git(root, "branch", "--show-current").decode().strip(),
        "git_common_dir": git(root, "rev-parse", "--git-common-dir").decode().strip(),
        "records": records,
        "archives": {
            name: {"sha256": digest(destination / name), "size": (destination / name).stat().st_size}
            for name in ("index.patch.gz", "worktree.patch.gz", "git_status.z", "git_index_entries.z", "git_index")
            if (destination / name).exists()
        },
        "notes": [
            "Private local snapshot: patches or file copies may include configuration.",
            "Ignored runtime/credential files were not collected and are not modified by this script.",
            "Deleted tracked content is preserved in the binary Git patches.",
            "HEAD remains an anchor in the shared local Git repository; this is not a full repository backup.",
        ],
        "complete": True,
    }
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    destination = snapshot(args.root)
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    records = manifest["records"]
    print(json.dumps({
        "snapshot": str(destination),
        "complete": manifest["complete"],
        "entries": len(records),
        "preserved_files": sum("sha256" in record for record in records),
        "absent_paths": sum(record.get("absent", False) for record in records),
        "archive_bytes": sum(record["size"] for record in manifest["archives"].values()),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
