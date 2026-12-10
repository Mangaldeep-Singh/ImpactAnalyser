"""Conservative source evidence for forward DDL operations and nullable additions."""

from sqlglot import exp
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers

from impactanalyser.core.models import Certainty, DependencyNode
from impactanalyser.core.sql_source import SQL_DIALECTS, line_at, sql_statements
from impactanalyser.history.models import Diagnostic, FileDelta, SourceFindingEvidence
from impactanalyser.history.snapshot import SourceSnapshot
from impactanalyser.scanners.migration.adapter import analyze_migration


def safe_additions(
    base: SourceSnapshot, head: SourceSnapshot, files: list[FileDelta]
) -> list[SourceFindingEvidence]:
    """Prove a narrow additive edit by removing appended columns and comparing full DDL."""
    proof: list[SourceFindingEvidence] = []
    for delta in files:
        path = delta.new_path
        if delta.kind == "A" and path:
            operations = [
                node
                for node in head.linked.nodes
                if node.source_file == path
                and node.node_type == "migration_operation"
                and node.metadata.get("phase") != "downgrade"
            ]
            if (
                not operations
                or any(
                    node.metadata["operation"] != "add_column"
                    or not node.metadata.get("nullable_addition")
                    or not node.metadata.get("target_id")
                    or not any(
                        base_node.id
                        == node.metadata["target_id"].partition("/column/")[0] + "/table"
                        for base_node in base.linked.nodes
                    )
                    or any(
                        base_node.id == node.metadata["target_id"]
                        for base_node in base.linked.nodes
                    )
                    for node in operations
                )
                or any(boundary.evidence[0].file == path for boundary in head.linked.boundaries)
            ):
                return []
            proof.extend(
                SourceFindingEvidence(
                    revision="head",
                    file=path,
                    line=node.source_line or 1,
                    snippet=node.evidence[0].snippet or "",
                    rule_id="schema.append_nullable_column",
                    adapter={"pg": "postgres"}.get(
                        scheme := node.metadata["target_id"].partition("://")[0],
                        scheme,
                    ),
                    certainty=Certainty.CONFIRMED,
                )
                for node in operations
            )
            continue
        if delta.kind != "M" or not path or path not in head.sources or path not in base.sources:
            return []
        dialects = {
            n.evidence[0].adapter
            for n in head.linked.nodes
            if n.source_file == path and n.node_type == "table"
        }
        if len(dialects) != 1 or not dialects.issubset(SQL_DIALECTS):
            return []
        dialect = str(dialects.pop())
        old = list(sql_statements(base.sources[path], dialect))
        new = list(sql_statements(head.sources[path], dialect))
        if len(old) != len(new):
            return []
        for (_, _, left), (line, _, right) in zip(old, new, strict=True):
            if left is None or right is None:
                return []
            left = normalize_identifiers(left, dialect=dialect)
            right = normalize_identifiers(right, dialect=dialect)
            if left == right:
                continue
            if not (
                isinstance(left, exp.Create)
                and isinstance(right, exp.Create)
                and left.args.get("kind") == right.args.get("kind") == "TABLE"
                and isinstance(left.this, exp.Schema)
                and isinstance(right.this, exp.Schema)
            ):
                return []
            count = len(left.this.expressions)
            additions = right.this.expressions[count:]
            if not additions:
                return []
            right.this.set("expressions", right.this.expressions[:count])
            if left != right:
                return []
            names = {col.name for col in left.this.expressions if isinstance(col, exp.ColumnDef)}
            for col in additions:
                if not isinstance(col, exp.ColumnDef) or col.constraints or col.name in names:
                    return []
                names.add(col.name)
                at = line_at(col, line)
                proof.append(
                    SourceFindingEvidence(
                        revision="head",
                        file=path,
                        line=at,
                        snippet=head.sources[path].splitlines()[at - 1][:500],
                        rule_id="schema.append_nullable_column",
                        adapter=dialect,
                        certainty=Certainty.CONFIRMED,
                    )
                )
    return proof


def migration_changes(
    base: SourceSnapshot,
    head: SourceSnapshot,
    renames: dict[str, str],
    definitions: dict[str, DependencyNode],
) -> tuple[dict[str, DependencyNode], list[Diagnostic]]:
    """Compare newly introduced forward migration intent with known source definitions."""
    prior = {renames.get(path, path): source for path, source in base.sources.items()}
    changes = {}
    issues = []
    nodes = list(head.linked.nodes)
    for path, source in head.sources.items():
        previous = prior.get(path)
        if previous == source or not path.lower().endswith(".sql"):
            continue
        dialects = {
            node.evidence[0].adapter for node in head.linked.nodes if node.source_file == path
        }
        if len(dialects) != 1 or not dialects.issubset(SQL_DIALECTS):
            continue
        dialect = str(next(iter(dialects)))
        old = {statement.strip() for _, statement, _ in sql_statements(previous or "", dialect)}
        for line, statement, parsed in sql_statements(source, dialect):
            if statement.strip() in old or not (
                isinstance(parsed, (exp.Alter, exp.Drop))
                or statement.lstrip().upper().startswith(("ALTER ", "DROP "))
            ):
                continue
            result = analyze_migration("\n" * (line - 1) + statement, path, "flyway", dialect)
            for operation in result.nodes:
                if operation.node_type == "migration_operation":
                    operation.metadata["direct_ddl"] = True
                    nodes.append(operation)
            for boundary in result.boundaries:
                evidence = boundary.evidence[0]
                issues.append(
                    Diagnostic(
                        rule_id=evidence.rule_id,
                        reason=boundary.reason,
                        revision="head",
                        file=path,
                        line=evidence.line,
                        snippet=evidence.snippet,
                    )
                )
    for node in nodes:
        if node.node_type != "migration_operation" or node.metadata.get("phase") == "downgrade":
            continue
        file = node.source_file
        if prior.get(file) == head.sources[file]:
            continue
        operation = node.metadata["operation"]
        if operation not in {
            "drop_column",
            "rename_column",
            "alter_column",
            "drop_table",
            "rename_table",
            "drop_view",
            "replace_view",
            "alter_view",
            "rename_view",
        }:
            continue
        key = node.metadata.get("target_id")
        if (
            (file not in prior or node.metadata.get("direct_ddl"))
            and key in definitions
            and node.metadata.get("phase") in {"upgrade", "forward"}
        ):
            changes[key] = node
        else:
            evidence = node.evidence[0]
            issues.append(
                Diagnostic(
                    rule_id="migration.unverified_change",
                    revision="head",
                    file=file,
                    line=evidence.line,
                    snippet=evidence.snippet,
                    reason="Edited migration, uncertain phase or unavailable target",
                )
            )
    return changes, issues
