# Architecture decision records

Each record explains one decision: the context, what was chosen, what was rejected and why, and what it costs.

| ADR | Decision |
|---|---|
| [0001](0001-postgresql-not-dynamodb.md) | PostgreSQL for operational data, not DynamoDB |
| [0002](0002-outbox-for-sessions-dual-write-for-reference-data.md) | Outbox for session events, dual-write for reference data |
| [0003](0003-object-lock-governance-mode.md) | S3 Object Lock in Governance mode, not Compliance mode |
| [0004](0004-one-dbt-codebase-two-engines.md) | One dbt codebase that runs on Athena and DuckDB |
| [0005](0005-human-approval-gate.md) | A human approves every honouree, with a seven-day timeout |
| [0006](0006-partition-projection.md) | Athena partition projection, not Glue crawlers |
| [0007](0007-lessons-from-the-december-2026-audit.md) | Operating changes from the December 2026 audit |
