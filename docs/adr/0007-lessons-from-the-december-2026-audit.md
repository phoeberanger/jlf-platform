# ADR 0007: Operating changes from the December 2026 audit

**Status:** Accepted

## Context

Before publishing the code, every deployed resource and every selection rule was checked against what it was meant to do. The audit found five faults in the selection logic (fixed and tested, see the commit history) and the operating issues below.

## Decisions

1. **Deployed code is the source of truth.** Earlier in the build, the local copy of the API Lambda had drifted far from the deployed function (about 37 KB locally against 9 KB deployed). Every Lambda in this repository was downloaded from AWS, not copied from a local folder.
2. **One trigger per schedule.** An EventBridge rule (06:00 UTC) and an EventBridge Scheduler schedule (11:00 UTC, 6:00 am Jamaica time) both started the monthly workflow. The Scheduler schedule stays, because it supports time zones. The rule will be removed.
3. **No `current_date` inside test logic.** The anomaly model read the current date, so its result changed from day to day and could not be tested. It now reads a dbt variable (`anomaly_as_of`) and uses the current date only when the variable is not set.
4. **Athena query results go to their own bucket.** Some query results were written into the Bronze bucket, where Object Lock keeps them for seven years. Results must go only to `jlf-athena-results-dev`.
5. **Pause means pause everything.** After the database was deleted, the outbox relay still ran every minute and failed every time. All four schedules are now disabled, and their configurations are saved in `infra/schedules/`.

## Consequences

- What the repository shows is what ran in AWS.
- Each monthly run will start once.
- The anomaly rules have golden tests with fixed results.
- A paused system costs almost nothing and produces no error noise.
