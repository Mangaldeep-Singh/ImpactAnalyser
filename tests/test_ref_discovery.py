import json
import subprocess
from pathlib import Path

import pytest
from conftest import git
from starlette.testclient import TestClient
from test_release_security import _checkout_bytes
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app
from impactanalyser.history.git_reader import GitReader, HistoryError, list_refs

DASHBOARD = Path(__file__).parents[1] / "src/impactanalyser/ui/dashboard.py"
ENDPOINT = "/api/v1/repos/refs"


def test_ref_discovery_is_read_only_and_distinguishes_namespaces(repository):
    repo, base, head = repository
    git(repo, "switch", "-c", "work/z")
    git(repo, "branch", "master", base)
    git(repo, "branch", "work/café", base)
    git(repo, "update-ref", "refs/remotes/origin/main", base)
    git(repo, "update-ref", "refs/tags/main", base)
    before = _checkout_bytes(repo)
    reader = GitReader(repo)
    report = reader.list_refs()
    assert report.current_branch == "work/z"
    assert report.head_sha == head
    assert report.default_base == "main"
    assert report.local_branches == ("main", "master", "work/z", "work/café")
    assert report.remote_branches == ("origin/main",)
    assert report.tags == ("base", "main")
    assert reader.resolve("refs/heads/work/café") == base
    assert reader.resolve("refs/heads/main") == head
    assert reader.resolve("refs/tags/main") == base
    assert _checkout_bytes(repo) == before


def test_ref_defaults_for_master_detached_and_unborn(repository, tmp_path):
    repo, base, _ = repository
    git(repo, "branch", "-m", "main", "master")
    git(repo, "switch", "--detach", base)
    refs = list_refs(repo)
    assert refs.current_branch is None
    assert refs.head_sha == base
    assert refs.default_base == "master"
    git(repo, "branch", "-m", "master", "topic")
    assert list_refs(repo).default_base == "HEAD"
    git(repo, "switch", "topic")
    assert list_refs(repo).default_base == "topic"
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-b", "trunk")
    refs = list_refs(empty)
    assert refs.current_branch == refs.default_base == "trunk"
    assert refs.head_sha is None and not refs.local_branches


def test_comparison_resolves_branch_provenance_without_listing_refs(repository, monkeypatch):
    repo, base, head = repository
    git(repo, "update-ref", "refs/tags/main", base)
    git(repo, "update-ref", "refs/remotes/origin/main", base)
    reader = GitReader(repo)

    def unexpected_list():
        pytest.fail("Branch provenance must use an exact ref lookup")

    monkeypatch.setattr(reader, "refs", unexpected_list)
    branch = reader.compare(base, "refs/heads/main")
    assert branch.branch == "main" and branch.head_sha == head
    for selector in ("refs/tags/main", "refs/remotes/origin/main", "refs/heads/main~1"):
        comparison = reader.compare(base, selector)
        assert comparison.branch is None and comparison.head_sha == base
    git(repo, "update-ref", "refs/tags/main", head)
    comparison = reader.compare(base, "main")
    assert comparison.branch is None and comparison.head_sha == head


def test_non_utf8_ref_names_do_not_disable_discovery(repository, tmp_path, monkeypatch):
    repo, base, head = repository
    invoke_git = GitReader._git

    def git_with_raw_refs(reader, *args, **kwargs):
        if args[0] == "symbolic-ref":
            return b"refs/heads/old-\xff\n"
        result = invoke_git(reader, *args, **kwargs)
        if args[0] == "for-each-ref" and args[-1] == "refs/tags/":
            return result + b"refs/tags/legacy-\xff\n"
        return result

    monkeypatch.setattr(GitReader, "_git", git_with_raw_refs)
    client = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path)))
    response = client.post(ENDPOINT, json={"repo_path": str(repo)})
    assert response.status_code == 200
    payload = response.json()
    assert payload["local_branches"] == ["main"] and payload["tags"] == ["base"]
    assert payload["current_branch"] is None and payload["current_branch_non_utf8"]
    assert payload["head_sha"] == head and payload["default_base"] == "main"
    assert payload["non_utf8_refs_omitted"] and not payload["tags_truncated"]
    cli = CliRunner().invoke(app, ["refs", str(repo)])
    assert cli.exit_code == 0 and "ref names could not be displayed" in cli.stdout
    assert GitReader(repo).compare(base, "HEAD").branch is None


def test_each_ref_category_is_bounded_and_priority_branches_survive_the_cap(repository):
    repo, _, head = repository
    git(repo, "switch", "-c", "zz/current")
    names = [
        f"{namespace}/{prefix}-{index:03d}"
        for namespace, prefix in [
            ("refs/heads", "a"), ("refs/remotes/origin", "r"), ("refs/tags", "t"),
        ]
        for index in range(205)
    ]
    subprocess.run(
        ["git", "update-ref", "--stdin"], cwd=repo, check=True,
        input="".join(f"create {name} {head}\n" for name in names).encode("ascii"),
    )
    refs = list_refs(repo)
    assert refs.local_branches[:3] == ("main", "zz/current", "a-000")
    assert refs.default_base == "main"
    assert len(refs.local_branches) == len(refs.remote_branches) == len(refs.tags) == 200
    assert refs.local_branches_truncated and refs.remote_branches_truncated and refs.tags_truncated


def test_ref_route_validation_and_cli_parity(repository, tmp_path):
    repo, _, head = repository
    scoped = tmp_path / "scope"
    scoped.mkdir()
    checkout = scoped / "checkout"
    repo.rename(checkout)
    empty = scoped / "non-git"
    empty.mkdir()
    outsider = tmp_path / "private"
    outsider.mkdir()
    client = TestClient(create_app(ReportService(tmp_path / "reports", scoped)))
    response = client.post(ENDPOINT, json={"repo_path": str(checkout)})
    assert response.status_code == 200
    runner = CliRunner()
    payload = runner.invoke(app, ["refs", str(checkout), "--format", "json"])
    assert payload.exit_code == 0
    assert json.loads(payload.stdout) == response.json()
    readable = runner.invoke(app, ["refs", str(checkout)])
    assert readable.exit_code == 0
    assert f"Current branch: main\nHEAD: {head}\nSuggested base: main" in readable.stdout
    assert "Remote-tracking refs:" in readable.stdout and "  base" in readable.stdout
    for path in (str(empty), str(outsider), "../private", "missing"):
        error = client.post(ENDPOINT, json={"repo_path": path})
        assert error.status_code == 400
        assert str(tmp_path) not in error.text and "Traceback" not in error.text
    for body in (
        {"repo_path": str(checkout), "ref": "HEAD"},
        {"repo_path": 1},
        {"repo_path": ""},
        {"repo_path": "x" * 4097},
    ):
        assert client.post(ENDPOINT, json=body).status_code == 422
    with pytest.raises(HistoryError):
        list_refs(empty)
    assert runner.invoke(app, ["refs", str(empty)]).exit_code == 1
    assert not (tmp_path / "reports").exists()


def test_comparison_selectors_follow_target_and_handle_custom_and_invalid_paths(
    repository, tmp_path, monkeypatch,
):
    testing = pytest.importorskip("streamlit.testing.v1")
    repo, base, head = repository
    (repo / "model.py").write_text("def changed(): return 1\n")
    git(repo, "add", "model.py")
    git(repo, "commit", "-m", "add Python")
    git(repo, "branch", "python")
    git(repo, "update-ref", "refs/heads/HEAD", git(repo, "rev-parse", "HEAD"))
    git(repo, "switch", "--detach", head)
    git(repo, "branch", "-f", "main", base)
    git(repo, "tag", "main", head)
    git(repo, "update-ref", "refs/remotes/origin/main", head)
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(tmp_path / "reports"))
    ui = testing.AppTest.from_file(str(DASHBOARD), default_timeout=60).run()
    ui.text_input(key="comparison_repo").set_value(str(repo)).run()
    assert ui.selectbox(key="base_ref").value == "refs/heads/main"
    assert ui.selectbox(key="target_ref").options == [
        "main", "Local: HEAD", "python", "HEAD", "Remote: origin/main", "Tag: base", "Tag: main",
        "Custom ref or commit SHA",
    ]
    assert not ui.multiselect
    ui.selectbox(key="target_ref").set_value("refs/heads/HEAD").run()
    assert ui.multiselect(key="profile_selection").options == ["Python (1)"]
    ui.selectbox(key="target_ref").set_value("refs/heads/python").run()
    assert ui.multiselect(key="profile_selection").options == ["Python (1)"]
    ui.selectbox(key="target_ref").set_value("").run()
    assert not ui.multiselect
    ui.text_input(key="target_ref_custom").set_value(head).run()
    assert not ui.error and not ui.multiselect
    next(button for button in ui.button if button.label == "Run comparison").click().run()
    report = ui.session_state["active_report"].report
    assert report.head_sha == head and report.merge_base_sha == base
    ui.toggle(key="working_tree").set_value(True).run()
    assert ui.selectbox(key="target_ref").proto.disabled
    assert ui.text_input(key="target_ref_custom").proto.disabled
    assert not ui.multiselect
    ui.toggle(key="working_tree").set_value(False).run()
    ui.selectbox(key="target_ref").set_value("refs/heads/python").run()
    git(repo, "branch", "newly-created", "python")
    assert "newly-created" not in ui.selectbox(key="target_ref").options
    next(button for button in ui.button if button.label == "Refresh branches and languages") \
        .click().run()
    assert "newly-created" in ui.selectbox(key="target_ref").options
    assert ui.selectbox(key="target_ref").value == "refs/heads/python"
    assert ui.multiselect(key="profile_selection").options == ["Python (1)"]
    git(repo, "branch", "-f", "python", head)
    next(button for button in ui.button if button.label == "Refresh branches and languages") \
        .click().run()
    assert ui.selectbox(key="target_ref").value == "refs/heads/python"
    assert not ui.multiselect
    ui.text_input(key="comparison_repo").set_value("missing").run()
    assert not ui.selectbox and not ui.multiselect
    assert not ui.exception
    assert any("Branch discovery unavailable." in item.value for item in ui.error)


def test_caller_selector_uses_selected_branch_or_custom_ref(repository, tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    repo, _, base = repository
    (repo / "app.py").write_text("def leaf(): pass\ndef caller(): leaf()\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-m", "add callable")
    git(repo, "branch", "searchable")
    git(repo, "switch", "--detach", base)
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    ui = testing.AppTest.from_file(str(DASHBOARD), default_timeout=60).run()
    ui.radio[0].set_value("Look up callers").run()
    ui.text_input(key="caller_repo").set_value(str(repo)).run()
    assert ui.selectbox(key="caller_ref").value == "HEAD"
    ui.selectbox(key="caller_ref").set_value("refs/heads/searchable").run()
    next(field for field in ui.text_input if field.label == "Callable name or canonical ID") \
        .set_value("leaf")
    next(button for button in ui.button if button.label == "Look up callers").click().run()
    assert ui.session_state["caller_report"].commit_sha == git(repo, "rev-parse", "searchable")
    ui.selectbox(key="caller_ref").set_value("").run()
    ui.text_input(key="caller_ref_custom").set_value(git(repo, "rev-parse", "searchable")).run()
    next(button for button in ui.button if button.label == "Look up callers").click().run()
    assert not ui.exception and not ui.error
    assert any(item.value == "Static callers" for item in ui.subheader)
    ui.text_input(key="caller_repo").set_value("..").run()
    assert not ui.exception and not ui.subheader
    assert any("Branch discovery unavailable." in item.value for item in ui.error)
