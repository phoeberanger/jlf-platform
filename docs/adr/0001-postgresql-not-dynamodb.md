# ADR 0001: PostgreSQL for operational data, not DynamoDB

**Status:** Accepted

## Context

The librarian app writes check-ins, checkouts and reading logs. The expected load is about 300 events per day, or about 100,000 events per year, across 14 parishes. The data is relational: a session belongs to a child, a branch and a librarian. Two rules must hold at write time: one open session per child, and one librarian record per Cognito identity.

## How the decision was reached

The first architecture used DynamoDB as the operational store (API Gateway, then Lambda, then DynamoDB and S3). A review of that design asked where it was over-engineered. DynamoDB was one of three answers, with AppSync and SQS. It is designed for high-scale key-value access with known access patterns. JLF has about 5,000 children and unknown access patterns, and its questions are relational. The schema was then built and tested on a local PostgreSQL instance before it moved to Amazon RDS.

## Decision

Use PostgreSQL (Amazon RDS) as the operational store.

## Options considered

- **DynamoDB.** Scales without limit and costs nothing at rest. But each access pattern must be designed in advance, and the integrity rules above would need application code or transactions across items.
- **PostgreSQL.** One small instance handles this load with a large margin. A unique partial index enforces one open session per child (`WHERE checked_out_at IS NULL`). Ad hoc SQL answers new questions without a redesign.

## Consequences

- The database enforces integrity rules, not application code.
- PostgreSQL has a fixed monthly cost, even when idle. While the programme is paused, the instance is deleted and a private encrypted snapshot is kept (about US$1.90 per month).
- Analytics do not run on PostgreSQL. See ADR 0002 and ADR 0004.
