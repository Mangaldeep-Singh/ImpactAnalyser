# Technical feasibility

This qualitative assessment distinguishes demonstrated primitives from validation work needed before expanding coverage.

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
