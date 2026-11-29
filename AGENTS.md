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

# Git Workflow and Commit History Rules

Git version control is mandatory for ImpactAnalyser.

## 1. Repository setup
- Maintain the project in the GitHub repository `ImpactAnalyser`.
- Use `main` as the stable branch.
- Develop features in appropriately named branches, such as `feature/repository-inventory` or `feature/git-history-engine`.
- Never commit directly to `main` unless explicitly instructed.

## 2. Commit frequency
Codex must create commits periodically throughout implementation.

Create a commit whenever:
- A logically independent feature is completed.
- A meaningful implementation step is completed and tested.
- A bug fix is completed and regression tests pass.
- A refactoring step is complete and existing tests pass.
- Documentation or architecture changes form a coherent unit.

Do not wait until an entire milestone is complete.

As a general guideline, commit after approximately 30–90 minutes of meaningful implementation work, or sooner when a logical unit is complete. This is a guideline, not a requirement to create artificial commits.

## 3. Commit quality
- Use Conventional Commits.
- Keep commits small, focused and independently understandable.
- Never combine unrelated changes in one commit.
- Include relevant tests with implementation changes.
- Never commit failing or knowingly broken code without explicit approval.
- Do not create empty commits or misleading commit messages.

Examples:
- feat(inventory): add deterministic repository scanning
- test(inventory): cover symlink and encoding edge cases
- fix(git): handle detached HEAD repositories
- refactor(graph): separate symbol resolution from adapters
- docs(architecture): document canonical identifier strategy

## 4. Before every commit
1. Inspect `git status`.
2. Review `git diff`.
3. Check for accidentally modified or unrelated files.
4. Run relevant tests and lint checks.
5. Check for secrets, credentials, tokens, database dumps and generated files.
6. Stage only the intended files.
   Review `git diff --cached` before committing, including newly added files.
7. Create the commit.
8. Verify the commit with `git log -1` and `git status`.

## 5. Git safety
- Never use `git reset --hard`, force push, destructive checkout, or history rewriting without explicit approval.
- Never amend or rewrite existing commits without explicit approval.
- Never push to GitHub without explicit authorization.
- Never commit `.env`, credentials, private keys, access tokens, or local database files.
- Do not change the user's Git identity or GitHub authentication configuration.
- Preserve user-created and uncommitted changes.
- If the working tree contains unrelated user changes, do not overwrite or include them.

## 6. End-of-session report
At the end of every development session, report:
- What was implemented.
- Tests and lint checks executed and their results.
- Commits created, including their hashes.
- Remaining uncommitted changes, if any.
- Current branch and working-tree status.
- Next recommended task.

## 7. GitHub synchronization
- Local commits and GitHub pushes are separate operations.
- Create local commits automatically when the above conditions are met.
- Push only after explicit user authorization.
- Never claim a change is backed up on GitHub unless the push succeeds.
