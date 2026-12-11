"""Compare source-backed dependencies at two immutable revisions."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from functools import partial
from hashlib import sha256
from typing import Literal

import yaml
from sqlglot import exp
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers

from impactanalyser.core.certainty import path_certainty, path_confidence
from impactanalyser.core.graph import DependencyGraph
from impactanalyser.core.identifiers import (
    api_operation_id,
    database_column_id,
    database_object_id,
    postgres_object_id,
)
from impactanalyser.core.models import AdapterResult, Certainty, DependencyEdge, DependencyNode
from impactanalyser.core.positional_signature import (
    PositionalSignature,
    positional_impact,
    positional_signatures,
)
from impactanalyser.core.python_signature import (
    PythonSignature,
    signature_impact,
    source_signatures,
)
from impactanalyser.core.sql_source import identifier, relation, sql_statements
from impactanalyser.history.alterations import migration_changes
from impactanalyser.history.models import (
    BlastEdge,
    BlastNode,
    BlastPath,
    BlastRadius,
    Diagnostic,
    SourceFindingEvidence,
)
from impactanalyser.history.snapshot import SourceSnapshot
from impactanalyser.history.write_read import write_read_paths
from impactanalyser.linking.resolver import link_adapters

_TARGET_TYPES = {"table", "column", "view", "operation", "endpoint", "api_property"}
_MAX_OPENAPI_CONTRACT_NODES = 50_000


def _callable(node: DependencyNode) -> bool:
    return (node.node_type == "function" and node.id.startswith("py://")) or bool(
        node.metadata.get("oracle_callable") or node.metadata.get("ecma_callable")
        or node.metadata.get("java_callable")
    )


def _yaml_digest(root: yaml.Node, memo: dict[int, str]) -> str:
    """Hash YAML nodes without recursively following aliases."""
    active: set[int] = set()
    pending = [(root, False)]
    while pending:
        node, complete = pending.pop()
        identity = id(node)
        if identity in memo:
            continue
        if not complete:
            if identity in active or len(active) + len(memo) >= _MAX_OPENAPI_CONTRACT_NODES:
                raise ValueError("OpenAPI contract contains a cycle or exceeds the node budget")
            active.add(identity)
            pending.append((node, True))
            if isinstance(node, yaml.MappingNode):
                for key, value_node in reversed(node.value):
                    pending.extend(((value_node, False), (key, False)))
            elif isinstance(node, yaml.SequenceNode):
                pending.extend((child, False) for child in reversed(node.value))
            continue
        value: object
        if isinstance(node, yaml.MappingNode):
            value = sorted((memo[id(key)], memo[id(child)]) for key, child in node.value)
        elif isinstance(node, yaml.SequenceNode):
            value = [memo[id(child)] for child in node.value]
        else:
            value = node.value
        memo[identity] = sha256(repr((node.tag, value)).encode()).hexdigest()
        active.remove(identity)
    return memo[id(root)]


def _openapi_signatures(source: str, file: str) -> dict[tuple[str, str], str]:
    doc = yaml.compose(source, Loader=yaml.SafeLoader)
    contracts = {}
    memo: dict[int, str] = {}
    if isinstance(doc, yaml.MappingNode):
        for key, paths in doc.value:
            if key.value != "paths" or not isinstance(paths, yaml.MappingNode):
                continue
            for path, methods in paths.value:
                if not isinstance(methods, yaml.MappingNode):
                    continue
                for verb, operation in methods.value:
                    if isinstance(operation, yaml.MappingNode):
                        key_id = api_operation_id(str(verb.value), str(path.value))
                        contracts[(key_id, file)] = _yaml_digest(operation, memo)
    return contracts


def _signatures(
    snapshot: SourceSnapshot, side: Literal["base", "head"], issues: list[Diagnostic],
) -> dict[tuple[str, str], str]:
    """Compare parsed declarations; a table's column list is handled column by column."""
    contracts = {}
    by_file: dict[str, list[DependencyNode]] = defaultdict(list)
    for node in snapshot.linked.nodes:
        by_file[node.source_file].append(node)
    for file, source in snapshot.sources.items():
        nodes = by_file[file]
        dialect = next(
            (
                n.evidence[0].adapter
                for n in nodes
                if n.evidence[0].adapter in {"oracle", "mysql", "tsql"}
            ),
            "postgres",
        )
        if any(n.node_type in {"table", "view"} for n in nodes):
            for _, _, stmt in sql_statements(source, dialect):
                if not isinstance(stmt, exp.Create):
                    continue
                if dialect in {"postgres", "oracle"}:
                    stmt = normalize_identifiers(stmt, dialect=dialect)
                target = stmt.this
                table = target.this if isinstance(target, exp.Schema) else target
                if not isinstance(table, exp.Table):
                    continue
                schema, sq, name, nq = relation(table)
                if not schema:
                    continue
                if isinstance(target, exp.Schema):
                    constraints = []
                    for elem in target.expressions:
                        if isinstance(elem, exp.ColumnDef):
                            col, cq = identifier(elem.this)
                            key = database_column_id(
                                dialect, schema, name, col, quoted=(sq, nq, cq)
                            )
                            contracts[(key, file)] = elem.sql(dialect=dialect, comments=False)
                        else:
                            constraints.append(elem.sql(dialect=dialect, comments=False))
                    key = database_object_id(dialect, schema, name, quoted=(sq, nq))
                    contracts[(key, file)] = repr(sorted(constraints))
                elif stmt.args.get("kind") == "VIEW":
                    key = database_object_id(
                        dialect, schema, name, object_type="view", quoted=(sq, nq)
                    )
                    contracts[(key, file)] = stmt.sql(dialect=dialect, comments=False)
        if any(n.evidence[0].adapter == "openapi" for n in nodes):
            try:
                contracts.update(_openapi_signatures(source, file))
            except (yaml.YAMLError, RecursionError, ValueError):
                issues.append(Diagnostic(
                    rule_id="openapi.contract_unavailable", file=file, revision=side,
                    reason="Operation declarations exceeded analysis limits or contain a cycle",
                ))
    return contracts


def _issues(snap: SourceSnapshot, side: Literal["base", "head"]) -> list[Diagnostic]:
    issues = [d.model_copy(update={"revision": side}) for d in snap.diagnostics]
    for boundary in snap.linked.boundaries:
        evidence = boundary.evidence[0]
        issues.append(
            Diagnostic(
                rule_id=evidence.rule_id,
                reason=boundary.reason,
                revision=side,
                file=evidence.file,
                line=evidence.line,
                snippet=evidence.snippet,
            )
        )
    for diag in snap.linked.diagnostics:
        ref = diag.reference
        reason = (
            "SQL scope or dialect could not be resolved"
            if diag.reason == "unsupported_sql"
            else f"{diag.reason}: {ref.symbol}"
        )
        if diag.candidates:
            reason += " (" + ", ".join(diag.candidates) + ")"
        issues.append(
            Diagnostic(
                rule_id=f"link.{diag.reason}",
                source_rule_id=ref.evidence[0].rule_id,
                reason=reason,
                revision=side,
                file=ref.evidence[0].file,
                line=ref.evidence[0].line,
                snippet=ref.evidence[0].snippet,
            )
        )
    return issues


def _definitions(snapshot: SourceSnapshot) -> dict[str, DependencyNode]:
    return {n.id: n for n in snapshot.linked.nodes if n.node_type in _TARGET_TYPES or _callable(n)}


def _edge_key(edge: DependencyEdge) -> tuple[str, str, str]:
    return edge.source_id, edge.target_id, edge.relationship


def _java_overload_aliases(
    before: dict[str, DependencyNode],
    after: dict[str, DependencyNode],
    renames: dict[str, str],
) -> dict[str, str]:
    """Match unchanged descriptors when a method gains or loses overloads."""
    old: dict[tuple[object, ...], list[str]] = defaultdict(list)
    new: dict[tuple[object, ...], list[str]] = defaultdict(list)
    for nodes, index, paths in ((before, old, renames), (after, new, {})):
        for node in nodes.values():
            if node.metadata.get("java_callable") and len(node.evidence) == 1:
                descriptor = (
                    paths.get(node.source_file, node.source_file),
                    node.metadata["java_owner"],
                    node.name,
                    tuple(node.metadata["java_descriptor"]),
                )
                index[descriptor].append(node.id)
    return {
        new_ids[0]: old_ids[0]
        for descriptor, new_ids in new.items()
        if len(new_ids) == 1
        and len(old_ids := old.get(descriptor, [])) == 1
        and new_ids[0] != old_ids[0]
        and new_ids[0] not in before
        and old_ids[0] not in after
    }


def compare_sources(
    base: SourceSnapshot,
    head: SourceSnapshot,
    renames: dict[str, str] | None = None,
    *,
    blast_radius: BlastRadius | None = None,
) -> tuple[list[dict[str, object]], list[Diagnostic]]:
    renames = renames or {}
    before, after = _definitions(base), _definitions(head)
    java_aliases = _java_overload_aliases(before, after, renames)
    after = {java_aliases.get(identity, identity): node for identity, node in after.items()}
    present = {n.metadata["canonical_id"] for n in after.values()}
    contract_issues: list[Diagnostic] = []
    base_contracts = _signatures(base, "base", contract_issues)
    head_contracts = _signatures(head, "head", contract_issues)
    explained: set[tuple[str, int | None]] = set()
    incomplete_files = {d.file for d in head.diagnostics} | {
        b.evidence[0].file for b in head.linked.boundaries
    } | {d.file for d in contract_issues if d.revision == "head"}
    unreadable_files = {d.file for d in head.diagnostics} | {
        b.evidence[0].file
        for b in head.linked.boundaries
        if b.evidence[0].rule_id in {"python.syntax", "ecma.syntax", "java.syntax"}
    }
    changes = {}
    signature_changes: dict[
        str,
        tuple[PythonSignature, PythonSignature] | tuple[PositionalSignature, PositionalSignature],
    ] = {}
    for key, node in before.items():
        blocked = unreadable_files if _callable(node) else incomplete_files
        if renames.get(node.source_file, node.source_file) in blocked:
            continue
        if key not in after:
            # A multiplicity change can remap occurrence IDs without deleting a definition.
            if node.metadata["canonical_id"] not in present:
                changes[key] = "removed"
        else:
            if len(node.evidence) == len(after[key].evidence) == 1:
                updated_signature = source_signatures(node, after[key])
                if updated_signature:
                    signature_changes[key] = updated_signature
                elif positional := positional_signatures(node, after[key]):
                    signature_changes[key] = positional
            old_body = node.metadata.get("body_digest")
            new_body = after[key].metadata.get("body_digest")
            if _callable(node) and old_body and new_body and old_body != new_body:
                changes[key] = "body_changed"
            signature = (str(node.metadata["canonical_id"]), node.source_file)
            other = (str(after[key].metadata["canonical_id"]), after[key].source_file)
            if signature in base_contracts and other in head_contracts:
                if base_contracts[signature] != head_contracts[other]:
                    changes[key] = "altered"

    migration_nodes, migration_issues = migration_changes(base, head, renames, before)
    for key, operation in migration_nodes.items():
        action = operation.metadata["operation"]
        # Replay can prove a specific removal even when the original migration
        # contains unrelated unsupported operations such as index creation.
        materialized = before[key].evidence[0].rule_id == "migration.schema_declaration"
        if (
            materialized
            and before[key].metadata["canonical_id"] not in present
            and action
            in {"drop_column", "rename_column", "drop_table", "rename_table", "drop_view"}
        ):
            changes.setdefault(key, "removed")
        else:
            changes.setdefault(key, "planned_" + action)

    # Rebind HEAD observations with *only* absent definitions restored as candidates.
    # This supplies a witness for dangling references. A base-only consumer can never survive.
    replaced_namespaces = {
        key.rsplit("/", 1)[0]
        for key, node in after.items()
        if node.node_type in {"table", "view"} and key not in before
    }
    ghosts = [
        before[k]
        for k in changes
        if k not in after
        and "#source=" not in k
        and (
            before[k].node_type != "column" or k.rsplit("/column/", 1)[0] not in replaced_namespaces
        )
    ]
    replay = link_adapters((*head.results, AdapterResult(nodes=ghosts))) if ghosts else head.linked
    base_ids = {
        (str(n.metadata["canonical_id"]), renames.get(n.source_file, n.source_file)): n.id
        for n in base.linked.nodes
    }
    ghost_ids = {n.id for n in ghosts}
    head_ids = {
        n.id: java_aliases.get(n.id)
        or base_ids.get((str(n.metadata["canonical_id"]), n.source_file))
        if n.id not in ghost_ids
        else n.id
        for n in replay.nodes
    }
    head_edges: dict[tuple[str, str, str], list[DependencyEdge]] = defaultdict(list)
    real_java_calls = {
        (edge.evidence[0].file, edge.metadata["java_call_offset"]): edge.target_id
        for edge in head.linked.edges if "java_call_offset" in edge.metadata
    }
    for edge in replay.edges:
        if "java_call_offset" in edge.metadata:
            site = edge.evidence[0].file, edge.metadata["java_call_offset"]
            if site in real_java_calls and real_java_calls[site] != edge.target_id:
                continue  # Replaying removed overloads cannot displace a viable HEAD target.
        source_id, target_id = head_ids[edge.source_id], head_ids[edge.target_id]
        if (
            source_id
            and target_id
            and edge.source_id not in ghost_ids
            and edge.relationship not in {"contains", "defines"}
        ):
            head_edges[(source_id, target_id, edge.relationship)].append(edge)
    graph = DependencyGraph()
    call_graph = DependencyGraph()
    signature_graph = DependencyGraph()
    for node in base.linked.nodes:
        graph.add_node(node)
        call_graph.add_node(node)
        if signature_changes:
            signature_graph.add_node(node)
    synonym_columns: dict[str, list[str]] = defaultdict(list)
    for target_id in changes:
        if target_id.startswith("oracle://") and "/column/" in target_id:
            table_id = target_id.rsplit("/column/", 1)[0] + "/table"
            synonym_columns[table_id].append(target_id)
    witnesses: dict[str, tuple[DependencyEdge | None, DependencyEdge]] = {}
    witnessed_calls: set[tuple[str, str, str]] = set()
    import_paths: dict[str, dict[str, tuple[DependencyEdge, ...]]] = defaultdict(dict)
    head_call_files: dict[str, set[str]] = defaultdict(set)
    for (_, target_id, relationship), observations in head_edges.items():
        if target_id in signature_changes and relationship == "calls":
            head_call_files[target_id].update(edge.evidence[0].file for edge in observations)
    for edge in base.linked.edges:
        old_file = edge.evidence[0].file
        matches = [
            e
            for e in head_edges.get(_edge_key(edge), [])
            if e.evidence[0].file == renames.get(old_file, old_file)
        ]
        for witness in matches:
            pair = [edge, witness]
            joint = edge.model_copy(
                update={
                    "certainty": path_certainty(pair),
                    "confidence": path_confidence(pair),
                    "evidence": edge.evidence + witness.evidence,
                }
            )
            graph.add_edge(joint)
            if edge.relationship == "calls":
                call_graph.add_edge(joint)
                if signature_changes:
                    signature_graph.add_edge(joint)
                    witnessed_calls.add(_edge_key(edge))
            elif (
                edge.target_id in signature_changes
                and edge.evidence[0].rule_id == witness.evidence[0].rule_id == "python.from_import"
                and witness.evidence[0].file not in head_call_files[edge.target_id]
                and edge.source_id != edge.target_id
            ):
                import_paths[edge.target_id].setdefault(edge.source_id, (joint,))
            witnesses[joint.model_dump_json()] = edge, witness
            if any(item.rule_id == "oracle.synonym" for item in edge.evidence):
                for column_id in synonym_columns.get(edge.target_id, []):
                    # A synonym exposes the table contract, without proving a column read.
                    projected = joint.model_copy(
                        update={
                            "target_id": column_id,
                            "relationship": "exposes_column",
                            "certainty": Certainty.UNKNOWN
                            if joint.certainty == Certainty.UNKNOWN
                            else Certainty.INFERRED,
                            "confidence": min(joint.confidence, 0.5),
                        }
                    )
                    graph.add_edge(projected)
                    witnesses[projected.model_dump_json()] = edge, witness
    for identity, observations in head_edges.items():
        source_id, target_id, relationship = identity
        if (
            relationship != "calls"
            or target_id not in signature_changes
            or identity in witnessed_calls
        ):
            continue
        for observation in observations:
            edge = observation.model_copy(update={"source_id": source_id, "target_id": target_id})
            signature_graph.add_edge(edge)
            witnesses[edge.model_dump_json()] = None, observation
    # Incompatible calls are revision witnesses only, never live call graph edges.
    for diagnostic in head.linked.diagnostics:
        if diagnostic.reason != "incompatible_call":
            continue
        ref = diagnostic.reference
        caller_id = head_ids.get(ref.source_id)
        callee_id = head_ids.get(diagnostic.candidates[0])
        if caller_id is None or callee_id is None or callee_id not in signature_changes:
            continue
        edge = DependencyEdge(
            source_id=caller_id,
            target_id=callee_id,
            relationship="calls",
            certainty=ref.certainty,
            confidence=ref.confidence,
            evidence=ref.evidence,
            metadata=ref.metadata,
        )
        signature_graph.add_edge(edge)
        witnesses[edge.model_dump_json()] = None, edge
    findings: list[dict[str, object]] = []
    blast_nodes: set[str] = set()
    blast_edges: set[str] = set()
    source_nodes = {node.id: node for node in base.linked.nodes} if blast_radius is not None else {}

    def record_path(
        path: Iterable[DependencyEdge],
        pairs: Iterable[tuple[DependencyEdge | None, DependencyEdge]],
        evidence: list[dict[str, object]],
    ) -> list[str]:
        edge_ids: list[str] = []
        for hop, (old, new) in zip(path, pairs, strict=True):
            hop_evidence = [
                dict(revision=revision, **item.model_dump(exclude_none=True))
                for revision, observation in (("base", old), ("head", new))
                if observation is not None
                for item in observation.evidence
            ]
            evidence.extend(hop_evidence)
            if blast_radius is None:
                continue
            edge_id = sha256(hop.model_dump_json().encode()).hexdigest()
            edge_ids.append(edge_id)
            if edge_id not in blast_edges:
                blast_edges.add(edge_id)
                blast_radius.edges.append(
                    BlastEdge(
                        id=edge_id,
                        source_id=hop.source_id,
                        target_id=hop.target_id,
                        relationship=hop.relationship,
                        certainty=hop.certainty,
                        evidence=[SourceFindingEvidence.model_validate(e) for e in hop_evidence],
                    )
                )
            for node_id in (hop.target_id, hop.source_id):
                if node_id not in blast_nodes:
                    blast_nodes.add(node_id)
                    node = source_nodes[node_id]
                    blast_radius.nodes.append(
                        BlastNode(
                            id=node.id,
                            name=node.name,
                            kind=node.node_type,
                            file=node.source_file,
                            line=node.source_line,
                        )
                    )
        return edge_ids

    for key, change in sorted(changes.items()):
        target = before[key]
        traversal = call_graph if _callable(target) else graph
        for consumer, path in sorted(traversal.impact_paths(key).items()):
            evidence = [dict(revision="base", **target.evidence[0].model_dump(exclude_none=True))]
            anchor = after.get(key) or after.get(key.partition("/column/")[0] + "/table")
            if anchor:
                evidence.append(
                    dict(revision="head", **anchor.evidence[0].model_dump(exclude_none=True))
                )
                if anchor.node_type == "table" and anchor.id.startswith("pg://"):
                    for line, stmt_text, stmt in sql_statements(
                        head.sources[anchor.source_file], "postgres"
                    ):
                        if (
                            isinstance(stmt, exp.Create)
                            and isinstance(stmt.this, exp.Schema)
                            and isinstance(stmt.this.this, exp.Table)
                        ):
                            schema, sq, name, nq = relation(stmt.this.this)
                            declared = postgres_object_id(schema, name, quoted=(sq, nq))
                            end = line + stmt_text.count("\n")
                            if (
                                declared == anchor.metadata["canonical_id"]
                                and line <= (anchor.source_line or 0) <= end
                            ):
                                evidence[-1].update(
                                    line=line,
                                    end_line=end,
                                    snippet=stmt_text,
                                    rule_id="PG_TABLE_SNAPSHOT",
                                )
                                break
            pairs = [witnesses[hop.model_dump_json()] for hop in path]
            explained.update((e.file, e.line) for _, new in pairs for e in new.evidence)
            edge_ids = record_path(path, pairs, evidence)
            certainty = path_certainty(list(path)).value
            confidence = path_confidence(list(path))
            if (witness_operation := migration_nodes.get(key)) is not None:
                evidence.append(
                    dict(
                        revision="head",
                        **witness_operation.evidence[0].model_dump(exclude_none=True),
                    )
                )
            if change.startswith("planned_") or change == "body_changed":
                if certainty == "confirmed":
                    certainty = "inferred"
                confidence = min(0.5, confidence)
            rule = (
                "PG_REMOVED_COLUMN_READ"
                if change == "removed" and key.startswith("pg://") and target.node_type == "column"
                else f"CALLABLE_{change}".upper()
                if _callable(target)
                else f"{target.node_type}_{change}".upper()
            )
            if blast_radius is not None:
                blast_radius.paths.append(
                    BlastPath(
                        finding_id=f"/findings/{len(findings)}",
                        target_id=key,
                        consumer_id=consumer,
                        certainty=Certainty(certainty),
                        edge_ids=edge_ids,
                    )
                )
            findings.append(
                dict(
                    rule_id=rule,
                    finding_kind=(
                        "behavioral_body_change"
                        if change == "body_changed"
                        else "call_graph"
                        if _callable(target)
                        else "schema_change"
                    ),
                    target_id=key,
                    consumer_id=consumer,
                    certainty=certainty,
                    confidence=confidence,
                    evidence=evidence,
                )
            )

    def assess(
        signatures: tuple[PythonSignature, PythonSignature]
        | tuple[PositionalSignature, PositionalSignature],
        edge: DependencyEdge,
    ) -> Certainty | None:
        first, second = signatures
        observed = witnesses[edge.model_dump_json()][1]
        if isinstance(first, PositionalSignature) and isinstance(second, PositionalSignature):
            return positional_impact((first, second), observed)
        if isinstance(first, PythonSignature) and isinstance(second, PythonSignature):
            return signature_impact((first, second), observed)
        return None

    for key, signature_pair in sorted(signature_changes.items()):
        finding_kind = {
            "ts": "typescript_signature_break", "js": "javascript_signature_break",
            "java": "java_signature_break",
        }.get(key.partition("://")[0], "python_signature_break")
        first_hop = partial(assess, signature_pair)
        paths = {
            **import_paths[key],
            **signature_graph.impact_paths(key, first_hop=first_hop),
        }
        for consumer, path in sorted(paths.items()):
            assessment = first_hop(path[0])
            if assessment is None:
                continue
            certainty = path_certainty(list(path))
            if certainty == Certainty.CONFIRMED and (
                assessment == Certainty.INFERRED or len(path) > 1
            ):
                certainty = Certainty.INFERRED
            evidence = [
                dict(revision=revision, **node.evidence[0].model_dump(exclude_none=True))
                for revision, node in (("base", before[key]), ("head", after[key]))
            ]
            pairs = [witnesses[hop.model_dump_json()] for hop in path]
            edge_ids = record_path(path, pairs, evidence)
            if blast_radius is not None:
                blast_radius.paths.append(
                    BlastPath(
                        finding_id=f"/findings/{len(findings)}",
                        target_id=key,
                        consumer_id=consumer,
                        certainty=certainty,
                        edge_ids=edge_ids,
                    )
                )
            confidence = path_confidence(list(path))
            findings.append(
                dict(
                    rule_id=finding_kind.upper(),
                    finding_kind=finding_kind,
                    target_id=key,
                    consumer_id=consumer,
                    certainty=certainty,
                    confidence=confidence
                    if certainty == Certainty.CONFIRMED
                    else min(0.5, confidence),
                    evidence=evidence,
                )
            )
    for impact in write_read_paths(base, head, renames):
        writer, path = impact.writer, impact.path
        target_id = path[0].target_id
        consumer_id = path[-1].source_id
        writer_evidence = dict(revision="head", **writer.evidence[0].model_dump(exclude_none=True))
        evidence = [writer_evidence]
        edge_ids = record_path(path, impact.witness_pairs, evidence)
        certainty = path_certainty([writer, *path])
        if certainty == Certainty.CONFIRMED:
            certainty = Certainty.INFERRED
        if blast_radius is not None:
            blast_radius.paths.append(
                BlastPath(
                    finding_id=f"/findings/{len(findings)}",
                    target_id=target_id,
                    consumer_id=consumer_id,
                    certainty=certainty,
                    edge_ids=edge_ids,
                )
            )
        findings.append(
            dict(
                rule_id="DML_WRITE_TO_READ",
                finding_kind="behavioral_write_to_read",
                target_id=target_id,
                consumer_id=consumer_id,
                certainty=certainty,
                confidence=min(0.5, path_confidence([writer, *path])),
                writer=dict(
                    writer_id=writer.source_id,
                    operation=writer.metadata["operation"],
                    evidence=writer_evidence,
                ),
                evidence=evidence,
            )
        )
    # An unresolved head use with a unique removed target is accounted for by the finding.
    remaining = {d.reference.model_dump_json() for d in replay.diagnostics}
    diagnostics = tuple(
        d
        for d in head.linked.diagnostics
        if d.reference.model_dump_json() in remaining
        or d.reason != "unresolved"
        or (d.reference.evidence[0].file, d.reference.evidence[0].line) not in explained
    )
    issues = _issues(base, "base") + _issues(
        replace(head, linked=replace(head.linked, diagnostics=diagnostics)), "head"
    )
    return findings, issues + migration_issues + contract_issues
