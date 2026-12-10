# ADR 0004: One dbt codebase that runs on Athena and DuckDB

**Status:** Accepted

## Context

Production dbt runs on Athena. To test a change there, a contributor needs an AWS account, credentials and real data. JLF's data is about children, so real data cannot be shared, and credentials must not go into CI.

## How the decision was reached

This came from preparing the repository for publication. A reviewer needs to see the selection rules work, not only read them. The options were to give CI access to AWS, to keep a separate test project, or to make the existing models run on a second, local engine. The third option kept one source of SQL.

The work showed why parity must be proven, not assumed. DuckDB's `date_diff('year', ...)` counts calendar boundaries, not full years, so a child's age bracket came out differently on the two engines until age was calculated with `date_sub`. dbt also overwrote a seed file when the seed path was absolute, so the local runner uses a relative path.

## Decision

Run the same dbt models on two engines:

- **Athena** in production.
- **DuckDB** locally and in GitHub Actions, reading synthetic data written in the same layout as S3 Bronze.

Where the SQL dialects differ, models call a small set of macros (`macros/cross_engine.sql`) that use `adapter.dispatch`. The Athena version of each macro emits exactly the SQL the models used before.

## Options considered

- **Athena only.** CI would need AWS keys and would cost money on every push.
- **A separate test project.** Two copies of the SQL drift apart, so the tests no longer prove anything about production.

## Consequences

- CI holds no credentials and costs nothing. Anyone can run the full pipeline with one command.
- Parity was checked: the compiled Athena SQL still uses the original functions, and the Athena results were unchanged (51 of 51 checks passing).
- Each new function must be checked on both engines.
