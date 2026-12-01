import subprocess
from pathlib import Path

import pytest

from impactanalyser.history.git_reader import GitReader, HistoryError


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


@pytest.fixture
def repository(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "old.txt").write_text("keep\n", encoding="utf-8")
    (repo / "delete.txt").write_text("delete\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "tag", "base")
    git(repo, "mv", "old.txt", "new.txt")
    git(repo, "rm", "delete.txt")
    git(repo, "commit", "-m", "head")
    return repo, base, git(repo, "rev-parse", "HEAD")


def snapshot(repo: Path) -> dict[str, tuple[bytes, int]]:
    return {
        p.relative_to(repo).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in repo.rglob("*")
        if p.is_file()
    }


def test_reader(repository):
    repo, base, head = repository
    git(repo, "config", "diff.external", "nonexistent-external-diff")
    before = snapshot(repo)
    reader = GitReader(repo)
    assert reader.refs() == ("refs/heads/main", "refs/tags/base")
    comparison = reader.compare("base", "HEAD")
    assert (comparison.base_tip_sha, comparison.merge_base_sha, comparison.head_sha) == (
        base,
        base,
        head,
    )
    assert comparison.branch == "main"
    rev = reader.revision("HEAD")
    assert (rev.parents, rev.message, rev.merge) == ((base,), "head", False)
    assert rev.author == "Fixture <fixture@example.invalid>"
    assert [(d.kind, d.old_path, d.new_path) for d in reader.diff(head, base)] == [
        ("D", "delete.txt", None),
        ("R", "old.txt", "new.txt"),
    ]
    assert [d.kind for d in reader.diff(base)] == ["A", "A"]
    (line,) = reader.blame(head, "new.txt")
    assert (line.sha, line.origin_path, line.line, line.evidence_kind) == (
        base,
        "old.txt",
        1,
        "history",
    )
    with pytest.raises(HistoryError, match="Revision unavailable"):
        reader.resolve("missing")
    with pytest.raises(HistoryError, match="Invalid revision"):
        reader.resolve("--help")
    assert snapshot(repo) == before


def test_detached_and_shallow(repository, tmp_path):
    repo, base, head = repository
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "--no-local", "--depth=1", str(repo), str(shallow))
    reader = GitReader(shallow)
    assert reader.shallow
    assert reader.revision("HEAD").parents == (base,)
    with pytest.raises(HistoryError):
        reader.diff(head, base)
    assert reader.blame(head, "new.txt")[0].boundary
    git(repo, "switch", "--detach", head)
    assert GitReader(repo).compare(base, "HEAD").branch is None


def test_empty_and_non_repository(tmp_path):
    with pytest.raises(HistoryError):
        GitReader(tmp_path)
    git(tmp_path, "init")
    with pytest.raises(HistoryError, match="Revision unavailable"):
        GitReader(tmp_path).resolve("HEAD")


def test_merge_and_diverged_base(repository):
    repo, base, head = repository
    git(repo, "switch", "-c", "side", base)
    (repo / "side.txt").write_text("side\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "side")
    reader = GitReader(repo)
    side = reader.resolve("HEAD")
    assert reader.compare("side", "main").merge_base_sha == base
    git(repo, "switch", "main")
    git(repo, "merge", "--no-ff", "side", "-m", "merge")
    merge = reader.revision("HEAD")
    assert merge.merge and merge.parents == (head, side)
    assert [d.new_path for d in reader.diff(merge.sha, head)] == ["side.txt"]
