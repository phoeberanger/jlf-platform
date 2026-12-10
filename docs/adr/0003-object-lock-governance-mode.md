# ADR 0003: S3 Object Lock in Governance mode, not Compliance mode

**Status:** Accepted

## Context

Bronze is the record of what happened. Donors and auditors must be able to trust that no one edited history after the fact. But the data is about children, and a guardian can ask for their child's data to be erased.

## How the decision was reached

Object Lock was enabled when the Bronze bucket was created, with a seven-year default retention, the usual retention period for grant and audit records. Governance mode was chosen first for a practical reason: in a development bucket, mistakes must be removable.

Later, an early version of the public safeguards page said the bucket used Compliance mode and that no one could delete a record. That was not true. The December 2026 audit checked the live configuration (`GOVERNANCE`, 7 years) and asked whether Compliance mode would be the better choice for production. It would not, because of erasure. Governance mode stays, now for a stronger reason.

## Decision

Keep S3 Object Lock on the Bronze bucket with a default retention of seven years in **Governance** mode.

## Options considered

- **No lock.** Any user or bug with write access could overwrite or delete history.
- **Compliance mode.** No one can delete a locked object before the retention date, including the root account. A valid erasure request could not be honoured for seven years.
- **Governance mode.** Ordinary users cannot delete or overwrite a locked object. A user with the `s3:BypassGovernanceRetention` permission can, and the request must say so explicitly.

## Consequences

- History is protected against mistakes and ordinary misuse.
- Erasure remains possible, but only for an administrator holding the bypass permission. That permission must be granted to as few people as possible.
- Public text must describe the lock exactly as configured. "No one can delete a record" is a Compliance-mode claim.
- Objects written to the bucket by mistake also cannot be deleted easily. See ADR 0007 (Athena query results).
