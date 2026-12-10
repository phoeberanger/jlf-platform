# ADR 0002: Outbox pattern for session events, direct dual-write for reference data

**Status:** Accepted

## Context

Every operational change must also reach the S3 Bronze layer, because the analytics and rankings are built from Bronze. Writing to two systems in one request is not atomic: the database can commit while the S3 write fails, and the event is then missing from Bronze with no error.

## How the decision was reached

The first design reviewed SQS as unnecessary at this volume. The first build wrote to PostgreSQL, then to S3, and sent the event to SQS only if the S3 write failed. That still had a gap: if the Lambda stopped after the commit and before the fallback, the event was lost.

The question that changed the design was "Outbox plus polling worker: should I do that instead?" The answer was yes, for session events. SQS came back into the design for a different reason: not to absorb load, but to separate the relay from the S3 writer.

Reference data took a different path. Two children were ranked in an "Unknown" age bracket because a static seed file did not include them. Updating the seed by hand was rejected. Registration now writes each child to `children_dim/` in Bronze. Later, the honouree history used for repeat prevention was also a static seed, and it was replaced the same way: the approver writes each approved honouree to PostgreSQL and to Bronze.

## Decision

- **Session events (check-in, checkout)** use the transactional outbox. The API writes the business record and an outbox row in one PostgreSQL transaction. A relay worker runs every minute, claims rows with `FOR UPDATE SKIP LOCKED` and sends them to SQS. The `bronze-writer` Lambda writes each event to S3 with the event ID as the object key.
- **Reference data (`children_dim`, `monthly_honorees`)** is written to PostgreSQL and S3 directly in the same request.

## Options considered

- **Dual-write for everything.** Simplest, but session events are the data the rankings depend on. A silent loss changes who is honoured.
- **Change data capture (Debezium).** Reliable, but it needs Kafka or a similar platform. At about 300 events per day, that is more infrastructure than the problem justifies.
- **Static seed files for reference data.** No infrastructure, but someone must remember to update them, and the failure is silent.

## Consequences

- A session event cannot be lost: if the transaction commits, the outbox row exists and is sent eventually.
- The key is the event ID, so a retry overwrites the same object. Delivery is at least once and the result is idempotent.
- Reference data can still miss Bronze if the S3 write fails after the commit. This is accepted because the volume is low and each record can be written again from PostgreSQL.
