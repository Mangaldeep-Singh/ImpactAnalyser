"""Canonical identifier helpers. Adapters own dialect-aware normalization."""

import re
from urllib.parse import quote

_ORACLE_PART = r'(?:"(?:[^"]|"")+"|[A-Za-z][\w$#]*)'
_ORACLE_QUALIFIED = re.compile(rf"\s*{_ORACLE_PART}(?:\s*\.\s*{_ORACLE_PART}){{0,2}}\s*")


def _segment(value: str) -> str:
    return quote(value, safe="._-$:{}")


def ml_symbol_id(kind: str, *parts: str) -> str:
    """Keep case-sensitive ML names and encode each identity component."""
    return f"ml://{kind}/" + "/".join(quote(part, safe="") for part in parts)


def oracle_identifier(value: str, *, quoted: bool = False) -> str:
    """Oracle unquoted identifiers fold to uppercase; quoted ones preserve case."""
    return value if quoted else value.upper()


def oracle_qualified_name(value: str) -> tuple[str, ...]:
    """Normalize a one- to three-part Oracle name, retaining quoted spelling."""
    if not _ORACLE_QUALIFIED.fullmatch(value):
        return ()
    return tuple(
        part[1:-1].replace('""', '"') if part.startswith('"') else oracle_identifier(part)
        for part in re.findall(_ORACLE_PART, value)
    )


def postgres_identifier(value: str, *, quoted: bool = False) -> str:
    """PostgreSQL unquoted identifiers fold to lowercase; quoted ones preserve case."""
    return value if quoted else value.lower()


def database_identifier(value: str, dialect: str, *, quoted: bool = False) -> str:
    """Preserve spelling where database collation or filesystem rules are unknown."""
    if dialect == "oracle":
        return oracle_identifier(value, quoted=quoted)
    if dialect in {"pg", "postgres"}:
        return postgres_identifier(value, quoted=quoted)
    return value


def _database_id(
    dialect: str,
    schema: str,
    name: str,
    tail: str,
    quoted: tuple[bool, bool],
) -> str:
    return (
        f"{dialect}://{_segment(database_identifier(schema, dialect, quoted=quoted[0]))}/"
        f"{_segment(database_identifier(name, dialect, quoted=quoted[1]))}/{tail}"
    )


def database_object_id(
    dialect: str,
    schema: str,
    name: str,
    *,
    object_type: str = "table",
    quoted: tuple[bool, bool] = (False, False),
) -> str:
    scheme = "pg" if dialect == "postgres" else dialect
    return _database_id(scheme, schema, name, _segment(object_type), quoted)


def database_column_id(
    dialect: str,
    schema: str,
    table: str,
    column: str,
    *,
    quoted: tuple[bool, bool, bool] = (False, False, False),
) -> str:
    name = _segment(database_identifier(column, dialect, quoted=quoted[2]))
    scheme = "pg" if dialect == "postgres" else dialect
    return _database_id(scheme, schema, table, f"column/{name}", (quoted[0], quoted[1]))


def oracle_object_id(
    schema: str,
    object_name: str,
    *,
    object_type: str = "table",
    quoted: tuple[bool, bool] = (False, False),
) -> str:
    return _database_id("oracle", schema, object_name, _segment(object_type), quoted)


def postgres_object_id(
    schema: str,
    object_name: str,
    *,
    object_type: str = "table",
    quoted: tuple[bool, bool] = (False, False),
) -> str:
    return _database_id("pg", schema, object_name, _segment(object_type), quoted)


def python_symbol_id(module: str, qualified_name: str) -> str:
    return f"py://{_segment(module)}:{_segment(qualified_name)}"


def java_symbol_id(
    owner: str, method: str | None = None, descriptor: tuple[str, ...] | None = None,
) -> str:
    identity = f"java://{_segment(owner)}"
    if method is None:
        return identity
    signature = (
        "(" + ",".join(_segment(part) for part in descriptor) + ")"
        if descriptor is not None
        else ""
    )
    return f"{identity}#{_segment(method)}{signature}"


def ecmascript_symbol_id(language: str, module: str, qualified_name: str) -> str:
    scheme = "ts" if language == "typescript" else "js"
    return f"{scheme}://{_segment(module)}:{_segment(qualified_name)}"


def api_operation_id(method: str, path: str) -> str:
    return f"api://{_segment(method.upper())}:{path}"


def oracle_column_id(
    schema: str,
    table: str,
    column: str,
    *,
    quoted: tuple[bool, bool, bool] = (False, False, False),
) -> str:
    name = _segment(oracle_identifier(column, quoted=quoted[2]))
    return _database_id("oracle", schema, table, f"column/{name}", (quoted[0], quoted[1]))


def postgres_column_id(
    schema: str,
    table: str,
    column: str,
    *,
    quoted: tuple[bool, bool, bool] = (False, False, False),
) -> str:
    name = _segment(postgres_identifier(column, quoted=quoted[2]))
    return _database_id("pg", schema, table, f"column/{name}", (quoted[0], quoted[1]))
