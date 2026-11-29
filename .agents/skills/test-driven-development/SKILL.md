---
name: test-driven-development
description: Use a failing behavior test to drive a requested feature or regression fix.
---

# Test Driven Development

Express the behavioral contract before changing its implementation.

## Workflow

Choose the narrowest public seam that observes the defect. Build a temporary fixture, observe the intended assertion fail, implement the smallest correction, then refactor with the test green.

## Expected output

A regression test, implementation delta, and recorded red and green outcomes.

## Verification

Confirm the initial failure exercised the intended behavior. Include a negative or unsupported case when the contract distinguishes it.
