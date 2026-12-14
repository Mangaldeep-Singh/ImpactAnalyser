"""Bounded, read-only access to local Git objects."""

import os
import re
import subprocess
from pathlib import Path
from threading import Thread
from typing import BinaryIO

from impactanalyser.history.models import BlameLine, Comparison, FileDelta, RepositoryRefs, Revision

_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_SELECTOR = re.compile(r"[^\x00-\x20\x7f:\\]{1,512}")
_MAX_OUTPUT = 16 * 1024 * 1024
_REF_LIMIT = 200
_GIT_NAME = "git.exe" if os.name == "nt" else "git"


class HistoryError(ValueError):
    """The requested history is unavailable or invalid."""


class GitReader:
    def __init__(self, path: Path) -> None:
        self.root = path.resolve()
        # Locate the checkout boundary before selecting any executable from PATH.
        checkout = next(
            (p for p in (self.root, *self.root.parents) if (p / ".git").exists()),
            self.root,
        )
        directories = map(Path, os.get_exec_path())
        executable = next(
            (
                p / _GIT_NAME
                for p in directories
                if p.is_absolute()
                and not (p / _GIT_NAME).resolve().is_relative_to(checkout)
                and (p / _GIT_NAME).is_file()
                and os.access(p / _GIT_NAME, os.X_OK)
            ),
            None,
        )
        if executable is None:
            raise HistoryError("Git executable unavailable")
        self.executable = str(executable.resolve())
        self.root = Path(self._git("rev-parse", "--show-toplevel").decode().rstrip("\r\n"))
        self.git_dir = Path(self._git("rev-parse", "--absolute-git-dir").decode().rstrip("\r\n"))
        self.common_dir = Path(
            self._git("rev-parse", "--path-format=absolute", "--git-common-dir")
            .decode()
            .rstrip("\r\n")
        )
        if Path(self.executable).is_relative_to(self.root.resolve()):
            raise HistoryError("Git executable must be outside the scanned checkout")

    def _git(self, *args: str, accepted: tuple[int, ...] = (0,)) -> bytes:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_LITERAL_PATHSPECS="1",
            GIT_PROTOCOL_FROM_USER="0",
            LC_ALL="C",
        )
        command = [
            self.executable,
            "-C",
            str(self.root),
            "--no-pager",
            "--no-optional-locks",
            "--no-replace-objects",
            "--no-lazy-fetch",
            "-c",
            "core.fsmonitor=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "protocol.allow=never",
            "-c",
            "core.quotePath=true",
            *args,
        ]
        try:
            with subprocess.Popen(
                command,
                cwd=Path(self.executable).parent,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as proc:
                result = bytearray()

                def drain(stream: BinaryIO, output: bytearray, limit: int) -> None:
                    output.extend(stream.read(limit + 1))
                    if len(output) > limit:
                        proc.kill()

                assert proc.stdout is not None and proc.stderr is not None
                diagnostics = bytearray()
                threads = (
                    Thread(target=drain, args=(proc.stdout, result, _MAX_OUTPUT)),
                    Thread(target=drain, args=(proc.stderr, diagnostics, 65536)),
                )
                for reader in threads:
                    reader.start()
                try:
                    status = proc.wait(timeout=30)
                except subprocess.TimeoutExpired as exc:
                    proc.kill()
                    raise HistoryError(f"Git {args[0]} timed out") from exc
                finally:
                    for reader in threads:
                        reader.join()
        except OSError as exc:
            raise HistoryError(f"Cannot run Git {args[0]}") from exc
        if len(result) > _MAX_OUTPUT or len(diagnostics) > 65536:
            raise HistoryError(f"Git {args[0]} output limit exceeded")
        if status not in accepted:
            raise HistoryError(f"Git {args[0]} could not complete (exit {status})")
        return bytes(result)

    @property
    def shallow(self) -> bool:
        return self._git("rev-parse", "--is-shallow-repository").strip() == b"true"

    def shallow_boundaries(self) -> set[str]:
        if not self.shallow:
            return set()
        location = Path(
            self._git("rev-parse", "--path-format=absolute", "--git-path", "shallow")
            .decode()
            .rstrip("\r\n")
        )
        with location.open("rb") as stream:
            data = stream.read(_MAX_OUTPUT + 1)
        if len(data) > _MAX_OUTPUT:
            raise HistoryError("Git shallow boundary exceeds the output limit")
        boundaries = set(data.decode("ascii", "replace").splitlines())
        if not all(_OID.fullmatch(sha) for sha in boundaries):
            raise HistoryError("Invalid Git shallow boundary")
        return boundaries

    def refs(self) -> tuple[str, ...]:
        return tuple(
            self._git(
                "for-each-ref", "--sort=refname", "--format=%(refname)", "refs/heads", "refs/tags"
            )
            .decode()
            .splitlines()
        )

    def _ref_category(self, namespace: str) -> tuple[list[str], bool, bool]:
        output = self._git(
            "for-each-ref", f"--count={_REF_LIMIT + 1}", "--sort=refname",
            "--format=%(refname)", namespace,
        )
        rows = output.splitlines()
        names = []
        omitted = False
        for ref in rows:
            try:
                names.append(ref.decode().removeprefix(namespace))
            except UnicodeDecodeError:
                omitted = True
        return names, len(rows) > _REF_LIMIT, omitted

    def _current_branch(self) -> tuple[str | None, bool]:
        ref = self._git("symbolic-ref", "--quiet", "HEAD", accepted=(0, 1)).strip()
        try:
            return ref.decode().removeprefix("refs/heads/") or None, False
        except UnicodeDecodeError:
            return None, True

    def _local_branch_tip(self, branch: str) -> bytes:
        # Unlike rev-parse, show-ref verifies an exact name without revision suffix expansion.
        return self._git(
            "show-ref", "--verify", "--hash", "--", f"refs/heads/{branch}", accepted=(0, 1, 128),
        ).strip()

    def list_refs(self) -> RepositoryRefs:
        """List local ref names without contacting remotes or refreshing the index."""
        current, current_omitted = self._current_branch()
        head = self._git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", accepted=(0, 1))
        head_sha = head.strip().decode("ascii") or None
        if head_sha is not None and not _OID.fullmatch(head_sha):
            raise HistoryError("Invalid HEAD object ID")

        local, local_truncated, local_omitted = self._ref_category("refs/heads/")
        remote, remote_truncated, remote_omitted = self._ref_category("refs/remotes/")
        tags, tags_truncated, tags_omitted = self._ref_category("refs/tags/")
        priority: list[str] = []
        for branch in dict.fromkeys(("main", "master", current)):
            if branch is not None and (
                branch in local or (local_truncated and self._local_branch_tip(branch))
            ):
                priority.append(branch)
        ordered = [*priority, *(name for name in local if name not in priority)]
        return RepositoryRefs(
            current_branch=current,
            head_sha=head_sha,
            default_base=next(iter(priority), current or "HEAD"),
            local_branches=tuple(ordered[:_REF_LIMIT]),
            remote_branches=tuple(remote[:_REF_LIMIT]),
            tags=tuple(tags[:_REF_LIMIT]),
            local_branches_truncated=local_truncated,
            remote_branches_truncated=remote_truncated,
            tags_truncated=tags_truncated,
            non_utf8_refs_omitted=(
                current_omitted or local_omitted or remote_omitted or tags_omitted
            ),
            current_branch_non_utf8=current_omitted,
        )

    def tree_files(self, sha: str, *, path: str | None = None) -> list[tuple[str, str, str, int]]:
        """List tracked entries without consulting the index, attributes or checkout."""
        args = ("--", path) if path is not None else ()
        raw = self._git("ls-tree", "-rlz", self.resolve(sha), *args)
        entries = []
        for record in raw.split(b"\0"):
            if record:
                header, raw_path = record.split(b"\t", 1)
                mode, _, oid, size = header.decode("ascii").split()
                entries.append(
                    (_decode_utf8_path(raw_path), mode, oid, 0 if size == "-" else int(size))
                )
        return sorted(entries)

    def raw_blob(self, oid: str) -> bytes:
        if not _OID.fullmatch(oid):
            raise HistoryError("Invalid blob object ID")
        return self._git("cat-file", "blob", oid)

    def working_paths(self) -> tuple[set[str], set[str]]:
        """Enumerate paths and skip-worktree entries without refreshing the index."""
        output = self._git("ls-files", "-t", "-z", "--cached", "--others", "--exclude-standard")
        paths, sparse = set(), set()
        for row in output.split(b"\0"):
            if not row:
                continue
            name = _decode_utf8_path(row[2:])
            paths.add(name)
            if row.startswith(b"S "):
                sparse.add(name)
        return paths, sparse

    def resolve(self, selector: str) -> str:
        if not _SELECTOR.fullmatch(selector) or selector.startswith("-"):
            raise HistoryError("Invalid revision selector")
        try:
            sha = (
                self._git("rev-parse", "--verify", "--end-of-options", f"{selector}^{{commit}}")
                .decode()
                .strip()
            )
        except HistoryError as exc:
            raise HistoryError("Revision unavailable") from exc
        if not _OID.fullmatch(sha):
            raise HistoryError("Invalid resolved object ID")
        return sha

    def compare(self, base: str, head: str) -> Comparison:
        base_tip, head_sha = self.resolve(base), self.resolve(head)
        bases = self._git("merge-base", "--all", base_tip, head_sha, accepted=(0, 1)).splitlines()
        if len(bases) != 1:
            raise HistoryError("Comparison requires a unique available merge base")
        branch = None
        if head == "HEAD":
            branch, _ = self._current_branch()
        elif head.startswith("refs/heads/"):
            local = head.removeprefix("refs/heads/")
            if self._local_branch_tip(local) == head_sha.encode("ascii"):
                branch = local
        elif not head.startswith("refs/"):
            symbolic = self._git(
                "rev-parse", "--symbolic-full-name", "--verify", "--quiet",
                "--end-of-options", head, accepted=(0, 1),
            ).strip()
            exact = f"refs/heads/{head}".encode()
            if symbolic == exact and self._local_branch_tip(head) == head_sha.encode("ascii"):
                branch = head
        return Comparison(
            requested_base=base,
            requested_head=head,
            base_tip_sha=base_tip,
            merge_base_sha=bases[0].decode(),
            head_sha=head_sha,
            branch=branch,
        )

    def revision(self, selector: str) -> Revision:
        sha = self.resolve(selector)
        header, _, message = self._git("cat-file", "commit", sha).partition(b"\n\n")
        entries: dict[bytes, list[bytes]] = {}
        for line in header.split(b"\n"):
            if not line.startswith(b" "):
                key, _, value = line.partition(b" ")
                entries.setdefault(key, []).append(value)
        parents = tuple(x.decode() for x in entries.get(b"parent", []))
        author = entries[b"author"][0].rsplit(b" ", 2)[0].decode("utf-8", "replace")
        timestamp = int(entries[b"committer"][0].rsplit(b" ", 2)[1])
        return Revision(
            sha=sha,
            tree=entries[b"tree"][0].decode(),
            parents=parents,
            author=author,
            timestamp=timestamp,
            message=message.decode("utf-8", "replace").rstrip("\n"),
            merge=len(parents) > 1,
        )

    def reachable(self, selector: str, since: str | None = None) -> list[str]:
        args = [self.resolve(selector)]
        if since is not None:
            args.append("^" + self.resolve(since))
        return self._git("rev-list", "--topo-order", *args).decode().splitlines()

    def diff(self, child: str, parent: str | None = None) -> list[FileDelta]:
        child = self.resolve(child)
        if parent is None:
            if self.revision(child).parents:
                raise HistoryError("A non-root commit requires a comparison parent")
            revisions = ["--root", child]
        else:
            parent = self.resolve(parent)
            revisions = [parent, child]
        fields = iter(
            self._git(
                "diff-tree",
                "--no-ext-diff",
                "--no-textconv",
                "--no-commit-id",
                "-r",
                "--raw",
                "--no-abbrev",
                "-z",
                "-M",
                *revisions,
                "--",
            )
            .rstrip(b"\0")
            .split(b"\0")
        )
        result = []
        for entry in fields:
            if not entry:
                continue
            _, _, old, new, status = entry.decode("ascii").split()
            path = _decode_utf8_path(next(fields))
            kind = status[0]
            new_path = _decode_utf8_path(next(fields)) if kind == "R" else path
            result.append(
                FileDelta(
                    parent=parent,
                    child=child,
                    kind=kind,
                    old_path=None if kind == "A" else path,
                    new_path=None if kind == "D" else new_path,
                    old_blob=None if kind == "A" else old,
                    new_blob=None if kind == "D" else new,
                    similarity=int(status[1:]) if kind == "R" else None,
                )
            )
        return sorted(result, key=lambda d: (d.new_path or d.old_path or "", d.kind))

    def blame(self, selector: str, path: str) -> list[BlameLine]:
        if (
            not path
            or "\0" in path
            or "\\" in path
            or any(p in ("", ".", "..") for p in path.split("/"))
        ):
            raise HistoryError("Expected a repository-relative POSIX path")
        raw = self._git(
            "blame",
            "--line-porcelain",
            "--no-textconv",
            "--ignore-revs-file",
            "",
            self.resolve(selector),
            "--",
            path,
        )
        result = []
        sha, origin, line, boundary, origin_path = "", 0, 0, False, path
        for field in raw.split(b"\n"):
            if field.startswith(b"\t"):
                result.append(
                    BlameLine(
                        sha=sha,
                        origin_line=origin,
                        line=line,
                        origin_path=origin_path,
                        boundary=boundary,
                    )
                )
                continue
            parts = field.split()
            if (
                parts
                and _OID.fullmatch(parts[0].decode("ascii", "replace"))
                and len(parts) in (3, 4)
                and all(part.isdigit() for part in parts[1:])
            ):
                sha, origin, line = parts[0].decode(), int(parts[1]), int(parts[2])
                boundary, origin_path = False, path
            elif field == b"boundary":
                boundary = True
            elif field.startswith(b"filename "):
                origin_path = _decode_path(field[9:])
        return result


def list_refs(repo_path: Path) -> RepositoryRefs:
    reader = GitReader(repo_path)
    if reader.root.resolve() != repo_path.resolve():
        raise HistoryError("Select the root of a Git checkout")
    return reader.list_refs()


def _decode_path(raw: bytes) -> str:
    if not raw.startswith(b'"'):
        return _decode_utf8_path(raw)
    escapes = {
        b"t": b"\t",
        b"n": b"\n",
        b"r": b"\r",
        b"b": b"\b",
        b"f": b"\f",
        b"a": b"\a",
        b"v": b"\v",
        b'"': b'"',
        b"\\": b"\\",
    }
    return _decode_utf8_path(
        re.sub(
            rb"\\([0-7]{3}|.)",
            lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3 else escapes[m[1]],
            raw[1:-1],
        )
    )


def _decode_utf8_path(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HistoryError("Git path is not valid UTF-8; history comparison unavailable") from exc
