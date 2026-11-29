# Architecture

ImpactAnalyser uses adapters to translate repository artifacts into a shared intermediate representation (IR). The IR contains dependency nodes, dependency edges, findings, evidence locations, and confidence/status metadata. A deterministic impact engine traverses the dependency graph. Optional agents interpret structured findings to propose migration plans and tests. A verification stage checks the plans and test results.

## Safety
The first release is read-only. Repository scanning is local and offline by default. No production database connections, migration execution, or automatic source edits are permitted.

## Oracle limitations
The initial Oracle adapter is intentionally conservative. SQLGlot parses SQL dialect constructs but does not provide complete PL/SQL grammar coverage. Dynamic SQL, synonyms, database links, conditional compilation, and complex package-body semantics require dedicated handling and must be surfaced as coverage gaps.
