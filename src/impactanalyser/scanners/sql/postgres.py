"""Static relational SQL declarations and unresolved references."""

import hashlib

from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.scope import Scope, traverse_scope

from impactanalyser.core.identifiers import (
    database_column_id,
    database_identifier,
    database_object_id,
)
from impactanalyser.core.models import AdapterResult
from impactanalyser.core.observations import Observations
from impactanalyser.core.sql_access import DML, READ, mutation
from impactanalyser.core.sql_source import (
    identifier,
    line_at,
    polyglot_boundary,
    relation,
    sql_statements,
)


def analyze_postgres(source: str, file: str) -> AdapterResult:
    return analyze_relational(source, file, "postgres")


def analyze_relational(source: str, file: str, dialect: str) -> AdapterResult:
    out = Observations(dialect, file, source)
    scheme = "pg" if dialect == "postgres" else dialect
    for line, statement, stmt in sql_statements(source, dialect):
        boundary = polyglot_boundary(dialect, statement, stmt)
        if boundary:
            rule, reason = boundary
            out.unknown(line, rule, reason)
            continue
        if not isinstance(
            stmt,
            (
                exp.Create,
                exp.Alter,
                exp.Select,
                exp.Insert,
                exp.Update,
                exp.Delete,
                exp.Merge,
                exp.SetOperation,
            ),
        ):
            out.unknown(line, f"{dialect}.unsupported", "Unrecognized or unsupported SQL statement")
            continue
        normalized = stmt.sql(dialect=dialect, comments=False)
        body_id = hashlib.sha256(f"{file}\0{normalized}".encode()).hexdigest()
        statement_digest = hashlib.sha256(normalized.encode()).hexdigest()
        owner = out.node(
            f"{scheme}://statement/{body_id}",
            stmt.key,
            "sql_statement",
            line,
            f"{dialect}.statement",
            statement_digest=statement_digest,
        )
        # The local IR has no catalog identity or multi-part column qualifier.
        # Dropping those qualifiers could bind a remote name to a local object.
        if any(t.catalog for t in stmt.find_all(exp.Table)) or any(
            c.db or c.catalog for c in stmt.find_all(exp.Column)
        ):
            out.unknown(
                line,
                f"{dialect}.extended_qualification",
                "Unsupported catalog or column qualification",
            )
            continue
        if any(node.find_ancestor(exp.CTE, exp.Subquery) for node in stmt.find_all(*DML)):
            out.unknown(
                line, f"{dialect}.nested_mutation", "Nested mutation needs separate query scope"
            )
            continue
        declared, owner = _declaration(out, owner, stmt, line, dialect)
        write = mutation(stmt, dialect)
        reads = isinstance(stmt, (exp.Select, exp.SetOperation)) or bool(
            next(stmt.find_all(exp.Select), None)
        )
        if any(alias.args.get("columns") for alias in stmt.find_all(exp.TableAlias)):
            out.unknown(
                line, f"{dialect}.column_aliases", "Column alias list needs lineage analysis"
            )
            continue
        try:
            cte_uses = {
                id(table)
                for scope in traverse_scope(stmt)
                for _, (table, resolved) in scope.selected_sources.items()
                if isinstance(table, exp.Table) and isinstance(resolved, Scope)
            }
        except (OptimizeError, RecursionError):
            out.unknown(
                line, f"{dialect}.query_scope", "Query sources are ambiguous or unsupported"
            )
            continue
        table_bindings: dict[str, list[str | None]] = {}
        for table in stmt.find_all(exp.Table):
            if table is declared or id(table) in cte_uses:
                continue
            schema, schema_q, name, name_q = relation(table)
            at = line_at(table, line)
            if not name:
                out.unknown(at, f"{dialect}.relation_dynamic", "Relation is not a plain identifier")
                continue
            namespace = (
                database_object_id(dialect, schema, name, quoted=(schema_q, name_q)).removesuffix(
                    "/table"
                )
                if schema
                else None
            )
            if dialect != "postgres":
                alias = table.args.get("alias")
                visible, visible_q = (
                    identifier(alias.this) if isinstance(alias, exp.TableAlias) else (name, name_q)
                )
                visible = database_identifier(visible, dialect, quoted=visible_q)
                table_bindings.setdefault(visible, []).append(namespace)
            out.reference(
                owner,
                database_identifier(name, dialect, quoted=name_q),
                "table",
                at,
                f"{dialect}.table_ref",
                namespace,
                metadata=write.access()
                if write and table is write.target
                else READ
                if reads or write
                else None,
            )
        if write:
            schema, schema_q, target, target_q = relation(write.target)
            namespace = (
                database_object_id(dialect, schema, target, quoted=(schema_q, target_q)).rsplit(
                    "/", 1
                )[0]
                if schema
                else None
            )
            for column in write.columns:
                name, quoted = identifier(column.this if isinstance(column, exp.Column) else column)
                if name:
                    out.reference(
                        owner,
                        database_identifier(name, dialect, quoted=quoted),
                        "column",
                        line_at(column, line),
                        f"{dialect}.insert_column"
                        if isinstance(stmt, exp.Insert)
                        else f"{dialect}.write_column",
                        namespace,
                        qualifier=database_identifier(target, dialect, quoted=target_q),
                        metadata=write.access(),
                    )
        elif isinstance(stmt, DML):
            out.unknown(
                line, f"{dialect}.write_target", "Mutation target is not statically supported"
            )
        write_columns = {id(column) for column in write.columns} if write else set()
        columns = [
            column for column in stmt.find_all(exp.Column) if id(column) not in write_columns
        ]
        if columns and (
            any(stmt.find_all(exp.CTE, exp.Subquery))
            or sum(1 for _ in stmt.find_all(exp.Select)) > 1
        ):
            out.unknown(
                line, f"{dialect}.column_scope", "Nested query columns need lineage analysis"
            )
            continue
        for column in columns:
            name, quoted = identifier(column.this)
            if name:
                qualifier, qualifier_q = identifier(column.args.get("table"))
                visible = database_identifier(qualifier, dialect, quoted=qualifier_q)
                candidates = (
                    table_bindings.get(visible, [])
                    if visible
                    else [
                        namespace for bindings in table_bindings.values() for namespace in bindings
                    ]
                )
                out.reference(
                    owner,
                    database_identifier(name, dialect, quoted=quoted),
                    "column",
                    line_at(column, line),
                    f"{dialect}.column_ref",
                    namespace=candidates[0] if len(candidates) == 1 else None,
                    qualifier=database_identifier(qualifier, dialect, quoted=qualifier_q) or None,
                    metadata=READ if reads or write else None,
                )
    return out.result()


def _declaration(
    out: Observations,
    owner: str,
    stmt: exp.Expression,
    line: int,
    dialect: str,
) -> tuple[exp.Table | None, str]:
    if not isinstance(stmt, (exp.Create, exp.Alter)):
        return None, owner
    kind = str(stmt.args.get("kind", "")).lower()
    target = stmt.this
    table = target.this if isinstance(target, exp.Schema) else target
    if kind not in {"table", "view"} or not isinstance(table, exp.Table):
        out.unknown(line, f"{dialect}.ddl_unsupported", "Unsupported DDL target")
        return None, owner
    schema, schema_q, name, name_q = relation(table)
    at = line_at(table, line)
    if not schema:
        out.unknown(at, f"{dialect}.search_path", "Declaration requires a schema or search path")
        return None, owner
    base = database_object_id(dialect, schema, name, object_type=kind, quoted=(schema_q, name_q))
    if isinstance(stmt, exp.Create):
        owner = out.node(
            base, database_identifier(name, dialect, quoted=name_q), kind, at, f"{dialect}.declare"
        )
    else:
        for action in stmt.args.get("actions", []):
            if not isinstance(
                action,
                (exp.ColumnDef, exp.AlterColumn, exp.Drop, exp.RenameColumn, exp.AlterRename),
            ):
                out.unknown(
                    line_at(action, line),
                    f"{dialect}.alter_unsupported",
                    "Unsupported ALTER action",
                )
    for col in stmt.find_all(exp.ColumnDef):
        column, column_q = identifier(col.this)
        if not column:
            continue
        column_id = out.node(
            database_column_id(dialect, schema, name, column, quoted=(schema_q, name_q, column_q)),
            database_identifier(column, dialect, quoted=column_q),
            "column",
            line_at(col, line),
            f"{dialect}.column_decl",
        )
        if isinstance(stmt, exp.Create):
            out.link(owner, column_id, "contains", line_at(col, line), f"{dialect}.column_decl")
    return (table if isinstance(stmt, exp.Create) else None), owner
