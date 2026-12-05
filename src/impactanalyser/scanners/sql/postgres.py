"""Static PostgreSQL declarations and unresolved SQL references."""

import hashlib

from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.scope import Scope, traverse_scope

from impactanalyser.core.identifiers import (
    postgres_column_id,
    postgres_identifier,
    postgres_object_id,
)
from impactanalyser.core.models import AdapterResult
from impactanalyser.core.observations import Observations
from impactanalyser.core.sql_access import DML, READ, mutation
from impactanalyser.core.sql_source import identifier, line_at, relation, sql_statements


def analyze_postgres(source: str, file: str) -> AdapterResult:
    out = Observations("postgres", file, source)
    for line, _, stmt in sql_statements(source, "postgres"):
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
            out.unknown(line, "postgres.unsupported", "Unrecognized or unsupported SQL statement")
            continue
        normalized = stmt.sql(dialect="postgres", comments=False)
        body_id = hashlib.sha256(f"{file}\0{normalized}".encode()).hexdigest()
        statement_digest = hashlib.sha256(normalized.encode()).hexdigest()
        owner = out.node(
            f"pg://statement/{body_id}", stmt.key, "sql_statement", line, "postgres.statement",
            statement_digest=statement_digest,
        )
        # The local IR has no catalog identity or multi-part column qualifier.
        # Dropping those qualifiers could bind a remote name to a local object.
        if any(t.catalog for t in stmt.find_all(exp.Table)) or any(
            c.db or c.catalog for c in stmt.find_all(exp.Column)
        ):
            out.unknown(
                line,
                "postgres.extended_qualification",
                "Unsupported catalog or column qualification",
            )
            continue
        if any(node.find_ancestor(exp.CTE, exp.Subquery) for node in stmt.find_all(*DML)):
            out.unknown(
                line, "postgres.nested_mutation", "Nested mutation needs separate query scope"
            )
            continue
        declared, owner = _declaration(out, owner, stmt, line)
        write = mutation(stmt, "postgres")
        reads = isinstance(stmt, (exp.Select, exp.SetOperation)) or bool(
            next(stmt.find_all(exp.Select), None)
        )
        if any(alias.args.get("columns") for alias in stmt.find_all(exp.TableAlias)):
            out.unknown(line, "postgres.column_aliases", "Column alias list needs lineage analysis")
            continue
        try:
            cte_uses = {
                id(table)
                for scope in traverse_scope(stmt)
                for _, (table, resolved) in scope.selected_sources.items()
                if isinstance(table, exp.Table) and isinstance(resolved, Scope)
            }
        except (OptimizeError, RecursionError):
            out.unknown(line, "postgres.query_scope", "Query sources are ambiguous or unsupported")
            continue
        for table in stmt.find_all(exp.Table):
            if table is declared or id(table) in cte_uses:
                continue
            schema, schema_q, name, name_q = relation(table)
            at = line_at(table, line)
            if not name:
                out.unknown(at, "postgres.relation_dynamic", "Relation is not a plain identifier")
                continue
            namespace = (
                postgres_object_id(schema, name, quoted=(schema_q, name_q)).removesuffix("/table")
                if schema
                else None
            )
            out.reference(
                owner,
                postgres_identifier(name, quoted=name_q),
                "table",
                at,
                "postgres.table_ref",
                namespace,
                metadata=write.access() if write and table is write.target
                else READ if reads or write else None,
            )
        if write:
            schema, schema_q, target, target_q = relation(write.target)
            namespace = (
                postgres_object_id(schema, target, quoted=(schema_q, target_q)).rsplit("/", 1)[0]
                if schema else None
            )
            for column in write.columns:
                name, quoted = identifier(column.this if isinstance(column, exp.Column) else column)
                if name:
                    out.reference(
                        owner,
                        postgres_identifier(name, quoted=quoted),
                        "column",
                        line_at(column, line),
                        "postgres.insert_column" if isinstance(stmt, exp.Insert)
                        else "postgres.write_column",
                        namespace,
                        qualifier=postgres_identifier(target, quoted=target_q),
                        metadata=write.access(),
                    )
        elif isinstance(stmt, DML):
            out.unknown(
                line, "postgres.write_target", "Mutation target is not statically supported"
            )
        write_columns = {id(column) for column in write.columns} if write else set()
        columns = [
            column for column in stmt.find_all(exp.Column) if id(column) not in write_columns
        ]
        if columns and (
            any(stmt.find_all(exp.CTE, exp.Subquery))
            or sum(1 for _ in stmt.find_all(exp.Select)) > 1
        ):
            out.unknown(line, "postgres.column_scope", "Nested query columns need lineage analysis")
            continue
        for column in columns:
            name, quoted = identifier(column.this)
            if name:
                qualifier, qualifier_q = identifier(column.args.get("table"))
                out.reference(
                    owner,
                    postgres_identifier(name, quoted=quoted),
                    "column",
                    line_at(column, line),
                    "postgres.column_ref",
                    namespace=None,
                    qualifier=postgres_identifier(qualifier, quoted=qualifier_q) or None,
                    metadata=READ if reads or write else None,
                )
    return out.result()


def _declaration(
    out: Observations,
    owner: str,
    stmt: exp.Expression,
    line: int,
) -> tuple[exp.Table | None, str]:
    if not isinstance(stmt, (exp.Create, exp.Alter)):
        return None, owner
    kind = str(stmt.args.get("kind", "")).lower()
    target = stmt.this
    table = target.this if isinstance(target, exp.Schema) else target
    if kind not in {"table", "view"} or not isinstance(table, exp.Table):
        out.unknown(line, "postgres.ddl_unsupported", "Unsupported DDL target")
        return None, owner
    schema, schema_q, name, name_q = relation(table)
    at = line_at(table, line)
    if not schema:
        out.unknown(at, "postgres.search_path", "Declaration requires a schema or search path")
        return None, owner
    base = postgres_object_id(schema, name, object_type=kind, quoted=(schema_q, name_q))
    if isinstance(stmt, exp.Create):
        owner = out.node(
            base, postgres_identifier(name, quoted=name_q), kind, at, "postgres.declare"
        )
    else:
        for action in stmt.args.get("actions", []):
            if not isinstance(
                action,
                (exp.ColumnDef, exp.AlterColumn, exp.Drop, exp.RenameColumn, exp.AlterRename),
            ):
                out.unknown(
                    line_at(action, line), "postgres.alter_unsupported", "Unsupported ALTER action"
                )
    for col in stmt.find_all(exp.ColumnDef):
        column, column_q = identifier(col.this)
        if not column:
            continue
        column_id = out.node(
            postgres_column_id(schema, name, column, quoted=(schema_q, name_q, column_q)),
            postgres_identifier(column, quoted=column_q),
            "column",
            line_at(col, line),
            "postgres.column_decl",
        )
        if isinstance(stmt, exp.Create):
            out.link(owner, column_id, "contains", line_at(col, line), "postgres.column_decl")
    return (table if isinstance(stmt, exp.Create) else None), owner
