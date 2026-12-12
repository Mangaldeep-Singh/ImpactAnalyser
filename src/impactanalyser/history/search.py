"""Bounded searches of committed source and indexed callables."""

import io
import keyword
import tokenize
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from time import perf_counter
from typing import Literal
from urllib.parse import unquote

import regex

from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import HistoryRecord
from impactanalyser.history.snapshot import read_snapshot
from impactanalyser.inventory import EXCLUDED

SearchMode = Literal["callable", "identifier", "text", "regex"]
_LIMIT = 100
_REGEX_SECONDS = 3.0


class SearchMatch(HistoryRecord):
    file: str
    line: int | None
    snippet: str = ""
    symbol: str | None = None


class SearchReport(HistoryRecord):
    schema_version: Literal["1.0"] = "1.0"
    commit_sha: str
    matches: list[SearchMatch]
    limited: bool
    skipped_files: int


def _identifier_lines(source: str, query: str) -> Iterator[int]:
    previous = 0
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.NAME and token.string == query and token.start[0] != previous:
                previous = token.start[0]
                yield previous
    except (tokenize.TokenError, SyntaxError):
        return


def search_source(reader: GitReader, ref: str, mode: SearchMode, query: str) -> SearchReport:
    if not query.strip() or "\n" in query or "\r" in query:
        raise ValueError("Enter a non-empty, single-line search.")
    if mode == "identifier" and (not query.isidentifier() or keyword.iskeyword(query)):
        raise ValueError("Enter one valid Python identifier.")
    try:
        pattern = regex.compile(query) if mode == "regex" else None
    except (regex.error, OverflowError, RecursionError) as exc:
        raise ValueError("Enter a valid regular expression.") from exc
    remaining = _REGEX_SECONDS
    sha = reader.resolve(ref)
    matches: list[SearchMatch] = []
    skipped = 0
    if mode == "callable":
        snapshot = read_snapshot(reader, sha)
        skipped = len({item.file for item in snapshot.diagnostics if item.file})
        for node in snapshot.linked.nodes:
            oracle = node.metadata.get("oracle_callable")
            if not (
                oracle or node.metadata.get("ecma_callable") or node.metadata.get("java_callable")
                or (node.id.startswith("py://") and node.node_type in {"function", "class"})
            ):
                continue
            canonical = str(node.metadata["canonical_id"])
            qualified = unquote(canonical.partition("://")[2]).replace(":", ".", 1)
            dotted = ".".join(oracle) if oracle else qualified
            if any(fnmatchcase(name, query) for name in (node.name, node.id, canonical, dotted)):
                matches.append(
                    SearchMatch(file=node.source_file, line=node.source_line, symbol=node.id)
                )
                if len(matches) > _LIMIT:
                    break
    else:
        total = 0
        for file, mode_bits, oid, size in sorted(reader.tree_files(sha)):
            path = PurePosixPath(file)
            if EXCLUDED.intersection(path.parts[:-1]) or (
                mode == "identifier" and path.suffix.lower() != ".py"
            ):
                continue
            if (
                mode_bits not in {"100644", "100755"}
                or size > 2_000_000
                or total + size > 32_000_000
            ):
                skipped += 1
                continue
            total += size
            try:
                source = reader.raw_blob(oid).decode("utf-8-sig")
            except (UnicodeError, HistoryError):
                skipped += 1
                continue
            if "\0" in source:
                skipped += 1
                continue
            lines = source.split("\n")
            if mode == "identifier":
                for index in _identifier_lines(source, query):
                    matches.append(
                        SearchMatch(file=file, line=index, snippet=lines[index - 1][:500])
                    )
                    if len(matches) > _LIMIT:
                        break
            else:
                for index, line in enumerate(lines, 1):
                    if pattern is None:
                        column = line.find(query)
                    else:
                        started = perf_counter()
                        try:
                            if remaining <= 0:
                                raise TimeoutError
                            found = pattern.search(line, timeout=remaining)
                        except TimeoutError as exc:
                            raise ValueError(
                                "Regular expression search timed out. Narrow the pattern."
                            ) from exc
                        remaining -= perf_counter() - started
                        column = found.start() if found else -1
                    if column >= 0:
                        start = max(0, column - 100)
                        matches.append(
                            SearchMatch(file=file, line=index, snippet=line[start:start + 500])
                        )
                        if len(matches) > _LIMIT:
                            break
            if len(matches) > _LIMIT:
                break
    return SearchReport(
        commit_sha=sha,
        matches=matches[:_LIMIT],
        limited=len(matches) > _LIMIT,
        skipped_files=skipped,
    )
