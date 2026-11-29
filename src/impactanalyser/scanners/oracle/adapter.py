"""Initial conservative Oracle source adapter coverage declaration.

This module intentionally reports blind spots until corresponding extractors are
implemented and tested. It must never imply complete PL/SQL grammar coverage.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class OracleCoverage:
    supported_constructs: tuple[str, ...] = (
        "CREATE TABLE (basic DDL inventory)",
        "CREATE VIEW (declaration inventory; target resolution may need metadata)",
        "CREATE INDEX (basic DDL inventory)",
        "CREATE PACKAGE specification/body markers",
        "CREATE PROCEDURE/FUNCTION declaration markers",
        "%TYPE and %ROWTYPE anchors (planned high-priority dependency extraction)",
    )
    limitations: tuple[str, ...] = (
        "No complete PL/SQL grammar yet; unsupported syntax must be surfaced",
        "EXECUTE IMMEDIATE and concatenated dynamic SQL may hide dependencies",
        "DBMS_SQL dynamic statements may hide dependencies",
        "Synonym targets require schema/catalog metadata or explicit mappings",
        "Views may wrap underlying tables; transitive resolution may require metadata",
        "Database links (@dblink) require remote metadata and must remain unresolved otherwise",
        "Conditional compilation and complex package-body semantics need dedicated handling",
    )


def coverage_report() -> OracleCoverage:
    return OracleCoverage()
