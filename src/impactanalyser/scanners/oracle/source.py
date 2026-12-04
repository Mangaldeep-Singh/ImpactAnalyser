"""Conservative lexical Oracle declarations and PL/SQL coverage boundaries."""

import re
from pathlib import PurePosixPath
from urllib.parse import quote

from sqlglot import exp

from impactanalyser.core.identifiers import oracle_column_id, oracle_identifier, oracle_object_id
from impactanalyser.core.models import AdapterResult, Certainty
from impactanalyser.core.observations import Observations
from impactanalyser.core.sql_source import identifier, line_at, sql_statements

_ID = r'"(?:[^"]|"")+"|[A-Za-z][\w$#]*'
_NAME = rf"(?:{_ID})(?:\s*\.\s*(?:{_ID}))?"
_DECLARE = re.compile(
    rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:PUBLIC\s+)?"
    rf"(TABLE|VIEW|SYNONYM|TRIGGER|PACKAGE(?:\s+BODY)?|PROCEDURE|FUNCTION)\s+({_NAME})",
    re.I,
)
_ANCHOR = re.compile(rf"({_NAME}(?:\s*\.\s*(?:{_ID}))?)\s*%(ROWTYPE|TYPE)\b", re.I)
_LINK = re.compile(rf"@\s*({_NAME})", re.I)
_DYNAMIC = re.compile(
    r"\bEXECUTE\s+IMMEDIATE\b|\bDBMS_SQL\s*\."
    r"|\bOPEN\s+\w+\s+FOR\s+(?!SELECT\b|WITH\b)\w+",
    re.I,
)
_SUBPROGRAM = re.compile(rf"\b(PROCEDURE|FUNCTION)\s+({_ID})", re.I)
_LEX = re.compile(
    r"""\b(?:n?q)'(?:\[[\s\S]*?\]|\{[\s\S]*?\}|\([\s\S]*?\)|<[\s\S]*?>|"""
    r"""(?P<delimiter>[^\s\[\{(<])[\s\S]*?(?P=delimiter))'|"""
    r""""(?:[^"]|"")*"|--[^\n]*|/\*[\s\S]*?\*/|'(?:[^']|'')*'""",
    re.IGNORECASE,
)


def _mask(source: str, *, quotes: bool) -> str:
    def replace(match: re.Match[str]) -> str:
        if match[0].startswith('"') and not quotes:
            return match[0]
        return "".join("\n" if c == "\n" else " " for c in match[0])

    return _LEX.sub(replace, source)


def _parts(value: str) -> list[tuple[str, bool]]:
    return [
        (p[1:-1].replace('""', '"'), True) if p.startswith('"') else (p, False)
        for p in re.findall(_ID, value)
    ]


def analyze_oracle(source: str, file: str, default_schema: str | None = None) -> AdapterResult:
    out = Observations("oracle", file, source)
    masked = _mask(source, quotes=False)
    keywords = _mask(source, quotes=True)
    owner = out.node(
        f"oracle://source/{quote(file, safe='')}", file, "oracle_source", 1, "oracle.source"
    )
    declarations = list(_DECLARE.finditer(masked))
    for index, match in enumerate(declarations):
        if not keywords[match.start() :].upper().startswith("CREATE"):
            continue
        kind = "_".join(match[1].lower().split())
        parts = _parts(match[2])
        (name, quoted) = parts[-1]
        schema, schema_q = parts[0] if len(parts) == 2 else (default_schema, False)
        line = source.count("\n", 0, match.start()) + 1
        if schema is None:
            out.reference(
                owner,
                oracle_identifier(name, quoted=quoted),
                kind,
                line,
                "oracle.schema_unresolved",
            )
            out.unknown(line, "oracle.schema_unresolved", "Declaration has no known schema")
            continue
        node = out.node(
            oracle_object_id(schema, name, object_type=kind, quoted=(schema_q, quoted)),
            oracle_identifier(name, quoted=quoted),
            kind,
            line,
            "oracle.declaration",
        )
        if kind in {"package", "package_body"}:
            end = declarations[index + 1].start() if index + 1 < len(declarations) else len(source)
            for subprogram in _SUBPROGRAM.finditer(masked, match.end(), end):
                if keywords[subprogram.start()] == " ":
                    continue
                member, member_q = _parts(subprogram[2])[0]
                member = oracle_identifier(member, quoted=member_q)
                at = source.count("\n", 0, subprogram.start()) + 1
                member_kind = subprogram[1].lower()
                member_id = out.node(
                    f"{node}/{member_kind}/{quote(member, safe='')}",
                    member,
                    member_kind,
                    at,
                    "oracle.package_member",
                )
                out.link(node, member_id, "contains", at, "oracle.package_member")
        if kind == "table":
            end = _table_end(masked, match.end())
            for _, _, stmt in sql_statements(source[match.start() : end], "oracle"):
                if not isinstance(stmt, exp.Create) or not isinstance(stmt.this, exp.Schema):
                    out.unknown(line, "oracle.table_unsupported", "Table definition not parsed")
                    continue
                for col in stmt.this.find_all(exp.ColumnDef):
                    column, column_q = identifier(col.this)
                    at = line_at(col, line)
                    col_id = out.node(
                        oracle_column_id(schema, name, column, quoted=(schema_q, quoted, column_q)),
                        oracle_identifier(column, quoted=column_q),
                        "column",
                        at,
                        "oracle.column",
                    )
                    out.link(node, col_id, "contains", at, "oracle.column")
        if kind == "synonym":
            tail = masked[match.end() : _table_end(masked, match.end())]
            target = re.fullmatch(rf"\s+FOR\s+({_NAME})\s*", tail, re.I)
            if target:
                certainty = (
                    Certainty.CONFIRMED if len(_parts(target[1])) == 2 else Certainty.INFERRED
                )
                out.reference(node, target[1], "table", line, "oracle.synonym", certainty=certainty)
            else:
                out.unknown(line, "oracle.synonym_indirect", "Synonym target requires metadata")
        if kind == "view":
            tail = source[match.end() : _table_end(masked, match.end())]
            body = re.match(r"\s+AS\s+", tail, re.I)
            if not body or not _query(
                out, node, tail[body.end() :], 1 + source.count("\n", 0, match.end() + body.end())
            ):
                out.unknown(line, "oracle.indirect_body", "View body needs further analysis")
        if kind == "trigger":
            out.unknown(line, "oracle.indirect_body", "View or trigger body needs further analysis")
    for pattern, rule, kind in (
        (_ANCHOR, "oracle.anchor", "column"),
        (_LINK, "oracle.database_link", "database_link"),
    ):
        for match in pattern.finditer(masked):
            if not keywords[match.end() - len(match[0]) : match.end()].strip():
                continue
            line = source.count("\n", 0, match.start()) + 1
            if pattern is _ANCHOR and match[2].upper() == "ROWTYPE":
                target_kind = "table"
            else:
                target_kind = kind
            parts = _parts(match[1])
            explicit = pattern is _ANCHOR and len(parts) == (2 if target_kind == "table" else 3)
            out.reference(
                owner,
                match[1],
                target_kind,
                line,
                rule,
                certainty=Certainty.CONFIRMED if explicit else Certainty.INFERRED,
            )
            if pattern is _LINK:
                out.unknown(line, rule, "Remote database link cannot be resolved from source")
    for line in sorted({1 + source.count("\n", 0, m.start()) for m in _DYNAMIC.finditer(keywords)}):
        out.unknown(
            line,
            "oracle.dynamic_sql",
            "Dynamic SQL or concatenation target is not statically resolved",
        )
    simple_query = not declarations and _query(out, owner, source, 1)
    if (
        keywords.strip()
        and not simple_query
        and (
            PurePosixPath(file).suffix.lower() in {".pks", ".pkb", ".pls"}
            or re.search(
                r"\b(?:PACKAGE|PROCEDURE|FUNCTION|BEGIN|DECLARE|TRIGGER)\b", keywords, re.I
            )
            or not _DECLARE.match(masked.lstrip())
        )
    ):
        offset = len(keywords) - len(keywords.lstrip())
        out.unknown(
            source.count("\n", 0, offset) + 1,
            "oracle.partial_grammar",
            "Body or statements outside the supported Oracle declaration subset",
        )
    elif keywords.strip() and not simple_query:
        for start, text, _ in sql_statements(source, "oracle"):
            if not _DECLARE.match(_mask(text, quotes=False)):
                out.unknown(start, "oracle.unsupported_statement", "Unsupported Oracle statement")
    return out.result()


def _query(out: Observations, owner: str, source: str, start: int) -> bool:
    parsed = list(sql_statements(source, "oracle"))
    if len(parsed) != 1:
        return False
    line, _, select = parsed[0]
    if not isinstance(select, exp.Select):
        return False
    if any(select.find_all(exp.CTE, exp.Subquery)):
        return False
    offset = start + line - 1
    aliases: dict[str, list[str]] = {}
    relations = []
    for table in select.find_all(exp.Table):
        if not table.db or table.catalog or "@" in table.sql(dialect="oracle"):
            continue
        raw = f"{table.args['db'].sql(dialect='oracle')}.{table.this.sql(dialect='oracle')}"
        alias = table.args.get("alias")
        key, quoted = identifier(alias.this if alias else table.this)
        aliases.setdefault(oracle_identifier(key, quoted=quoted), []).append(raw)
        relations.append(raw)
        out.reference(
            owner,
            raw,
            "table",
            line_at(table, offset),
            "oracle.view_relation",
            certainty=Certainty.CONFIRMED,
        )
    for col in select.find_all(exp.Column):
        part, quoted = identifier(col.args.get("table"))
        choices = aliases.get(oracle_identifier(part, quoted=quoted), []) if part else relations
        if (
            len(choices) == 1
            and not col.catalog
            and not col.db
            and isinstance(col.this, exp.Identifier)
        ):
            raw = f"{choices[0]}.{col.this.sql(dialect='oracle')}"
            out.reference(
                owner,
                raw,
                "column",
                line_at(col, offset),
                "oracle.view_relation",
                certainty=Certainty.CONFIRMED,
            )
    return bool(relations)


def _table_end(masked: str, start: int) -> int:
    structural = _mask(masked, quotes=True)
    end = structural.find(";", start)
    return end if end >= 0 else len(masked)
