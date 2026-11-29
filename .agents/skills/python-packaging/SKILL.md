---
name: python-packaging
description: Diagnose or change Python distribution metadata, wheel contents, extras, or installed CLI entry points.
---

# Python Packaging

Verify what a consumer receives from the built distribution.

## Workflow

Inspect pyproject.toml and src layout. Build a wheel using the declared backend, inspect its archive and metadata, then install it in a fresh environment. Run the console entry point from outside the checkout.

## Expected output

Artifact identity, interpreter, dependency or entry-point changes, and clean-install smoke results.

## Verification

Check that imports resolve inside the installed distribution and that the requested command works without repository PYTHONPATH or editable installation.
