# ADR 0006: Athena partition projection, not Glue crawlers

**Status:** Accepted

## Context

Bronze events are stored under `event_type=<type>/dt=<date>/`. A new date partition appears every day. Athena must know a partition exists before a query can read it.

## How the decision was reached

The problem appeared in practice: Athena returned no events after 22 February 2026, although the files were in S3. The table had no record of the new partitions. Partition projection was added to the `bronze_checkouts_raw` table, and the missing days became visible at once.

That exposed a second fault. With projection on, dbt could not read nested JSON fields such as `envelope.event_id`. The fix was to declare `envelope` and `payload` as explicit struct columns in the table schema.

## Decision

Use Athena partition projection on the Bronze tables, starting from 2026-02-01. Athena calculates partition locations from the table properties at query time.

## Options considered

- **Glue crawler.** Runs on a schedule and costs money per run. New data is invisible until the next crawl.
- **`MSCK REPAIR TABLE`.** A manual or scheduled step. It gets slower as partitions grow, and someone must remember to run it.

## Consequences

- New data can be queried as soon as it is written. No crawler or repair step exists to fail.
- The table schema is explicit, so a change in the event shape shows up as a dbt error, not as silently missing columns.
- The partition scheme is fixed in the table properties. A change to the S3 layout needs a change to the table definition.
