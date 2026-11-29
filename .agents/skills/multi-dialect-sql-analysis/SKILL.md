---
name: multi-dialect-sql-analysis
description: Design or verify static PostgreSQL or Oracle extraction rules for supplied SQL or PL/SQL artifacts.
---

# Multi Dialect Sql Analysis

Translate dialect-specific observations into adapter-local symbols and references.

## Workflow

Establish dialect from supplied context. Select fixtures for the exact syntax under review using [dialect cases](references/dialect-cases.md). Separate successful parsing from verified extraction.

## Expected output

A per-dialect extraction result or rule with canonical identifiers, source spans, certainty, and explicit coverage gaps.

## Verification

Test identical-looking names under both dialects and include malformed or unsupported input. Check reported lines against the original fixture.
