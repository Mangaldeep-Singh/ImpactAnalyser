# ImpactAnalyser — Agent Instructions

## Mission
Build a reliable, evidence-backed change-impact analysis product. Prefer correctness and explicit uncertainty over broad but speculative claims.

## Engineering rules
- Keep core analysis deterministic; use LLMs only for bounded interpretation and planning.
- Every dependency finding must include source evidence and a confidence classification.
- Distinguish confirmed, inferred, and unknown relationships.
- Never claim complete Oracle PL/SQL parsing. Report unsupported syntax and coverage limits.
- The initial product is read-only. Never execute migrations or modify scanned repositories.
- Do not access production databases or require production credentials.
- Add tests for every parser, analyzer, and risk rule.
- Keep adapters isolated; normalize findings into shared core models.
- Avoid broad exception swallowing and silent parser fallbacks.

## Workflow
1. Inspect existing code and tests before editing.
2. State a concise implementation plan for non-trivial changes.
3. Implement the smallest coherent vertical slice.
4. Add positive, negative, and unsupported-input tests.
5. Run tests and lint; report exact commands and results.
6. Update documentation when behavior or limitations change.

## Evidence
Use repository paths, line numbers, symbols, and snippets where possible. Never fabricate token counts, test results, dependencies, or coverage claims.
