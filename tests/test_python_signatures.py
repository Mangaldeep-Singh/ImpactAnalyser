from pathlib import Path

import pytest

from impactanalyser.history.impact import compare_sources
from impactanalyser.history.models import BlastRadius, ImpactFinding
from impactanalyser.history.snapshot import SourceSnapshot
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.python.adapter import analyze_python


def snapshot(**sources):
    files = {f"{module}.py": source for module, source in sources.items()}
    results = tuple(analyze_python(source, Path(file)) for file, source in files.items())
    return SourceSnapshot(link_adapters(results), results, (), files)


def analyze(old, new, caller, head_caller=None):
    base = snapshot(service=old, consumer=caller)
    head = snapshot(service=new, consumer=caller if head_caller is None else head_caller)
    graph = BlastRadius(nodes=[], edges=[], paths=[])
    raw, _ = compare_sources(base, head, blast_radius=graph)
    findings = [ImpactFinding.model_validate(item) for item in raw]
    return [item for item in findings if item.finding_kind == "python_signature_break"], graph


def definition(signature):
    return f"def process({signature}):\n    return 1\n"


def test_signature_metadata_preserves_kinds_defaults_and_id():
    linked = snapshot(
        service=definition("a, b=1, /, c=2, *values, d, e=3, **options")
    ).linked
    node = next(node for node in linked.nodes if node.id == "py://service:process")
    assert node.metadata["python_signature"]["parameters"] == [
        {"name": "a", "kind": "positional-only", "has_default": False},
        {"name": "b", "kind": "positional-only", "has_default": True},
        {"name": "c", "kind": "positional-or-keyword", "has_default": True},
        {"name": "values", "kind": "var-positional", "has_default": False},
        {"name": "d", "kind": "keyword-only", "has_default": False},
        {"name": "e", "kind": "keyword-only", "has_default": True},
        {"name": "options", "kind": "var-keyword", "has_default": False},
    ]


@pytest.mark.parametrize(("old", "new", "call"), [
    ("x", "x, required", "process(1)"),
    ("x", "x, *, required", "process(x=1)"),
    ("x, y", "x", "process(1, 2)"),
    ("x", "value", "process(x=1)"),
    ("x", "x, /", "process(x=1)"),
    ("x", "*, x", "process(1)"),
])
def test_proven_signature_violation_has_exact_head_evidence(old, new, call):
    source = f"from service import process\n\ndef entry():\n    return {call}\n"
    findings, graph = analyze(definition(old), definition(new), source)
    direct = next(item for item in findings if item.consumer_id == "py://consumer:entry")
    assert direct.certainty == "confirmed"
    assert any(
        item.revision == "head" and item.file == "consumer.py"
        and item.line == 4 and call in item.snippet
        for item in direct.evidence
    )
    assert len(graph.paths) == len(findings)


def test_new_incompatible_call_in_surviving_consumer_has_head_only_hop():
    base = "from service import process\n\ndef entry():\n    return 0\n"
    head = base.replace("return 0", "return process(1)")
    findings, graph = analyze(definition("x"), definition("x, *, flag"), base, head)
    assert [(item.consumer_id, item.certainty) for item in findings] == [
        ("py://consumer:entry", "confirmed"),
    ]
    assert len(graph.edges) == 1
    assert {item.revision for item in graph.edges[0].evidence} == {"head"}
    assert {item.revision for item in findings[0].evidence} == {"base", "head"}


@pytest.mark.parametrize(("old", "new", "call"), [
    ("x", "x, extra=0", "process(1)"),
    ("x", "new", "process(1)"),
    ("x, /", "new, /", "process(1)"),
    ("x, y", "x, *args", "process(1, 2)"),
    ("x=1", "renamed=1, **kwargs", "process(x=1)"),
    ("x=1, /", "x=1, /, **kwargs", "process()"),
    ("x=1, **kwargs", "x=1, /, **kwargs", "process(x=2)"),
])
def test_compatible_calls_have_no_signature_finding(old, new, call):
    source = f"from service import process\n\ndef entry():\n    return {call}\n"
    assert not analyze(definition(old), definition(new), source)[0]


def test_unpacked_indirect_and_transitive_callers_are_inferred():
    caller = """from service import process

def direct():
    return process(1)

def unpacked(args, kwargs):
    return process(*args, **kwargs)

def indirect():
    callback = process
    return callback(1)

def route():
    return direct()
"""
    findings, graph = analyze(definition("x"), definition("x, *, required"), caller)
    callers = {item.consumer_id: item.certainty for item in findings}
    assert callers == {
        "py://consumer:direct": "confirmed",
        "py://consumer:indirect": "inferred",
        "py://consumer:route": "inferred",
        "py://consumer:unpacked": "inferred",
    }
    path = next(item for item in graph.paths if item.consumer_id == "py://consumer:route")
    assert len(path.edge_ids) == 2 and path.certainty == "inferred"


def test_head_witness_prefers_violating_call_and_ignores_preexisting_invalid_shape():
    caller = """from service import process

def mixed():
    process(1, 2)
    return process(1)

def always_invalid():
    return process()
"""
    findings, graph = analyze(definition("x, y=0"), definition("x"), caller)
    assert [item.consumer_id for item in findings] == ["py://consumer:mixed"]
    assert [item.line for item in graph.edges[0].evidence if item.revision == "head"] == [4]


def test_only_import_exposure_is_inferred_and_head_repair_clears_call():
    old, new = definition("x"), definition("x, required")
    findings, _ = analyze(old, new, "from service import process\n")
    assert [f.certainty for f in findings] == ["inferred"]
    caller = "from service import process\n\ndef entry(): return process(1)\n"
    assert not analyze(old, new, caller, caller.replace("process(1)", "process(1, 2)"))[0]


def test_explicit_and_bound_method_receivers_respect_descriptors():
    old = """class Service:
    def process(self, x): return 1
    @classmethod
    def from_key(cls, x): return 1
    @staticmethod
    def validate(x): return 1
    def workflow(self): return self.process(1)
    @classmethod
    def build(cls): return cls.from_key(1)
"""
    new = old.replace(", x)", ", x, required)").replace("validate(x)", "validate(x, required)")
    caller = """from service import Service
def entry():
    Service.process(Service(), 1)
    Service.from_key(1)
    Service.validate(1)
"""
    findings, _ = analyze(old, new, caller)
    assert {
        (item.target_id, item.consumer_id) for item in findings if item.certainty == "confirmed"
    } == {
        ("py://service:Service.process", "py://consumer:entry"),
        ("py://service:Service.process", "py://service:Service.workflow"),
        ("py://service:Service.from_key", "py://consumer:entry"),
        ("py://service:Service.from_key", "py://service:Service.build"),
        ("py://service:Service.validate", "py://consumer:entry"),
    }


def test_receiver_heuristic_and_unknown_decorator_never_confirm():
    old = """def decorate(func): return func

@decorate
def process(x): return 1

class Service:
    def run(self, x): return 1
"""
    new = old.replace("x)", "x, required)")
    caller = """from service import process, Service

def check():
    service = Service()
    service.run(1)
    return process(1)
"""
    findings, _ = analyze(old, new, caller)
    assert [item.certainty for item in findings] == ["inferred", "inferred"]
    assert {item.target_id for item in findings} == {
        "py://service:process", "py://service:Service.run",
    }
