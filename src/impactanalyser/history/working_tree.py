"""Bounded observations of files on disk without checkout filters or Git writes."""

import os
import stat
import sys
from collections.abc import Collection
from hashlib import sha1, sha256
from pathlib import Path, PurePosixPath

from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import Diagnostic, FileDelta
from impactanalyser.history.snapshot import SourceSnapshot, analyze_snapshot
from impactanalyser.inventory import EXCLUDED
from impactanalyser.languages.registry import (
    MAX_REVISION_BYTES,
    MAX_SOURCE_BYTES,
    REGULAR_MODES,
    source_candidate,
    tree_entries,
)


def source_path(name: str) -> PurePosixPath:
    relative = PurePosixPath(name)
    if (
        not relative.parts
        or relative.is_absolute()
        or any(
            part in {"", ".", ".."} or part.casefold() == ".git"
            or any(character in part for character in (":", "\\", "\0"))
            or (os.name == "nt" and part.endswith((" ", ".")))
            for part in name.split("/")
        )
    ):
        raise HistoryError("Invalid repository source path")
    return relative


def _open_local(root: Path, relative: PurePosixPath, flags: int) -> int:
    if os.name == "nt":
        return os.open(root.joinpath(*relative.parts), flags)
    directory_only = getattr(os, "O_DIRECTORY", 0)
    no_links = getattr(os, "O_NOFOLLOW", 0)
    if not directory_only or not no_links:
        raise HistoryError("Secure directory-relative traversal is unavailable")
    directory_flags = os.O_RDONLY | directory_only | no_links
    directory = os.open(root.anchor, directory_flags)
    try:
        for part in (*root.parts[1:], *relative.parts[:-1]):
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(relative.name, flags, dir_fd=directory)
    finally:
        os.close(directory)


def _windows_handle_in_checkout(descriptor: int, root: Path) -> bool:
    if sys.platform != "win32":
        return True  # POSIX confinement comes from the directory-relative open.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    get_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    get_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    get_path.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32_768)
    length = get_path(msvcrt.get_osfhandle(descriptor), buffer, len(buffer), 0)
    if not length or length >= len(buffer):
        return False
    path = Path(buffer.value.removeprefix("\\\\?\\"))
    return path.is_relative_to(root) and all(
        part.casefold() != ".git" for part in path.relative_to(root).parts
    )


def local_source(root: Path, name: str, limit: int) -> bytes:
    relative = source_path(name)
    root = root.absolute()
    path = root
    for part in relative.parts:
        path /= part
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or path.is_junction():
            raise HistoryError("Source paths may not traverse links")
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise HistoryError("Source entry is not regular or exceeds the byte budget")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(_open_local(root, relative, flags), "rb") as stream:
        before = os.fstat(stream.fileno())
        if (
            not os.path.samestat(info, before)
            or not stat.S_ISREG(before.st_mode)
            or not _windows_handle_in_checkout(stream.fileno(), root)
        ):
            raise HistoryError("Source entry changed during capture")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    if len(data) > limit or (before.st_size, before.st_mtime_ns) != (
        after.st_size, after.st_mtime_ns,
    ):
        raise HistoryError("Source entry changed or exceeded the byte budget during capture")
    return data


def working_snapshot(
    reader: GitReader,
    base_sha: str,
    *,
    languages: Collection[str] | None = None,
) -> tuple[SourceSnapshot, list[FileDelta], str]:
    context, issues, files, digest = capture_working_tree(reader, base_sha)
    return analyze_snapshot(context, issues, languages=languages), files, digest


def capture_working_tree(
    reader: GitReader, base_sha: str,
) -> tuple[dict[str, str], list[Diagnostic], list[FileDelta], str]:
    base = {
        name: oid
        for name, mode, oid, _ in tree_entries(reader, base_sha)
        if mode in REGULAR_MODES and source_candidate(Path(name))
    }
    on_disk, sparse = reader.working_paths()
    paths = sorted(set(base) | on_disk)
    digest = sha256(b"impactanalyser-working-tree-v1\0")
    context: dict[str, str] = {}
    issues: list[Diagnostic] = []
    files: list[FileDelta] = []
    remaining = MAX_REVISION_BYTES
    for name in paths:
        path = PurePosixPath(name)
        if EXCLUDED.intersection(path.parts) or not source_candidate(Path(name)):
            continue
        digest.update(name.encode() + b"\0")
        old = base.get(name)
        try:
            if name not in on_disk:
                raise FileNotFoundError(name)
            data = local_source(reader.root, name, min(MAX_SOURCE_BYTES, remaining))
        except FileNotFoundError:
            if name in sparse:
                digest.update(b"not-materialized\0")
                issues.append(Diagnostic(
                    rule_id="snapshot.skipped", file=name,
                    reason="Skip-worktree source is not materialized in the checkout",
                ))
                continue
            digest.update(b"missing\0")
            kind = "D" if old else ""
        except (OSError, HistoryError):
            digest.update(b"unavailable\0")
            issues.append(Diagnostic(
                rule_id="snapshot.unavailable",
                file=name,
                reason="Working-tree source is unreadable, unsafe, or exceeds the byte budget",
            ))
            continue
        else:
            remaining -= len(data)
            digest.update(b"present\0" + sha256(data).digest())
            normalized = data.replace(b"\r\n", b"\n")
            try:
                if b"\0" in data:
                    raise ValueError("Binary content")
                context[name] = normalized.decode("utf-8-sig")
            except (UnicodeError, ValueError):
                issues.append(Diagnostic(
                    rule_id="snapshot.unavailable", file=name,
                    reason="Working-tree source is binary or is not UTF-8",
                ))
            hash_blob = sha256 if len(old or "") == 64 else sha1
            same = old in {
                hash_blob(f"blob {len(payload)}\0".encode() + payload).hexdigest()
                for payload in (data, normalized)
            }
            kind = "" if same else "M" if old else "A"
        if kind:
            files.append(FileDelta(
                evidence_kind="working_tree", parent=base_sha, child=None, kind=kind,
                old_path=name if old else None, new_path=name if kind != "D" else None,
                old_blob=old, new_blob=None,
            ))
    return context, issues, files, digest.hexdigest()
