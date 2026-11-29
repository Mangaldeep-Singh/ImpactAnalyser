# Resolution and traversal fixtures

| Fixture | Check |
|---|---|
| Two schemas declare the same display name | Preserve ambiguity until type and namespace rules select one canonical target. Match namespace boundaries explicitly. |
| Python names differ only by case | Preserve both identities. Apply database folding only in the owning dialect. |
| A service references a table | Start an impact query at the table and verify it reaches the service. Check this against the orientation produced by the linker. |
| Parallel edges cite different locations | Preserve both observations and their rule IDs. |
| A cycle includes an inferred edge | Ensure traversal terminates. A path using that edge has at best inferred certainty. |
| A path includes an unknown hop | Return unknown for that path, retain edge evidence and use the weakest confidence when summarizing it. |
