from pathlib import Path

import pytest

from impactanalyser.core.models import AdapterResult
from impactanalyser.scanners.openapi.adapter import analyze_openapi
from impactanalyser.scanners.python.adapter import analyze_python


def test_python_adapter():
    source = """import requests
from sqlalchemy import text
FIND_SQL = "SELECT id FROM customers"
class Order(Base):
    __tablename__ = "orders"
    customer_id = Column(ForeignKey("customers.id"))
@router.get("/orders")
def load(cur, segment):
    cur.execute("SELECT id FROM orders")
    cur.execute(text("SELECT id FROM customers"))
    cur.execute(f"SELECT {segment}")
    requests.get("/orders")
"""
    result = analyze_python(source, Path("src/app/order.py"))
    assert AdapterResult.model_validate_json(result.model_dump_json()) == result
    assert {"py://app.order:load", "api://GET:/orders"} <= {node.id for node in result.nodes}
    targets = {(ref.symbol, ref.evidence[0].line) for ref in result.references}
    assert {
        ("requests", 1),
        ("sqlalchemy.text", 2),
        ("SELECT id FROM customers", 3),
        ("customers.id", 6),
        ("SELECT id FROM orders", 9),
        ("SELECT id FROM customers", 10),
        ("api://GET:/orders", 12),
    } <= targets
    assert any(ref.source_id == "py://app.order:load" for ref in result.references)
    assert [(b.evidence[0].rule_id, b.evidence[0].line) for b in result.boundaries] == [
        ("python.sql_dynamic", 11)
    ]


def test_python_malformed_and_inert():
    assert analyze_python("def x(", Path("broken.py")).boundaries
    result = analyze_python('raise Exception("never executed")', Path("inert.py"))
    assert not result.boundaries and not result.references


def test_openapi_yaml_and_property_references():
    source = """openapi: 3.1.0
paths:
  /orders/{id}:
    get:
      responses:
        '200':
          $ref: '#/components/schemas/Order'
components:
  schemas:
    Order:
      properties:
        customer:
          $ref: '#/components/schemas/Customer'
    Customer: {}
"""
    result = analyze_openapi(source, "spec.yaml")
    assert {"api://GET:/orders/{id}", "api://schema/Order/property/customer"} <= {
        node.id for node in result.nodes
    }
    assert [ref.evidence[0].line for ref in result.references] == [7, 13]
    assert result.edges


@pytest.mark.parametrize("source", ["[", "openapi: 2.0", "openapi: 3.0.1\npaths: []"])
def test_openapi_malformed_or_unsupported(source):
    assert analyze_openapi(source, "spec.yaml").boundaries


def test_openapi_json_external_reference_is_not_expanded():
    spec = '{"openapi":"3.0.3","paths":{"/x":{"get":{"$ref":"http://example.invalid"}}}}'
    result = analyze_openapi(spec, "spec.json")
    assert [node.id for node in result.nodes] == ["api://GET:/x"]
    assert result.boundaries[0].evidence[0].rule_id == "openapi.ref_external"


def test_review_python_nested_scope_and_orm():
    source = """class A:
    class Row:
        __tablename__ = "a"
        def load(self):
            import requests
class B:
    class Row:
        __tablename__ = "b"
"""
    result = analyze_python(source, Path("models.py"))
    ids = {n.id for n in result.nodes if n.node_type == "orm_table"}
    assert ids == {"py://models:A.Row.%3Ctable%3E", "py://models:B.Row.%3Ctable%3E"}
    assert next(ref for ref in result.references if ref.symbol == "requests").source_id == (
        "py://models:A.Row.load"
    )


def test_review_openapi_operation_key_and_ref_kind():
    result = analyze_openapi(
        "openapi: 3.0.0\npaths:\n  /x:\n    get:\n"
        "      responses: {'400': {$ref: '#/components/responses/Error'}}\n",
        "spec.yaml",
    )
    assert result.nodes[0].source_line == 4
    assert not result.references and result.boundaries
    assert analyze_openapi('{openapi: "3.0.0", paths: {}}', "bad.json").boundaries


def test_python_http_url_keeps_path_and_host_hint():
    result = analyze_python('httpx.get("https://orders.invalid/bills?page=2")', Path("client.py"))
    (reference,) = result.references
    assert reference.symbol == "api://GET:/bills"
    assert reference.qualifier == "orders.invalid"
