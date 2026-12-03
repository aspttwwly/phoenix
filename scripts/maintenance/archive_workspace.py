"""One-shot plan/pack/verify only. This program never deletes or moves a source."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import datetime as dt
import hashlib
import json
import os
import re
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

SCHEMA = "phoenix_workspace_archive_plan_v1"
ZIP_NAME = "workspace-archive.zip"
INVENTORY_NAME = "inventory.json"
RECEIPT_NAME = "verified-receipt.json"
CODE_TREES = {"collaboration", "providers", "runners", "fixtures", "gui", "web", "tests", "scripts"}
RUNTIME_PATHS = {"collaboration_data", *(f".model_committee_backups/p{n}_preview" for n in (1, 2, 3))}
CURRENT_DOCS = {
    "docs/schemas",
    "docs/AI_RD_COLLABORATION_REFACTOR_PLAN_V0_1.md",
    "docs/P3_工程闭环约定.md",
    "docs/verification/assets",
    "docs/verification/P3_20261027/latest-export.json",
}


class ArchiveError(ValueError):
    pass


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def object_hash(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def relative_name(value):
    if not isinstance(value, str) or not value or ":" in value or "\0" in value:
        raise ArchiveError("Candidate paths must be explicit root-relative names without drives or alternate streams.")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if value.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise ArchiveError("Absolute, empty or traversing candidate paths are forbidden.")
    return PurePosixPath(value).as_posix()


def normalized_absolute(path):
    return os.path.normcase(os.path.normpath(str(path.absolute())))


def is_reparse(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def safe_path(root, path, *, exists=True):
    path = path if path.is_absolute() else root / path
    lexical = path.absolute()
    try:
        lexical.relative_to(root)
        resolved = lexical.resolve(strict=exists)
        resolved.relative_to(root)
    except (OSError, ValueError) as error:
        raise ArchiveError("Path escapes the explicit root or is unavailable.") from error
    current = lexical
    while True:
        if current.exists() or current.is_symlink():
            try:
                if is_reparse(current.lstat()):
                    raise ArchiveError("Symlinks and reparse/junction traversal are forbidden.")
            except OSError as error:
                raise ArchiveError("Unable to inspect a source path safely.") from error
        if current == root:
            break
        current = current.parent
    if normalized_absolute(resolved) != normalized_absolute(lexical):
        raise ArchiveError("Path aliases cannot redirect an archive source.")
    return lexical


@contextlib.contextmanager
def opened_source(root, path):
    path = safe_path(root, path)
    original = path.lstat()
    if not stat.S_ISREG(original.st_mode):
        raise ArchiveError("Only regular files may be archived.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or is_reparse(info):
            raise ArchiveError("Opened source is not a regular non-reparse file.")
        if (info.st_dev, info.st_ino) != (original.st_dev, original.st_ino):
            raise ArchiveError("Source identity changed while opening it.")
        if os.name == "nt":
            import msvcrt

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetFinalPathNameByHandleW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_uint32,
                ctypes.c_uint32,
            ]
            kernel.GetFinalPathNameByHandleW.restype = ctypes.c_uint32
            buffer = ctypes.create_unicode_buffer(32768)
            size = kernel.GetFinalPathNameByHandleW(msvcrt.get_osfhandle(descriptor), buffer, len(buffer), 0)
            if not size or size >= len(buffer):
                raise ArchiveError("Unable to confirm the opened Windows source path.")
            actual = buffer.value
            if actual.startswith("\\\\?\\UNC\\"):
                actual = "\\\\" + actual[8:]
            elif actual.startswith("\\\\?\\"):
                actual = actual[4:]
            if normalized_absolute(Path(actual)) != normalized_absolute(path):
                raise ArchiveError("An opened source was redirected through an alias.")
        elif Path("/proc/self/fd").is_dir():
            if normalized_absolute(Path(os.readlink(f"/proc/self/fd/{descriptor}"))) != normalized_absolute(path):
                raise ArchiveError("An opened source was redirected.")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            yield stream, info
            after = os.fstat(descriptor)
            if (after.st_size, after.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
                raise ArchiveError("Source changed while it was being read.")
        safe_path(root, path)
    finally:
        os.close(descriptor)


def file_record(root, path):
    with opened_source(root, path) as (stream, info):
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1048576), b""):
            digest.update(block)
    return {
        "path": path.relative_to(root).as_posix(),
        "kind": "file",
        "size_bytes": info.st_size,
        "mtime_ns": info.st_mtime_ns,
        "sha256": digest.hexdigest(),
    }


def touches(candidate, protected):
    candidate, protected = candidate.casefold(), protected.casefold()
    return candidate == protected or candidate.startswith(protected + "/") or protected.startswith(candidate + "/")


def protected_paths(root):
    paths = set(RUNTIME_PATHS) | set(CURRENT_DOCS)
    report_dir = root / "docs" / "verification"
    if report_dir.is_dir():
        for path in report_dir.iterdir():
            if path.is_file() and (re.match(r"P[0-3]_", path.name) or path.name.startswith("DeepSeek_")):
                paths.add(path.relative_to(root).as_posix())
    latest = root / "docs/verification/P3_20261027/latest-export.json"
    if latest.is_file():
        safe_path(root, latest)
        value = json.loads(latest.read_text(encoding="utf-8"))
        summary = relative_name(value["summary"])
        paths.add(PurePosixPath(summary).parent.as_posix())
    return paths


def load_plan(root, plan_path, archive):
    root = root.absolute()
    root = safe_path(root, root)
    archive = safe_path(root, archive, exists=False)
    plan_path = safe_path(root, plan_path)
    value = json.loads(plan_path.read_text(encoding="utf-8"))
    if value.get("schema") != SCHEMA or not isinstance(value.get("candidates"), list) or not value["candidates"]:
        raise ArchiveError("An explicit nonempty archive plan is required.")
    if value.get("root") and normalized_absolute(Path(value["root"])) != normalized_absolute(root):
        raise ArchiveError("The plan belongs to another source root.")
    if value.get("archive") and normalized_absolute(Path(value["archive"])) != normalized_absolute(archive):
        raise ArchiveError("The plan names a different archive destination.")
    archive_relative = archive.relative_to(root).as_posix()
    if not archive_relative.startswith(".model_committee_backups/cleanup_"):
        raise ArchiveError("Archive output must be a cleanup_ directory under the project backups.")
    names = sorted((relative_name(item) for item in value["candidates"]), key=str.casefold)
    forbidden = protected_paths(root)
    for index, name in enumerate(names):
        parts = PurePosixPath(name).parts
        path = safe_path(root, root / name)
        if any(part.casefold() == ".git" for part in parts) or touches(name, archive_relative):
            raise ArchiveError("Git metadata, archive outputs and their ancestors cannot be candidates.")
        if any(touches(name, protected) for protected in forbidden):
            raise ArchiveError("Current runtime data or verification evidence is protected: " + name)
        cache = path.is_dir() and parts[-1].casefold() in {"__pycache__", ".ruff_cache"}
        if not cache:
            if parts[0].casefold() in CODE_TREES and (
                parts[0].casefold() != "scripts" or not path.is_file() or len(parts) != 2
            ):
                raise ArchiveError(
                    "Current source trees cannot be archived; only explicit legacy script files are allowed."
                )
            if len(parts) == 1 and (
                path.suffix.casefold() in {".py", ".json", ".toml", ".bat", ".txt"}
                or name.casefold() in {"readme.md", "roadmap.md", ".gitignore"}
            ):
                raise ArchiveError("Current root source/configuration entry points are protected.")
            if len(parts) >= 3 and parts[0] == "docs" and parts[1] in {"releases", "committee_reviews", "verification"}:
                match = re.match(r"v(\d+)\.(\d+)(?:\.(\d+))?", parts[2])
                if match and tuple(int(item or 0) for item in match.groups()) >= (2, 9, 8):
                    raise ArchiveError("Current v2.9.8/v2.9.9 release evidence is protected.")
        if any(touches(name, previous) for previous in names[:index]):
            raise ArchiveError("Candidate paths must be unique and non-overlapping.")
    return (
        root,
        archive,
        names,
        {"path": plan_path.relative_to(root).as_posix(), "sha256": file_record(root, plan_path)["sha256"]},
    )


def inventory(root, candidates):
    entries = []

    def visit(path):
        path = safe_path(root, path)
        info = path.lstat()
        if path.name.casefold() == ".git":
            raise ArchiveError("Nested Git metadata cannot be archived.")
        if stat.S_ISDIR(info.st_mode):
            entries.append({"path": path.relative_to(root).as_posix(), "kind": "directory"})
            for child in sorted(path.iterdir(), key=lambda item: item.name.casefold()):
                visit(child)
        elif stat.S_ISREG(info.st_mode):
            entries.append(file_record(root, path))
        else:
            raise ArchiveError("Special filesystem nodes cannot be archived.")

    for candidate in candidates:
        visit(root / candidate)
    entries.sort(key=lambda item: item["path"].casefold())
    return entries


def write_new(path, value):
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n")


def expected_inventory(root, archive, candidates, plan_identity, *, create):
    target = archive / INVENTORY_NAME
    if target.exists():
        safe_path(root, target)
        saved = json.loads(target.read_text(encoding="utf-8"))
        if (
            saved.get("root") != str(root)
            or saved.get("candidates") != candidates
            or saved.get("plan") != plan_identity
            or saved.get("inventory_sha256") != object_hash(saved.get("entries"))
        ):
            raise ArchiveError("Existing inventory differs; it will never be overwritten automatically.")
        if inventory(root, candidates) != saved["entries"]:
            raise ArchiveError("A known source changed, disappeared or gained new paths; inventory remains unchanged.")
        return saved
    if not create:
        raise ArchiveError("No pinned inventory exists.")
    archive.mkdir(parents=True, exist_ok=True)
    entries = inventory(root, candidates)
    saved = {
        "schema": "phoenix_workspace_archive_inventory_v1",
        "created_at": now(),
        "root": str(root),
        "candidates": candidates,
        "plan": plan_identity,
        "entries": entries,
        "inventory_sha256": object_hash(entries),
        "file_count": sum(item["kind"] == "file" for item in entries),
        "total_bytes": sum(item.get("size_bytes", 0) for item in entries),
    }
    write_new(target, saved)
    return saved


def verify_zip(root, archive, saved):
    zip_path = safe_path(root, archive / ZIP_NAME)
    expected = {
        (item["path"] + "/" if item["kind"] == "directory" else item["path"]): item for item in saved["entries"]
    }
    with zipfile.ZipFile(zip_path) as packed:
        names = packed.namelist()
        if len(names) != len(set(names)) or set(names) != set(expected):
            raise ArchiveError("ZIP complete member name set does not match the pinned inventory.")
        for name in names:
            info, record = packed.getinfo(name), expected[name]
            if record["kind"] == "directory":
                if not info.is_dir() or info.file_size:
                    raise ArchiveError("Invalid ZIP directory member.")
                continue
            digest, size = hashlib.sha256(), 0
            with packed.open(name) as source:
                for block in iter(lambda: source.read(1048576), b""):
                    digest.update(block)
                    size += len(block)
            if size != record["size_bytes"] or digest.hexdigest() != record["sha256"]:
                raise ArchiveError("ZIP member contents differ from the pinned source fingerprint.")
    return file_record(root, zip_path)


def receipt(root, archive, saved, zip_record):
    # This second complete traversal is mandatory even after ZIP verification.
    fresh = inventory(root, saved["candidates"])
    if fresh != saved["entries"]:
        raise ArchiveError("Fresh source tree differs from the archived inventory; no removal receipt is issued.")
    static = {
        "schema": "phoenix_workspace_archive_verified_receipt_v1",
        "root": str(root),
        "archive": str(archive),
        "plan": saved["plan"],
        "inventory_sha256": saved["inventory_sha256"],
        "archive_path": zip_record["path"],
        "archive_sha256": zip_record["sha256"],
        "archive_size_bytes": zip_record["size_bytes"],
        "candidates": saved["candidates"],
        "source_entries": fresh,
        "file_count": saved["file_count"],
        "total_bytes": saved["total_bytes"],
        "zip_members_verified": True,
        "fresh_source_tree_verified": True,
        "source_deleted_or_moved": False,
        "removal_notice": "Only a fresh successful verify permits the caller to consider native PowerShell removal. This program never removes sources.",
    }
    identity = object_hash(static)
    target = archive / RECEIPT_NAME
    if target.exists():
        safe_path(root, target)
        prior = json.loads(target.read_text(encoding="utf-8"))
        if prior.get("receipt_identity") != identity or {key: prior.get(key) for key in static} != static:
            raise ArchiveError("An existing receipt belongs to different content and will not be overwritten.")
        result = prior
    else:
        result = {**static, "verified_at": now(), "receipt_identity": identity}
        write_new(target, result)
    return {
        "receipt": str(target),
        "receipt_identity": result["receipt_identity"],
        "fresh_verified_at": now(),
        "file_count": saved["file_count"],
        "total_bytes": saved["total_bytes"],
        "source_deleted_or_moved": False,
    }


def run(action, root, plan, archive):
    root, archive, candidates, plan_identity = load_plan(Path(root), Path(plan), Path(archive))
    saved = expected_inventory(root, archive, candidates, plan_identity, create=action in {"plan", "pack"})
    if action == "plan":
        return {
            "inventory": str(archive / INVENTORY_NAME),
            "file_count": saved["file_count"],
            "total_bytes": saved["total_bytes"],
            "source_deleted_or_moved": False,
        }
    if action == "pack":
        zip_path = archive / ZIP_NAME
        if zip_path.exists():
            raise ArchiveError("ZIP already exists; pack never overwrites it. Use verify or a new archive directory.")
        with zipfile.ZipFile(
            zip_path, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True
        ) as packed:
            for entry in saved["entries"]:
                if entry["kind"] == "directory":
                    packed.writestr(entry["path"] + "/", b"")
                    continue
                digest, size = hashlib.sha256(), 0
                with opened_source(root, root / entry["path"]) as (source, info):
                    if info.st_size != entry["size_bytes"] or info.st_mtime_ns != entry["mtime_ns"]:
                        raise ArchiveError("A source changed after inventory.")
                    with packed.open(entry["path"], "w", force_zip64=True) as destination:
                        for block in iter(lambda: source.read(1048576), b""):
                            digest.update(block)
                            size += len(block)
                            destination.write(block)
                if size != entry["size_bytes"] or digest.hexdigest() != entry["sha256"]:
                    raise ArchiveError("A source changed during packing; no receipt will be issued.")
    verified_zip = verify_zip(root, archive, saved)
    return receipt(root, archive, saved, verified_zip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "pack", "verify"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = run(args.action, args.root, args.plan, args.archive)
    except (ArchiveError, OSError, ValueError, zipfile.BadZipFile) as error:
        print(
            json.dumps({"successful": False, "reason": str(error), "source_deleted_or_moved": False}), file=sys.stderr
        )
        raise SystemExit(1) from error
    print(json.dumps({"successful": True, **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
