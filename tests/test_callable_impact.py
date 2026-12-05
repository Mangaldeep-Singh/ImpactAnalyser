import json
from pathlib import Path

import pytest
from conftest import git
from typer.testing import CliRunner

from impactanalyser.cli.main import app
from impactanalyser.history.callers import lookup_callers
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.snapshot import SourceSnapshot, read_snapshot
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.python.adapter import analyze_python

PYTHON = {
    "src/merchant/db.py": "def fetch_merchant_exposure(merchant_id):\n    return 1\n",
    "src/merchant/service.py": (
        "from .db import fetch_merchant_exposure as fetch\n\n"
        "class InvoicingService:\n"
        "    def get_exposure(self, merchant_id):\n"
        "        return fetch(merchant_id=merchant_id)\n"
        "    def preview(self, merchant_id):\n"
        "        return self.get_exposure(merchant_id)\n"
    ),
    "src/merchant/router.py": (
        "from .service import InvoicingService as Service\n\n"
        "def get_exposure_handler(merchant_id):\n"
        "    service = Service()\n"
        "    return service.get_exposure(merchant_id)\n"
    ),
}
ORACLE = {
    "audit.pks": (
        "CREATE OR REPLACE PACKAGE CORE_LEDGER.PKG_AUDIT_LOGGER AS\n"
        "    PROCEDURE LOG_EVENT(event_id NUMBER);\nEND PKG_AUDIT_LOGGER;\n/\n"
    ),
    "audit.pkb": (
        "CREATE OR REPLACE PACKAGE BODY CORE_LEDGER.PKG_AUDIT_LOGGER AS\n"
        "    PROCEDURE LOG_EVENT(event_id NUMBER) IS\n"
        "    BEGIN\n        IF event_id > 0 THEN NULL; END IF;\n"
        "    END LOG_EVENT;\nEND PKG_AUDIT_LOGGER;\n/\n"
    ),
    "settlement.pkb": (
        "CREATE OR REPLACE PACKAGE BODY CORE_LEDGER.PKG_SETTLEMENT AS\n"
        "    PROCEDURE SETTLE(event_id NUMBER) IS\n    BEGIN\n"
        "        CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT(event_id);\n"
        "        EXECUTE IMMEDIATE 'CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT(0)';\n"
        "    END SETTLE;\nEND PKG_SETTLEMENT;\n/\n"
    ),
    "close.pls": (
        "CREATE OR REPLACE PROCEDURE CORE_LEDGER.CLOSE_DAY IS\n"
        "BEGIN\n    CORE_LEDGER.PKG_SETTLEMENT.SETTLE(1);\nEND;\n/\n"
    ),
    "job.py": (
        "def record(cur):\n"
        "    cur.callproc('CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT', [1])\n"
        "    cur.execute('BEGIN CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT(2); END;')\n"
    ),
}


def _snapshot(sources):
    results = tuple(
        analyze_python(source, Path(file)) if file.endswith(".py") else analyze_oracle(source, file)
        for file, source in sources.items()
    )
    return SourceSnapshot(link_adapters(results), results, (), sources)


@pytest.mark.parametrize(("replacement", "rule"), [
    ("def fetch_merchant_exposure(merchant_id):\n    return 3\n", "CALLABLE_BODY_CHANGED"),
    ("def renamed(merchant_id):\n    return 1\n", "CALLABLE_REMOVED"),
    ("", "CALLABLE_REMOVED"),
])
def test_python_callable_impact_traces_surviving_callers(replacement, rule):
    base = _snapshot(PYTHON)
    head = _snapshot({**PYTHON, "src/merchant/db.py": replacement})
    findings, _ = compare_sources(base, head)
    by_caller = {finding["consumer_id"]: finding for finding in findings}
    assert set(by_caller) == {
        "py://merchant.service:InvoicingService.get_exposure",
        "py://merchant.service:InvoicingService.preview",
        "py://merchant.router:get_exposure_handler",
    }
    first = by_caller["py://merchant.service:InvoicingService.get_exposure"]
    assert first["certainty"] == ("inferred" if rule == "CALLABLE_BODY_CHANGED" else "confirmed")
    assert all(f["rule_id"] == rule for f in findings)
    route = by_caller["py://merchant.router:get_exposure_handler"]
    assert route["certainty"] == "inferred"
    assert {
        (item["file"], item["line"]) for item in route["evidence"] if item["revision"] == "head"
    } >= {("src/merchant/service.py", 5), ("src/merchant/router.py", 5)}
    edge = next(
        edge for edge in base.linked.edges if edge.target_id == "py://merchant.db:fetch_merchant_exposure"
        and edge.relationship == "calls"
    )
    assert edge.metadata["call_shape"] == {
        "positional_count": 0, "keywords": ["merchant_id"], "starred": False,
        "double_starred": False, "bound_receiver": False,
    }


def test_python_comments_line_shifts_and_non_surviving_callers():
    shifted = "\n# Comments\n" + PYTHON["src/merchant/db.py"].replace("return 1", "return ( 1 )")
    findings, _ = compare_sources(_snapshot(PYTHON), _snapshot({
        **PYTHON, "src/merchant/db.py": shifted,
    }))
    assert not findings
    edited = dict(PYTHON)
    edited["src/merchant/db.py"] = ""
    edited["src/merchant/service.py"] = "class InvoicingService:\n    def get_exposure(self): pass"
    findings, _ = compare_sources(_snapshot(PYTHON), _snapshot(edited))
    assert not [f for f in findings if f["target_id"] == "py://merchant.db:fetch_merchant_exposure"]


def test_python_dynamic_dispatch_and_ambiguous_subproject_target():
    files = {
        "src/cli.py": "from service import perform\nperform()\ngetattr(obj, action)()\n",
        "apps/first/src/service.py": "def perform(): pass\n",
        "apps/second/src/service.py": "def perform(): pass\n",
    }
    snap = _snapshot(files).linked
    assert not [edge for edge in snap.edges if edge.relationship == "calls"]
    assert any(
        item.reason == "ambiguous" and item.reference.evidence[0].rule_id == "python.call"
        for item in snap.diagnostics
    )
    assert any(item.evidence[0].line == 3 for item in snap.boundaries)


@pytest.mark.parametrize("remove", [False, True])
def test_oracle_package_body_stays_source_linked_despite_dynamic_unknown(remove):
    updated = ORACLE["audit.pkb"].replace("event_id > 0", "event_id > 5")
    if remove:
        updated = updated.replace("LOG_EVENT", "RENAMED_EVENT")
    findings, issues = compare_sources(
        _snapshot(ORACLE), _snapshot({**ORACLE, "audit.pkb": updated})
    )
    actual = {finding["consumer_id"]: finding for finding in findings}
    settlement = "oracle://CORE_LEDGER/PKG_SETTLEMENT/package_body/procedure/SETTLE"
    assert set(actual) == {settlement, "oracle://CORE_LEDGER/CLOSE_DAY/procedure", "py://job:record"}
    rule = "CALLABLE_REMOVED" if remove else "CALLABLE_BODY_CHANGED"
    assert actual[settlement]["rule_id"] == rule
    assert actual[settlement]["certainty"] == ("confirmed" if remove else "inferred")
    assert any(
        item["file"] == "settlement.pkb" and item["line"] == 4 and item["revision"] == "head"
        for item in actual[settlement]["evidence"]
    )
    assert any(issue.rule_id == "oracle.dynamic_sql" and issue.line == 5 for issue in issues)


def test_oracle_remote_calls_do_not_link():
    source = ORACLE["settlement.pkb"].replace("LOG_EVENT(event_id)", "LOG_EVENT@ARCHIVE(event_id)")
    snap = _snapshot({**ORACLE, "settlement.pkb": source}).linked
    assert any(b.evidence[0].rule_id == "oracle.database_link" for b in snap.boundaries)
    assert not [
        edge for edge in snap.edges
        if edge.relationship == "calls" and "PKG_SETTLEMENT" in edge.source_id
    ]


def test_oracle_quoted_call_targets_preserve_exact_name():
    source = '''
CREATE PROCEDURE CORE_LEDGER."recordEvent" IS BEGIN NULL; END;
/
CREATE PROCEDURE CORE_LEDGER.RECORDEVENT IS BEGIN NULL; END;
/
CREATE PROCEDURE CORE_LEDGER.DISPATCH IS
BEGIN
    CORE_LEDGER."recordEvent";
    CORE_LEDGER.recordEvent;
END;
/
'''
    snap = _snapshot({"calls.pls": source}).linked
    assert {
        (edge.target_id, edge.evidence[0].line)
        for edge in snap.edges
        if edge.relationship == "calls"
    } == {
        ("oracle://CORE_LEDGER/recordEvent/procedure", 8),
        ("oracle://CORE_LEDGER/RECORDEVENT/procedure", 9),
    }


def test_python_disallows_calls_before_definition_and_shadowed_members():
    source = """target()
def target(): pass
target()
class Example:
    def __init__(self, fn):
        self.shadowed = fn
    def shadowed(self): pass
    def direct(self): pass
    def run(self):
        self.shadowed()
        self.direct()
"""
    linked = _snapshot({"calls.py": source}).linked
    assert {
        (edge.target_id, edge.evidence[0].line)
        for edge in linked.edges
        if edge.relationship == "calls"
    } == {("py://calls:target", 3), ("py://calls:Example.direct", 11)}
    assert any(boundary.evidence[0].line == 10 for boundary in linked.boundaries)


def test_oracle_private_members_and_static_calls_inside_views():
    snap = _snapshot(
        {
            "package.pks": "CREATE PACKAGE HR.PKG AS PROCEDURE PUB; END;\n/",
            "package.pkb": """CREATE PACKAGE BODY HR.PKG AS
PROCEDURE HIDDEN IS BEGIN NULL; END;
PROCEDURE PUB IS BEGIN HIDDEN; END;
END;
/""",
            "external.pls": """CREATE PROCEDURE HR.BATCH IS
BEGIN
    HR.PKG.HIDDEN();
    HR.PKG.PUB();
END;
/""",
            "score.pls": (
                "CREATE FUNCTION HR.SCORE(x NUMBER) RETURN NUMBER IS BEGIN RETURN x; END;\n/"
            ),
            "oracle/view.sql": (
                "CREATE VIEW HR.SCORES AS SELECT\n"
                "    HR.SCORE(j.id), HR.SCORE@ARCHIVE(j.id)\n"
                "FROM HR.JOBS j;"
            ),
        }
    ).linked
    edges = {
        (edge.source_id, edge.target_id, edge.evidence[0].line)
        for edge in snap.edges
        if edge.relationship == "calls"
    }
    assert edges == {
        (
            "oracle://HR/PKG/package_body/procedure/PUB",
            "oracle://HR/PKG/package_body/procedure/HIDDEN",
            3,
        ),
        ("oracle://HR/BATCH/procedure", "oracle://HR/PKG/package_body/procedure/PUB", 4),
        ("oracle://HR/SCORES/view", "oracle://HR/SCORE/function", 2),
    }
    assert any(item.evidence[0].rule_id == "oracle.database_link" for item in snap.boundaries)


def test_callers_cli_reads_committed_python_and_oracle_paths(repository):
    repo, _, _ = repository
    for file, source in {**PYTHON, **ORACLE}.items():
        path = repo / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "callable fixture")
    (repo / "audit.pkb").write_text("Uncommitted content", encoding="utf-8")
    status = git(repo, "status", "--porcelain")
    runner = CliRunner()
    for symbol, expected in [
        ("fetch_merchant_exposure", "py://merchant.router:get_exposure_handler"),
        ("CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT", "oracle://CORE_LEDGER/CLOSE_DAY/procedure"),
    ]:
        args = ["callers", symbol, "--repo", str(repo), "--ref", "main", "--format", "json"]
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        report = json.loads(result.output)
        caller = next(item for item in report["callers"] if item["caller_id"] == expected)
        assert len(caller["hops"]) == 2
        assert report["commit_sha"] == git(repo, "rev-parse", "HEAD")
        assert report == lookup_callers(repo, symbol).model_dump(mode="json")
    bad = runner.invoke(app, ["callers", "missing", "--repo", str(repo)])
    assert bad.exit_code == 1
    assert "Callable not found" in bad.output and "Traceback" not in bad.output
    assert git(repo, "status", "--porcelain") == status
    assert read_snapshot(GitReader(repo), git(repo, "rev-parse", "HEAD")).sources["audit.pkb"]
