# Output interpretation

[Guide index](README.md) · [Feature reference](reference.md)

## Canonical IDs and evidence

Wave B adds `ts://module.path:SymbolName`, `js://module.path:SymbolName`,
and `java://package.ClassName#methodName`. An overloaded Java method may
include parameter types to distinguish its declaration. A MySQL column can
use `mysql://reporting/merchant_summary/column/legacy_metric` and a T-SQL
column can use `tsql://dbo/treasury_control/column/legacy_control`. The
adapters preserve source spelling where deployment case and collation
rules are unknown. Inspect the evidence to identify the matched declaration
or call.

| Example | Meaning |
|---|---|
| `pg://billing/merchant_accounts/column/risk_tier_code` | PostgreSQL column. Unquoted identifiers fold to lowercase. |
| `oracle://CORE_LEDGER/SETTLEMENT_BATCHES/column/SETTLEMENT_STATUS_CD` | Oracle column. Unquoted identifiers fold to uppercase. |
| `py://merchant_api.db.queries:list_high_risk_merchants` | Python import module and qualified definition. |
| `api://GET:/merchants/{id}` | OpenAPI operation as HTTP method and route. |

Quoted database identifiers preserve exact spelling. Use the full ID,
including schema and object kind, when comparing or querying symbols.
Percent-encoding protects reserved characters within identifier segments.
When multiple source occurrences share a canonical ID, the linker can add
a `#source=` occurrence qualifier to distinguish their files.

Certainty describes the strength of the observed claim.

- **Confirmed** means a supported source rule witnessed the dependency.
- **Inferred** means some link, context or change conclusion is indirect.
- **Unknown** means the available evidence leaves a boundary unresolved.

The weakest hop limits path certainty. Additional uncertainty from change
analysis can lower the final finding's certainty. `confidence` is a
conservative score between 0 and 1, derived from the weakest hop and
analysis constraints. It is separate from the certainty label.

Source evidence cites what a rule read in a particular source snapshot.
Git evidence records commits, parents, changed blobs, moves or line
attribution. A blame author is historical attribution. Use source evidence
to decide what a consumer depends on.

## Comparison report

The comparison report is the same payload in CLI JSON, SQLite and
`GET /reports/{report_id}`. The fields below also apply to the `report`
member of the versioned API detail.

| Field | Interpretation |
|---|---|
| `schema_version` | Comparison JSON contract version, currently `1.0`. |
| `report_id`, `repository_id`, `created_at` | Immutable comparison UUID, opaque local repository identifier, and creation timestamp. |
| `requested_base`, `requested_head` | Ref expressions supplied by the caller. |
| `base_tip_sha`, `merge_base_sha`, `head_sha`, `branch` | Resolved base tip, effective comparison base, target commit, and target branch when known. The dashboard's **Base** hash is the merge base. |
| `comparison_policy` | `unique_merge_base` uses the shared ancestor as the starting snapshot. |
| `coverage` | `complete` indicates the run recorded no unresolved diagnostics. `partial` indicates one or more coverage gaps. Even complete runs are bounded by the supported analysis. |
| `files` | Git changes from the merge base to the target commit. |
| `findings` | Observed existing consumers of changed targets, with source witnesses. IDs are indexed by position, for example `/findings/0`. |
| `diagnostics` | Coverage gaps and unresolved conditions, indexed as `/diagnostics/N`. |
| `safe_additions` | Source witnesses for recognized additive changes. A verified addition can coexist with baseline or manual-review diagnostics. |
| `graph` | Witnessed graph subset with nodes, edges and finding paths. An older payload can omit this field. An empty graph can represent a valid comparison with no findings. |

Partial coverage can arise from ambiguous names, confirmation limits in
migration replay, unsupported syntax, parse failures, dynamic SQL, or
remote database links. Zero findings under partial coverage means the
current analysis witnessed no impacts. Check the gates before deciding how
to act.

### Fields within evidence and graph records

| Record | Fields |
|---|---|
| Finding | `rule_id` is the analysis rule. `target_id` is the changed symbol. `consumer_id` is the dependent symbol. `certainty`, `confidence` and `evidence` explain the witnessed claim. |
| Source evidence | `revision` is the base or head side. `file`, `line` and optional `end_line` locate the span. `snippet` is the captured text. `rule_id`, `adapter` and `certainty` give provenance and strength. |
| Diagnostic | `rule_id` identifies the gap, optional `source_rule_id` the originating observation, and `reason` the explanation. `revision`, `file`, `line` and `snippet` provide context when known. Its `certainty` is unknown. |
| Graph node | `id`, `name` and `kind` identify and label the symbol. `file` and `line` locate it. |
| Graph edge | `id` identifies the witness. `source_id` is the consumer, `target_id` its dependency. `relationship`, `certainty` and `evidence` describe the hop. |
| Graph path | `finding_id` points to the comparison finding. `target_id`, `consumer_id` and `certainty` state its endpoints and strength. Read `edge_ids` in order from the changed target outward. |
| Git file delta | `evidence_kind=history`, `parent` and `child` identify the Git comparison. `kind` holds the Git change code, such as `A`, `M`, `D` or `R`. `old_path`, `new_path`, `old_blob`, `new_blob` can be null on an absent side. `similarity` describes rename similarity when available. |

### Finding kinds

`ml_training_serving_skew` indicates that statically visible contracts of
paired training and serving code diverged. Review the evidence on both
sides for changed columns or preprocessing, then check the live feature
schema and model compatibility before rollout. Its certainty is capped at
inferred. Notebook evidence includes a one-based `#cell-N` suffix and a
line within that cell. The planner adds ML lifecycle checks when findings
reach ML components.

| `finding_kind` | What the evidence supports | What to check |
|---|---|---|
| `schema_change` | A schema or other structural contract change and its consumers. Older v1 reports default to this kind. | Inspect the surviving head reference and preserve compatibility or update the consumer. |
| `call_graph` | A callable dependency such as a surviving call to a removed definition. | Follow the chain to entry points and update or reroute callers. |
| `behavioral_body_change` | A static callable body changed and surviving callers may observe different behavior. At most inferred. | Compare both bodies and run focused behavioral tests on callers. |
| `behavioral_write_to_read` | A new or modified static data write may affect surviving readers and their callers. At most inferred. | Inspect `writer.writer_id`, `writer.operation` and `writer.evidence` for the originating head write. Then inspect the reader evidence and graph hops to understand which predicates or results may change. |
| `python_signature_break` | A callable's parameter contract changed. A confirmed direct call binds to the old signature and fails against the new one. | Inspect the head call arguments. For unpacking or indirect calls, confirm the actual argument shape before rollout. |
| `typescript_signature_break`, `javascript_signature_break`, `java_signature_break` | A callable's positional or type contract changed. Static incompatibility can establish a direct TypeScript or Java break. JavaScript arity changes and unresolved dispatch require review. | Check the head call shape, Java overload, and whether spread arguments or dynamic dispatch affect the result. |

Caller lookup reports `commit_sha`, the target occurrence and canonical IDs,
all `direct_calls`, and one strongest chain in `callers` per reachable
static caller. The `hops` are ordered outward from the target and carry
source evidence. The report describes one committed ref and has no history-
derived dependency edges or working-tree evaluation.

## Dashboard labels and numbers

**Ready** refers to the current committed pair's release preflight and
approved in-scope gates. The audit stays with the originating report and
becomes stale when the comparison's effective commit pair changes. A
preview has a capture digest and carries no head commit identity. See the
[workflow guide](workflow-governance.md) for decision states and CI exits.

| Display | Meaning |
|---|---|
| Confirmed and inferred impacts | Counts of findings at those certainty levels. A changed symbol may have multiple consumers. |
| Behavioral reviews | A subset of findings that call for reviewing changed behavior, including callable-body and write-to-read findings. |
| Safe additions | Number of positive safe-addition evidence entries. |
| Changed-scope unknowns | In-scope diagnostic rows plus findings whose certainty is unknown. Scoped paths are derived from changed files, finding evidence, graph nodes, and safe-addition evidence. |
| Baseline diagnostics | Out-of-scope diagnostic rows. The base and head can each report the same limitation. |
| Verification | The result of structural verification, or **Not requested**. Manual review and pending checks can be present in an otherwise usable report. |
| In-scope changed-target gates and repo-wide baseline diagnostics | Counts of gate rows in each bucket. Gate counts can differ from the banner because finding-linked gates and generic review requirements can also be listed. |
| Inspector finding, consumer, file, target, and certainty | A finding pointer, the affected definition and source file, its changed dependency, and certainty. The selected finding opens the exact source witnesses and hop-by-hop path. |
| Coverage and omissions in the risk tab | Report coverage and how many findings or diagnostics were left outside the synthesis budget. |

Gate tables show **Citation**, **Rule**, **File**, **Line**, and **Reason**.
Blank citations or locations can occur for general review requirements.
The graph legend distinguishes confirmed, inferred, unknown and the
changed target. Use the inspector and gates as the underlying evidence.

## Grounded synthesis

`schema_version` versions the output and `report_id` binds it to its
comparison. `budgets` records `max_findings`, `max_diagnostics`,
`max_evidence`, `max_bytes`, and `timeout_seconds`.
`omitted_findings` and `omitted_diagnostics` count observations outside
the budget. `diagnostics_count` and `coverage` retain the original report
context. The `specialists` entries identify the schema/database,
application/API, and evidence-risk roles.

Each specialist's `claims` contain `finding_id`, `evidence_ids`,
`certainty` and a host-rendered `statement`. A risk claim can point to
a diagnostic through the `finding_id` field. Claim evidence must belong
to its cited observation. The validator rejects unknown IDs, evidence
from the wrong fact, and certainty upgrades. The `fallback` marker, if
present, explains `timeout`, `provider_error`, `invalid_response` or
`capacity`. Omission counts and fallback apply to the advisory synthesis.
The underlying deterministic report remains available.

## Migration planning and verification

`schema_version`, `report_id`, and `report_digest` tie a plan to its
comparison. `strategy` selects the plan shape. `targets` and
`consumers` contain canonical IDs. `evidence_ids` cites deterministic
findings or safe additions. `advisory_finding_ids` records validated
synthesis pointers used for context. `manual_gates` contain a `reason`
and optional `evidence_id`. Each `steps` entry has a `phase`, `action`,
`rollback_trigger`, and reviewer `checks`.

- `additive` uses positive evidence for safe additions and focuses on
  expand and validate. Review unresolved gates even on this fast path.
- `phased` uses expand, backfill, validate, switch, observe, and contract
  to manage changes with impacted consumers.
- `review` requests manual planning when evidence does not warrant either
  plan shape.

The verification report carries `schema_version`, `report_id`,
`status` and `checks`. Each check has a `name`, a `status` of
`passed`, `failed`, `manual` or `pending`, a `detail` explanation,
and an optional `evidence_id`. The overall status is `passed`,
`failed`, `manual_review` or `pending`. The verification table displays
these fields as **Result**, **Check**, **Evidence**, and **Detail**.
Passing `preflight.plan_contract` means the plan matches its comparison.
Inspect pending post-step checks and collect operational sign-off before
executing any change outside ImpactAnalyser.

## Other command and API outputs

| Output | Fields and interpretation |
|---|---|
| Inventory | `schema_version`, `repository_root`, `files` with `path`, `file_type`, `size_bytes`, `migration`, `symbols`. `parse_failures` entries have `path`, `parser`, `error_type`, `message`, `line`. `skipped_files` entries have `path` and `reason`. |
| Python definitions | `id`, `name`, `node_type`, `source_file`, `source_line`, `metadata`, and any `evidence` attached to the node. |
| Oracle declaration | `supported_constructs` and `limitations` summarize conservative Oracle coverage. |
| History commit or file query | `schema_version`, `evidence_kind`, `head_sha`, `coverage`, `files` and `diagnostics`. `revision` identifies a commit with `sha`, `tree`, `parents`, `author`, `timestamp`, `message`, and `merge`. `blame` entries have `sha`, `origin_path`, `origin_line`, `line`, `boundary`, and `evidence_kind`. `change_frequency` for a file query counts distinct child commits per path. |
| History symbol query | `schema_version`, `evidence_kind`, `head_sha`, `symbol`, `coverage`, `occurrences`, `events`, `changed_commits`, `change_frequency`, `frequency_policy`, and `diagnostics`. Occurrences carry `revision`, `blob`, `canonical_id`, `occurrence_id`, `file`, and `evidence`. Events describe `parent`, `child`, `kind`, and `before` or `after` edges with revision and relationship. History gaps identify `sha` and `reason`. |
| HTTP health and report list | Health has `status`, `version`, `api_version`, `report_schema_version`. List entries expose `report_id`, `repository_id`, `requested_base`, `requested_head`, and `created_at`. |
| Versioned HTTP detail | `report` is the comparison. `gates` contains `in_scope` and `baseline` arrays whose rows pair a `gate` and optional `diagnostic`. `synthesis`, `migration_plan`, and `verification` hold their report contracts when available. |

## Exit codes and HTTP errors

| Surface | Code | Meaning |
|---|---|---|
| CLI | `0` | Command succeeded. A usable report can still include partial coverage, pending checks or manual review. |
| CLI | `1` | Execution or input artifact failure, or a failed migration verification. Read the error or verification payload for details. |
| CLI | `2` | Invalid command usage, arguments or option value. Check `--help`. |
| HTTP | `200`, `201` | Read succeeded or comparison created, respectively. |
| HTTP | `400` | The supplied repository or refs are unavailable, invalid or outside the configured scope. |
| HTTP | `404` | Report not found or expired. |
| HTTP | `422` | Invalid request fields, report UUID or list limit. |
| HTTP | `503` | Report storage is unavailable or a stored record cannot be read safely. |
