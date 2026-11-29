"""Canonical identifier helpers. Adapters own dialect-aware normalization."""

from urllib.parse import quote


def _segment(value: str) -> str:
    return quote(value, safe="._-$:{}")


def oracle_identifier(value: str, *, quoted: bool = False) -> str:
    """Oracle unquoted identifiers fold to uppercase; quoted ones preserve case."""
    return value if quoted else value.upper()


def postgres_identifier(value: str, *, quoted: bool = False) -> str:
    """PostgreSQL unquoted identifiers fold to lowercase; quoted ones preserve case."""
    return value if quoted else value.lower()


def oracle_object_id(schema: str, object_name: str, *, object_type: str = "table") -> str:
    return f"oracle://{_segment(oracle_identifier(schema))}/{_segment(oracle_identifier(object_name))}/{_segment(object_type)}"


def postgres_object_id(schema: str, object_name: str, *, object_type: str = "table") -> str:
    return f"pg://{_segment(postgres_identifier(schema))}/{_segment(postgres_identifier(object_name))}/{_segment(object_type)}"


def python_symbol_id(module: str, qualified_name: str) -> str:
    return f"py://{_segment(module)}:{_segment(qualified_name)}"


def api_operation_id(method: str, path: str) -> str:
    return f"api://{_segment(method.upper())}:{path}"


def oracle_column_id(schema: str, table: str, column: str) -> str:
    return (
        f"oracle://{_segment(oracle_identifier(schema))}/"
        f"{_segment(oracle_identifier(table))}/column/{_segment(oracle_identifier(column))}"
    )


def postgres_column_id(schema: str, table: str, column: str) -> str:
    return (
        f"pg://{_segment(postgres_identifier(schema))}/"
        f"{_segment(postgres_identifier(table))}/column/{_segment(postgres_identifier(column))}"
    )
