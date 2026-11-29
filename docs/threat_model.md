# Initial Threat Model

- Treat repository contents as untrusted input; do not execute scanned code.
- Do not execute SQL found in repositories.
- Do not load arbitrary project plugins during scanning.
- Keep analysis read-only and operate on a user-selected checkout.
- Redact secrets from logs and reports where detectable.
- Bound file sizes, recursion, parser time, and report output.
- Treat model output as untrusted suggestions; require deterministic validation.
