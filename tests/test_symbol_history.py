from conftest import git

from impactanalyser.core.models import Certainty
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import HistoryIndex


def test_linked_history_events_frequency_and_reindex(repository, tmp_path, monkeypatch):
    repo, _, _ = repository
    path = repo / "schema.sql"
    schema = "CREATE TABLE public.customer (email TEXT);\n"
    view = "CREATE VIEW public.v AS SELECT email FROM public.customer;\n"

    def commit(text, message):
        path.write_text(text, encoding="utf-8")
        git(repo, "add", "schema.sql")
        git(repo, "commit", "-m", message)
        return git(repo, "rev-parse", "HEAD")

    defined = commit(schema + view, "create")
    shifted = commit("\n" + schema + view, "shift lines")
    removed = commit(schema, "remove view")
    store = HistoryIndex(tmp_path / "index.sqlite", GitReader(repo))
    symbol = "pg://public/v/view"
    report = store.symbol_history("main", symbol)
    assert {o.revision for o in report.occurrences} == {defined, shifted}
    assert all(
        o.blob == git(repo, "rev-parse", f"{o.revision}:schema.sql") for o in report.occurrences
    )
    assert set(report.changed_commits) == {defined, removed}
    assert report.change_frequency == 2
    table_events = [
        e for e in report.events if (e.after or e.before).target_id == "pg://public/customer/table"
    ]
    assert {(e.child, e.kind) for e in table_events} == {
        (defined, "introduced"),
        (removed, "removed"),
    }
    for event in table_events:
        observation = event.after or event.before
        assert event.evidence_kind == "history"
        assert observation.revision == (event.child if event.after else event.parent)
        assert all(e.adapter == "postgres" for edge in observation.edges for e in edge.evidence)
    fresh = HistoryIndex(tmp_path / "cold.sqlite", GitReader(repo))
    assert fresh.symbol_history("main", symbol) == report

    def unexpected(*args):
        raise AssertionError("source snapshot read during warm reindex")

    monkeypatch.setattr("impactanalyser.history.source_query.read_snapshot", unexpected)
    assert store.symbol_history("main", symbol) == report
    assert not store.symbol_history("main", symbol, path="different.sql").events


def test_changed_certainty_is_modification_and_incomplete_comparison_has_no_events(tmp_path):
    import sqlite3
    from contextlib import closing

    from impactanalyser.core.models import DependencyEdge, DependencyNode, EvidenceRecord
    from impactanalyser.history.source_query import _DDL, DependencyEvent, _compare, _Snapshot

    file = "schema.sql"
    evidence = EvidenceRecord(
        file=file,
        line=1,
        snippet="x",
        rule_id="fixture",
        adapter="pg",
        certainty=Certainty.CONFIRMED,
    )
    nodes = tuple(
        DependencyNode(id=k, name=k, node_type="view", source_file=file, evidence=[evidence])
        for k in ("a", "b")
    )
    edge = DependencyEdge(
        source_id="a",
        target_id="b",
        relationship="references",
        certainty=Certainty.CONFIRMED,
        confidence=1.0,
        evidence=[evidence],
    )
    before = _Snapshot(nodes=nodes, edges=(edge,), blobs={file: "123"}, gaps=())
    after = before.model_copy(
        update={
            "edges": (edge.model_copy(update={"certainty": Certainty.INFERRED, "confidence": 0.5}),)
        }
    )
    with closing(sqlite3.connect(":memory:")) as db:
        for ddl in _DDL:
            db.execute(ddl)
        _compare(db, "base", "head", before, after)
        _compare(
            db,
            "head",
            "partial",
            after,
            before.model_copy(update={"edges": (), "gaps": ("parse",)}),
        )
        rows = list(db.execute("SELECT payload FROM dependency_events"))
    assert len(rows) == 1
    event = DependencyEvent.model_validate_json(rows[0][0])
    assert event.kind == "modified"
    assert event.before.edges[0].certainty == "confirmed"
    assert event.after.edges[0].certainty == "inferred"


def test_symbol_query_retains_occurrences_and_suppresses_events_on_partial_input(
    repository, tmp_path,
):
    repo, _, _ = repository
    (repo / "consumer.py").write_text("def consume(): return 1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "complete source")
    prior = git(repo, "rev-parse", "HEAD")
    (repo / "consumer.py").write_text("def consume(): return 2", encoding="utf-8")
    (repo / "broken.py").write_text("def invalid(", encoding="utf-8")
    (repo / "large.sql").write_bytes(b" " * 2_000_001)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "partial source")
    tip = git(repo, "rev-parse", "HEAD")
    index = HistoryIndex(tmp_path / "history.sqlite", GitReader(repo))
    report = index.symbol_history("HEAD", "py://consumer:consume", path="consumer.py")
    assert report.coverage == "partial"
    assert {o.revision for o in report.occurrences} == {prior, tip}
    assert report.changed_commits == [prior]
    assert tip not in {event.child for event in report.events}
    reasons = {gap.reason for gap in report.diagnostics if gap.sha == tip}
    assert any("snapshot.skipped (large.sql)" in reason for reason in reasons)
    assert any("python.syntax (broken.py)" in reason for reason in reasons)
    assert all(e.certainty == Certainty.CONFIRMED for o in report.occurrences for e in o.evidence)
    assert index.symbol_history("HEAD", report.symbol, path="consumer.py") == report


def test_permanent_binary_and_encoding_gaps_are_cached(repository, tmp_path, monkeypatch):
    repo, _, _ = repository
    (repo / "source.py").write_text("def record(): return 1", encoding="utf-8")
    (repo / "binary.py").write_bytes(b"fixture\0")
    (repo / "encoded.java").write_bytes(b"\xff\xfe")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Immutable source coverage gaps")
    reader = GitReader(repo)
    index = HistoryIndex(tmp_path / "cached.sqlite", reader)
    cold = index.symbol_history("main", "py://source:record")
    reasons = {item.reason for item in cold.diagnostics}
    assert cold.coverage == "partial" and cold.occurrences
    assert any("snapshot.binary (binary.py)" in reason for reason in reasons)
    assert any("snapshot.encoding (encoded.java)" in reason for reason in reasons)

    def unexpected(*args):
        raise AssertionError("Permanent coverage gaps must reuse the immutable cache")

    monkeypatch.setattr("impactanalyser.history.source_query.read_snapshot", unexpected)
    assert index.symbol_history("main", cold.symbol) == cold


def test_retryable_git_object_gap_can_recover_at_the_same_tip(repository, tmp_path, monkeypatch):
    repo, _, _ = repository
    (repo / "source.py").write_text("def record(): return 1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Source")
    reader = GitReader(repo)
    index = HistoryIndex(tmp_path / "retry.sqlite", reader)
    symbol = "py://source:record"

    def unavailable(oid):
        raise HistoryError("Fixture object unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(reader, "raw_blob", unavailable)
        partial = index.symbol_history("main", symbol)
    assert partial.coverage == "partial" and not partial.occurrences
    assert any("snapshot.git_object (source.py)" in gap.reason for gap in partial.diagnostics)
    recovered = index.symbol_history("main", symbol)
    assert recovered.coverage == "complete"
    assert recovered.head_sha == partial.head_sha and recovered.occurrences
    assert recovered.change_frequency == 1
