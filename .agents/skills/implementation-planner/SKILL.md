---
name: implementation-planner
description: Plan a bounded implementation when a feature crosses modules or changes a public contract.
---

# Implementation Planner

Turn a requested behavior into independently verifiable engineering steps.

## Workflow

Trace the current entry point through its consumers and tests. Identify the contract that changes first. Order slices by data dependency and give each an observable acceptance check.

## Expected output

A scoped plan naming affected modules, compatibility decisions, test cases, and unresolved choices.

## Verification

Walk one representative input through the proposed slices. Each step should produce a checkable result.
