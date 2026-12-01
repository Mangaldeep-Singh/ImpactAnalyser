# Day-30 demo acceptance criteria

**Approved by the project owner on 2026-12-01 for the Day-30 MVP.** Within the 60–90-hour monthly budget, a developer should be able to compare two local revisions of a small Python/PostgreSQL checkout and answer “which consumer still reads the column I removed, and where?” The demo uses a CLI, synthetic fixtures and static evidence. A reviewer can check the verdict by reading the cited lines.

The specified demo command is `impactanalyser history compare HEAD --base BASE --repo . --format json` on a two-commit linear history. It should return a usable report with exit 0, including explicit coverage gaps. A missing required revision exits 1 and invalid arguments exit 2. The existing `scan` command inventories a checkout today. The history command and integrated impact finding are implementation targets.

Limit the build to one explicit, unquoted PostgreSQL column reference in a Python string literal passed directly to `cursor.execute`, with two control cases and one Oracle coverage warning. The read-only HTTP and SQLite interfaces below are design deliverables for this closeout. A running service, dashboard, AI agent, blame index, broad PL/SQL parser and production database are outside the demo acceptance gate.

## Change-scenario matrix

| Case | Input | Expected finding and evidence | Observable pass condition |
|---|---|---|---|
| Removed column | Base defines `public.customer.email`; head removes it and retains the literal query below. | One breaking static reference. Cite both schema snapshots and the surviving query under their respective revisions. | Output identifies the column and Python consumer below with confirmed source certainty and rule, path and line evidence. |
| Additive control | Starting from the same base, add nullable `nickname text` to the table and keep the query. | The snapshots show an addition. The explicit query selects only `email`. | Zero breaking findings for this query; report successful scoped analysis, without a global safety verdict. |
| Ambiguous name | Base has both `public.customer.email` and `archive.customer.email`. The query reads `SELECT email FROM customer`; remove the public column with no search path supplied. | The SQL line and both candidate definitions support an unresolved reference. | Emit an unknown-target diagnostic with location; emit zero confirmed consumer findings for that reference. |
| Oracle dynamic SQL | Change a package body to include `EXECUTE IMMEDIATE sql_text;` with no constant target. | The changed line supports a dynamic-SQL boundary; target identity is unknown. | Report partial coverage, path, line and rule; emit zero invented dependency edges. |

## One design trace

The revision IDs and paths below are synthetic fixture inputs. Both schema files are complete single-table snapshots in this example. Numbers on the left are source line numbers.

```text
BASE  schema.sql
1  CREATE TABLE public.customer (
2    id integer,
3    email text
4  );

HEAD  schema.sql
1  CREATE TABLE public.customer (
2    id integer
3  );

BOTH  src/app/customer.py
1  def load(cursor):
2      cursor.execute("SELECT email FROM public.customer")
```

1. Compare the two parsed table definitions. The complete base declaration includes column `email` on line 3; the complete head declaration at lines 1–3 omits it. The change rule identifies `pg://public/customer/column/email` as removed, confirmed within the fixture.
2. The existing Python AST extractor identifies `py://app.customer:load`. The planned literal-query rule observes line 2 in **both** snapshots. Given the explicit relation and sole column match in the base schema, the linker can resolve the base consumer → column reference as confirmed. On head, the same query survives while its target is absent. A failed or partial schema parse must yield a diagnostic instead of a removal.
3. For impact, follow **incoming** base reference edges from the removed column to its consumer and verify the head reference still exists. The confirmed change and single confirmed reference yield confirmed static impact. No assertion is made about runtime invocation. Current `resolve_symbols` emits consumer → target; `DependencyGraph.impacted_by` follows descendants. An impact query needs a reverse traversal or explicitly reversed impact projection.

The canonical ID helpers, Python extractor, separate linker and evidence models exist. Revision comparison, schema differencing, inline SQL reference extraction, reverse impact traversal and integrated reporting in this trace are design targets. The proposed rule IDs below label fixture expectations.

## One report across CLI, storage and HTTP

This is the approved Day-30 design for the Stage 8 **history compare report v1**. The CLI emits this object, SQLite stores it in `reports.payload`, and HTTP returns it unchanged. Inventory retains its own JSON contract.

`repository_id` is the opaque local repository identifier. `requested_head` and `requested_base` record the revision selectors supplied to Git after applying any default. Resolve them once to `head_sha` and `base_tip_sha`. The `unique_merge_base` policy compares their unique common merge base (`merge_base_sha`) to `head_sha`. The base tip equals the merge base for this linear fixture; they can differ on diverged branches. Evidence labeled `base` always refers to `merge_base_sha`; `head` always refers to `head_sha`. Line numbers are one-based within those snapshots.

`branch` is the branch identified by the head selector when available (here `HEAD` is attached to `demo`); use null for a detached or revision-only head. `created_at` is the UTC analysis timestamp, and `report_id` is a lowercase UUID. For equally scoped runs compare findings and diagnostics; generated IDs and timestamps vary.

```json
{
  "schema_version": "1.0",
  "report_id": "00000000-0000-4000-8000-000000000001",
  "repository_id": "demo-customer",
  "requested_head": "HEAD",
  "requested_base": "BASE",
  "base_tip_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "merge_base_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "head_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "branch": "demo",
  "comparison_policy": "unique_merge_base",
  "created_at": "2026-12-01T00:00:00Z",
  "coverage": "complete",
  "findings": [{
    "rule_id": "PG_REMOVED_COLUMN_READ",
    "certainty": "confirmed",
    "confidence": 1.0,
    "target_id": "pg://public/customer/column/email",
    "consumer_id": "py://app.customer:load",
    "evidence": [
      {"revision":"base","file":"schema.sql","line":3,"snippet":"email text","rule_id":"PG_COLUMN_DECL"},
      {"revision":"head","file":"schema.sql","line":1,"end_line":3,"snippet":"CREATE TABLE public.customer (\n  id integer\n);","rule_id":"PG_TABLE_SNAPSHOT"},
      {"revision":"base","file":"src/app/customer.py","line":2,"snippet":"cursor.execute(\"SELECT email FROM public.customer\")","rule_id":"PY_SQL_LITERAL"},
      {"revision":"head","file":"src/app/customer.py","line":2,"snippet":"cursor.execute(\"SELECT email FROM public.customer\")","rule_id":"PY_SQL_LITERAL"}
    ]
  }],
  "diagnostics": []
}
```

`coverage` is `complete` only for the declared fixture scope or `partial` for unsupported/unresolved input. Diagnostics identify the rule, path, revision, line, reason and certainty. Confidence is a rule score separate from certainty. The sample score applies to this exact one-candidate fixture. Store full resolved Git object IDs; a detached head has a null branch.

### SQLite report retrieval contract

One private SQLite file per local repository, outside the checkout. For this demo use one table, with the JSON envelope as the authoritative source for report schema version and revision provenance. This choice does not decide the larger [history index proposal](adr/0006-git-history-index.md).

```sql
CREATE TABLE reports (
    report_id TEXT PRIMARY KEY NOT NULL,
    expires_at INTEGER NOT NULL,
    payload TEXT NOT NULL
);
PRAGMA user_version = 1;
```

The writer validates the v1 envelope, inserts its exact ID and JSON atomically, and rejects duplicate IDs. Expiry is the creation time plus 30 days, stored as UTC Unix seconds. Look up a report with bound parameters using `SELECT payload FROM reports WHERE report_id = ? AND expires_at > ?`. The reader opens the existing database read-only. The writer may purge expired rows on its next successful write. At the expiry boundary retrieval already returns missing.

Acceptance: insert the JSON above and retrieve a structurally identical value at creation. At 2026-12-31T00:00:00Z retrieval returns no row. Before opening an existing database for writes, check `user_version`; an unsupported version refuses reads/writes without changing the file. A stored payload with an unsupported report schema also produces an explicit incompatibility. No database upgrade is required for the initial demo.

### Read-only FastAPI contract

| Request | Response |
|---|---|
| `GET /reports/00000000-0000-4000-8000-000000000001` before expiry | 200, `application/json`, exactly the success body above. |
| Same request after expiry, or a well-formed unknown ID | 404, `{"detail":"Report not found"}`. |
| `GET /reports/not-a-uuid` | 422, `{"detail":"Invalid report ID"}`. Validate lowercase hyphenated UUID before lookup. |
| Well-formed ID with unavailable store or unsupported storage/payload version | 503, `{"detail":"Report store unavailable"}`; expose no filesystem path or raw exception. |

This local-only endpoint retrieves existing reports. The CLI owns report generation. Owner sign-off covers the four cases, this design trace, the one-table store and its retention policy, and this HTTP contract. Runtime acceptance requires later execution of the matrix.
