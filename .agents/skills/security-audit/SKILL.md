---
name: security-audit
description: Audit a scanner or reporting change when asked to assess trust boundaries or untrusted-input handling.
---

# Security Audit

Assess exposure at the boundary between checkout contents and the analyzer.

## Workflow

Read docs/threat_model.md. Trace selected files through traversal, decoding, parsing and report emission. Check link handling, size bounds, loader selection and disclosure of source material using static inspection and benign fixtures.

## Expected output

Findings with source location, prerequisite, affected boundary, likely consequence and defensive remediation.

## Verification

Tie each finding to a reachable code path. Mark platform assumptions and unverified exposure explicitly.
