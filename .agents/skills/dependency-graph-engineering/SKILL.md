---
name: dependency-graph-engineering
description: Design or modify shared graph representation, deterministic linking, or impact traversal semantics.
---

# Dependency Graph Engineering

Maintain the graph machinery consumed by cross-layer dependency tracing.

## Workflow

Trace one producer through resolution to a graph query. State edge orientation and identity rules. For changes to resolution or traversal use [graph cases](references/graph-cases.md).

## Expected output

A graph contract or implementation with explicit edge direction, ambiguity behavior and path-level evidence.

## Verification

Permute node and reference order. Compare canonicalized results and trace each emitted edge back to its evidence.
