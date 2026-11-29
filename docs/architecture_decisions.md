# Architecture Decisions

## ADR-001: Canonical identifiers

Every adapter emits canonical, URI-like IDs, never display names as identity. Examples:

- Oracle: `oracle://HR/EMPLOYEES/table`, `oracle://HR/EMPLOYEES/column/EMPLOYEE_ID`
- PostgreSQL: `pg://public/customers/table`, `pg://public/customers/column/customer_id`
- Python: `py://app.repositories.customer:CustomerRepository.get_by_id`
- API: `api://GET:/customers/{customer_id}`

Normalization is dialect-specific: Oracle unquoted identifiers fold to uppercase; PostgreSQL unquoted identifiers fold to lowercase; quoted identifiers preserve their exact spelling; Python identifiers remain case-sensitive; HTTP methods are uppercase and paths preserve their declared spelling. Do not globally lowercase or uppercase canonical IDs. Schema/database identity must be included where needed to avoid collisions.

## ADR-002: Adapter isolation and symbol linking

Adapters emit local nodes, local edges, and unresolved `SymbolReference` records. They do not import or depend on other adapters. A separate deterministic linker runs after adapter output is combined. It resolves references using canonical IDs, namespace hints, expected symbol types, and explicit resolution rules. Ambiguous or unresolved references remain unresolved and are reported; never guess a unique target from a fuzzy name match.

## ADR-003: Certainty and evidence

Edges carry `certainty` (`confirmed`, `inferred`, `unknown`), a bounded confidence value, and structured evidence records (`file`, `line`, `snippet`, `rule_id`). Confidence is not a substitute for certainty. Path-level certainty is the weakest certainty on the path: any inferred hop prevents a path from being labeled confirmed; any unknown hop makes the path unknown. Path confidence may be computed conservatively (minimum edge confidence) and must retain the contributing edge evidence.

## ADR-004: Inventory output contract

Inventory JSON is validated by Pydantic v2 and includes a `schema_version`. Files and failures are deterministically sorted by POSIX-style repository-relative path. Per-file parse/read failures do not abort a scan; invalid or unreadable repository roots are CLI errors.

## ADR-005: Oracle coverage transparency

The Oracle adapter must emit explicit uncertainty boundaries rather than silently skip constructs:

- Dynamic SQL (`EXECUTE IMMEDIATE`, `DBMS_SQL`, concatenated SQL): emit an `unknown` dependency/boundary finding with file/line evidence unless the statement can be safely resolved.
- Synonyms, views, and database links (`@dblink`): mark resolution as metadata-dependent; do not claim a physical target without catalog metadata or explicit mapping.
- `%TYPE` and `%ROWTYPE`: extract the anchored object/column dependency as confirmed when the declaration is statically explicit, even without a nearby SELECT. If the anchor itself is indirect or unresolved, report the uncertainty.

Unsupported syntax and adapter coverage must be included in reports.
