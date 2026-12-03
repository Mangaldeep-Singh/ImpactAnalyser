from conftest import git

from impactanalyser.history.git_reader import GitReader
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

    from impactanalyser.core.models import Certainty, DependencyEdge, DependencyNode, EvidenceRecord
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
