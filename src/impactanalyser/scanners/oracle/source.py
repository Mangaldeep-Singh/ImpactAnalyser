"""Conservative lexical Oracle declarations and PL/SQL coverage boundaries."""

import re
from hashlib import sha256
from pathlib import PurePosixPath
from urllib.parse import quote

from sqlglot import exp

from impactanalyser.core.identifiers import (
    oracle_column_id,
    oracle_identifier,
    oracle_object_id,
    oracle_qualified_name,
)
from impactanalyser.core.models import AdapterResult, Certainty
from impactanalyser.core.observations import Observations
from impactanalyser.core.sql_access import DML, READ, mutation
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
_CALL = re.compile(
    rf"(?<![\w$.#])((?:{_ID})(?:\s*\.\s*(?:{_ID})){{0,2}})"
    rf"\s*(?:@\s*{_NAME}\s*)?(?=\()",
    re.I,
)
_BARE_CALL = re.compile(
    rf"(?:\bBEGIN\b|\bTHEN\b|\bELSE\b|;)\s*(({_ID})(?:\s*\.\s*(?:{_ID})){{0,2}})\s*(?=;)",
    re.I,
)
_REGION_SQL = re.compile(
    r"(?:\b(?:BEGIN|THEN|ELSE|LOOP)\b|(?<=;))\s*((?:SELECT|INSERT|UPDATE|DELETE|MERGE)\b[^;]*);",
    re.I,
)
_NON_CALL = {
    "AS", "BEGIN", "CASE", "DISTINCT", "ELSE", "EXISTS", "FOR", "FROM", "IF", "IN", "INTO",
    "IS", "LOOP", "NOT", "ON", "OVER", "PARTITION", "RETURN", "SELECT", "THEN", "VALUES",
    "WHEN", "WHERE", "WHILE", "WITH",
}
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


def _token_digest(source: str) -> str:
    # Keep literals (including internal whitespace) and quoted names exact.
    tokens: list[str] = []
    offset = 0
    for match in _LEX.finditer(source):
        tokens.extend(re.findall(r"[\w$#]+|[^\s\w]", source[offset : match.start()].upper()))
        if not match[0].startswith(("--", "/*")):
            tokens.append(match[0])
        offset = match.end()
    tokens.extend(re.findall(r"[\w$#]+|[^\s\w]", source[offset:].upper()))
    return sha256(repr(tokens).encode()).hexdigest()


def _callable_region(
    out: Observations, masked: str, owner: str, start: int, end: int, *,
    schema: str, package: str = "",
) -> None:
    # Remove the declaration header before searching for executable calls.
    block = masked[start:end]
    depth = 0
    executable = False
    for part in re.finditer(r'"(?:[^"]|"")*"|\(|\)|;|\b(?:AS|IS|BEGIN|DECLARE)\b', block, re.I):
        token = part[0].upper()
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        elif depth == 0:
            if token == ";":
                return
            if token in {"AS", "IS", "BEGIN", "DECLARE"}:
                start += part.start()
                executable = True
                break
    if not executable:
        return
    block = masked[start:end]
    if package:
        terminal = list(re.finditer(rf"\bEND\s+({_ID})\s*;", block, re.I))
        if terminal:
            name, quoted = _parts(terminal[-1][1])[0]
            if oracle_identifier(name, quoted=quoted) == package:
                member_name = out.nodes[owner].name
                for match in terminal[:-1]:
                    name, quoted = _parts(match[1])[0]
                    if oracle_identifier(name, quoted=quoted) == member_name:
                        end = start + match.end()
                        break
                else:
                    end = start + terminal[-1].start()
                block = masked[start:end]
    out.nodes[owner].metadata["body_digest"] = _token_digest(out.source[start:end])
    # The masked text bounds SQL without interpreting literals or dynamic commands.
    for sql in _REGION_SQL.finditer(_mask(out.source[start:end], quotes=True)):
        sql_start, sql_end = sql.span(1)
        _query(
            out,
            owner,
            out.source[start + sql_start : start + sql_end],
            1 + out.source.count("\n", 0, start + sql_start),
        )
    for match in sorted(
        [*_CALL.finditer(block), *_BARE_CALL.finditer(block)], key=lambda item: item.start(1)
    ):
        at = start + match.start(1)
        raw = match[1]
        names = _parts(raw)
        identifiers = [oracle_identifier(value, quoted=quoted) for value, quoted in names]
        if (
            ("@" in match[0][len(raw):] and match.re is _CALL)
            or ("DBMS_SQL" in identifiers)
            or (len(names) == 1 and not names[0][1] and identifiers[0] in _NON_CALL)
            or re.search(
                r"\b(?:PROCEDURE|FUNCTION|INTO|UPDATE)\s*$",
                block[max(0, match.start(1) - 80) : match.start(1)], re.I,
            )
        ):
            continue
        line = 1 + out.source.count("\n", 0, at)
        out.reference(
            owner, raw, "oracle_callable", line, "oracle.call",
            certainty=Certainty.CONFIRMED if len(identifiers) == 3 else Certainty.INFERRED,
            metadata={"oracle_scope": [schema, package]},
        )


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
        end = declarations[index + 1].start() if index + 1 < len(declarations) else len(source)
        folded_schema = oracle_identifier(schema, quoted=schema_q)
        folded_name = oracle_identifier(name, quoted=quoted)
        if kind in {"procedure", "function", "trigger"}:
            out.nodes[node].metadata["oracle_callable"] = [folded_schema, folded_name]
            _callable_region(out, masked, node, match.end(), end, schema=folded_schema)
        if kind in {"package", "package_body"}:
            members = [
                member for member in _SUBPROGRAM.finditer(masked, match.end(), end)
                if keywords[member.start()] != " "
            ]
            for index_member, subprogram in enumerate(members):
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
                    oracle_callable=[folded_schema, folded_name, member],
                )
                out.link(node, member_id, "contains", at, "oracle.package_member")
                if kind == "package_body":
                    member_end = (
                        members[index_member + 1].start()
                        if index_member + 1 < len(members) else end
                    )
                    _callable_region(
                        out, masked, member_id, subprogram.end(), member_end,
                        schema=folded_schema, package=folded_name,
                    )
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
        for start, text, statement in sql_statements(source, "oracle"):
            if isinstance(statement, (exp.Select, *DML)) and _query(out, owner, text, start):
                continue
            if not _DECLARE.match(_mask(text, quotes=False)):
                out.unknown(start, "oracle.unsupported_statement", "Unsupported Oracle statement")
    return out.result()


def _query_calls(out: Observations, owner: str, statement: exp.Expression, offset: int) -> bool:
    found = False
    for expression in statement.find_all(exp.Dot):
        function = expression.expression
        if not isinstance(function, exp.Anonymous) or not expression.this:
            continue
        name = function.this
        if isinstance(name, exp.Identifier):
            name = name.sql(dialect="oracle")
        raw = f"{expression.this.sql(dialect='oracle')}.{name}"
        parts = oracle_qualified_name(raw)
        if len(parts) < 2 or "DBMS_SQL" in parts:
            continue
        out.reference(
            owner, raw, "oracle_callable", line_at(function, offset), "oracle.sql_call",
            certainty=Certainty.CONFIRMED,
        )
        found = True
    return found


def _query(out: Observations, owner: str, source: str, start: int) -> bool:
    parsed = list(sql_statements(source, "oracle"))
    if len(parsed) != 1:
        return False
    line, _, statement = parsed[0]
    if not isinstance(statement, (exp.Select, *DML)):
        return False
    if any(statement.find_all(exp.CTE, exp.Subquery)):
        return False
    write = mutation(statement, "oracle")
    if write is None and not isinstance(statement, exp.Select):
        return False
    tables = list(statement.find_all(exp.Table))
    if any("@" in table.sql(dialect="oracle") for table in tables):
        return False  # Mixed local and remote aliases need deployment metadata.
    offset = start + line - 1
    calls = False
    if not out.nodes[owner].metadata.get("oracle_callable"):
        calls = _query_calls(out, owner, statement, offset)
    aliases: dict[str, list[str]] = {}
    relations = []
    written_columns = {id(column) for column in write.columns} if write else set()
    for table in tables:
        if not table.db or table.catalog:
            continue
        raw = f"{table.args['db'].sql(dialect='oracle')}.{table.this.sql(dialect='oracle')}"
        alias = table.args.get("alias")
        key, quoted = identifier(alias.this if alias else table.this)
        aliases.setdefault(oracle_identifier(key, quoted=quoted), []).append(raw)
        relations.append(raw)
        access = write.access() if write and table is write.target else READ
        rule = "oracle.dml_relation" if write else "oracle.view_relation"
        out.reference(
            owner,
            raw,
            "table",
            line_at(table, offset),
            rule,
            certainty=Certainty.CONFIRMED,
            metadata=access,
        )
        if write and table is write.target:
            for column in write.columns:
                part_node = column.this if isinstance(column, exp.Column) else column
                if isinstance(part_node, exp.Identifier):
                    out.reference(
                        owner, f"{raw}.{part_node.sql(dialect='oracle')}", "column",
                        line_at(column, offset), rule, certainty=Certainty.CONFIRMED,
                        metadata=access,
                    )
    for col in statement.find_all(exp.Column):
        if id(col) in written_columns:
            continue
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
                "oracle.dml_relation" if write else "oracle.view_relation",
                certainty=Certainty.CONFIRMED,
                metadata=READ,
            )
    return bool(relations) or calls


def _table_end(masked: str, start: int) -> int:
    structural = _mask(masked, quotes=True)
    end = structural.find(";", start)
    return end if end >= 0 else len(masked)
