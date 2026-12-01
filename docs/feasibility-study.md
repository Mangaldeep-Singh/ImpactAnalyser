# Technical feasibility

The assessment below records the engineering risks; the Day-30 probes then quantify six small parser inputs.

| Area | Evidence and limitation | Mitigation or feasibility gate |
|---|---|---|
| Python AST | Definitions are observable without imports. Runtime dispatch, decorators and generated symbols can change actual targets. | Compare nested and shadowed names in synthetic modules; retain unresolved calls. |
| PostgreSQL and SQLGlot | The helper calls SQLGlot with an explicit dialect and renders parsed expressions. Acceptance by a parser alone establishes neither dependencies nor runtime search path. | Test each claimed DDL/DML rule with quoted identifiers, unsupported syntax and missing namespaces. |
| Oracle PL/SQL | Inventory recognizes file extensions; the Oracle module declares coverage. Package bodies, conditional compilation and embedded SQL require specific extractors. | Report supported rules per fixture. Test explicit %TYPE and %ROWTYPE anchors independently of SELECT statements. |
| Dynamic SQL and indirect dependencies | Concatenation and DBMS_SQL can hide targets. Synonyms, views and database links may require unavailable catalog or remote metadata. | Preserve the source occurrence and unknown boundary. Use only supplied mappings to resolve metadata-dependent targets. |
| Cross-layer linking | A name can match multiple schemas or domains. Current case folding can conflate distinct Python or quoted SQL names. | Exercise collisions, namespace hints and shuffled input. Require evidence before emitting a resolved edge. |
| Git history | Revision metadata can support provenance. Renames, merges and shallow clones complicate attribution. | Probe disposable local histories, record comparison base and missing objects; treat co-change as historical association. |
| Graph scale | In-memory multigraph supports reachability. Large fan-out and path enumeration can inflate memory and output. | Benchmark sparse, cyclic and high-fan-out graphs separately; agree budgets using measured data. |
| AI reliability | No runtime orchestrator exists. Model suggestions may cite absent symbols or vary between runs. | Feed bounded records, validate cited IDs and retain deterministic results on model failure. |
| Security | Checkout text, links and configurations are untrusted. A changing checkout can invalidate a prior path check. | Use stationary fixtures, safe loaders, bounded inputs and offline analysis. Review redaction and output limits before exposing a service. |

See the [threat model](threat_model.md) and [testing strategy](testing.md). Performance budgets, Oracle coverage breadth and storage retention remain open.

Git history design risk: a shallow boundary, ambiguous merge base or rewritten ref changes the reachable evidence. Compare an incremental index with a cold walk after each change. Treat blame as attribution metadata; validate incident links independently before reporting correlation. See the [Stage 8 design](git-history-engine.md).

## Day-30 parser probes — 2026-12-01

At revision `e6246cd`, PowerShell and the existing venv ran six in-memory fixtures on Windows AMD64, CPython 3.15.0, SQLGlot 29.0.1 and Pydantic 2.14.4. The SQL path parsed text only. The Python path parsed and walked the AST. No scanned program or SQL was executed.

| Input below | Observed result | Median µs/call | Range of batch means, µs/call |
|---|---|---:|---:|
| PY1 | Python emitted `py://demo.repo:Repo` at line 1 and `py://demo.repo:Repo.load` at line 2. | 87.2 | 78.9–103.4 |
| PY2 | `SyntaxError: invalid syntax`. | 262.6 | 258.6–276.0 |
| PG1 | Returned the input SQL as one rendered string. Independent root inspection gave `Select`. | 637.8 | 559.9–751.4 |
| PG2 | Returned the input DDL as one rendered string. Root was `Alter`. | 427.7 | 404.2–452.1 |
| OR1 | `ParseError: Invalid expression / Unexpected token. Line 1, Col: 18.` | 299.6 | 288.5–330.8 |
| OR2 | `ParseError: Invalid expression / Unexpected token. Line 1, Col: 13.` | 168.0 | 157.7–212.0 |

**Demo consequence.** Python definitions give usable source evidence. PostgreSQL syntax support covers these two fixtures, but the helper returns strings and emits zero dependency findings. The demo still needs an extraction rule and fixtures for the schema-qualified column and its consumer. Neither successful PostgreSQL parse produced SQLGlot's generic `Command` fallback. Treat such a fallback as unsupported for extraction if encountered. Both Oracle inputs failed parsing before extraction; the Oracle coverage declaration is descriptive only. Preserve the PL/SQL file and report the gap, including an unknown target for dynamic SQL when observable. No confirmed Oracle dependency was demonstrated.

**Reproduce.** Run the following from the checkout root. The first call and root inspection are diagnostic and outside timing. For each input, warm up ten calls, then measure seven batches of 100 calls. Values include AST traversal or SQL rendering on success and exception handling/first-line formatting on failure. Imports, fixture construction, terminal output and logging are outside the measured path. These timings describe small inputs in a warmed process; they establish no repository throughput or graph-scale budget.

```powershell
@'
import logging, platform, statistics, time
from pathlib import Path
import pydantic, sqlglot
from sqlglot.errors import ParseError
from impactanalyser.scanners.python.scanner import definitions
from impactanalyser.scanners.sql.analyzer import parse_sql_statements

print(platform.system(), platform.machine(), platform.python_version(), sqlglot.__version__, pydantic.__version__)
path = Path("src/demo/repo.py")
cases = [
    ("PY1", "python", "class Repo:\n    def load(self): return 1"),
    ("PY2", "python", "def load(:"),
    ("PG1", "postgres", "SELECT c.email FROM public.customer AS c"),
    ("PG2", "postgres", "ALTER TABLE public.customer DROP COLUMN email"),
    ("OR1", "oracle", "DECLARE v_email HR.CUSTOMER.EMAIL%TYPE; BEGIN NULL; END;"),
    ("OR2", "oracle", "BEGIN EXECUTE IMMEDIATE 'SELECT email FROM ' || v_table; END;"),
]
for label, dialect, source in cases:
    def probe():
        try:
            if dialect == "python":
                return definitions(source, path)
            return parse_sql_statements(source, dialect)
        except (SyntaxError, ParseError) as err:
            return type(err).__name__, getattr(err, "msg", str(err)).splitlines()[0]
    output = probe()
    print(label, [(n.id, n.source_line) for n in output] if label == "PY1" else output)
    if dialect != "python" and isinstance(output, list):
        print("root types:", [type(x).__name__ for x in sqlglot.parse(source, read=dialect)])
    logging.disable(logging.WARNING)
    for _ in range(10): probe()
    batches = []
    for _ in range(7):
        start = time.perf_counter()
        for _ in range(100): probe()
        batches.append((time.perf_counter() - start) * 10000)
    print("us/call median, min, max:", *(round(f(batches), 1) for f in (statistics.median, min, max)))
    logging.disable(logging.NOTSET)
'@ | .venv/Scripts/python.exe -B -
```
