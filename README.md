# Jamaica Literacy Foundation: Data Platform

The Jamaica Literacy Foundation (JLF) is a reading recognition programme for children across Jamaica's 14 parishes. Children read at their local library branch. Each month, the most consistent reader in each parish and age group is recognised as an honouree. At year end, readers receive scholarships funded by donors, paid directly to families and recorded on a public ledger.

## Why this exists

I had the idea for JLF years ago, long before I had the technical skills to build it. It sits where four things meet:

- **Literacy.** Reading is the foundation that all other learning stands on. A child who reads well can teach themselves almost anything; a child who struggles falls further behind each year. JLF rewards the habit that builds literacy: reading consistently.
- **Libraries.** For many children, the public library is the only place to borrow books, study in quiet and get online for free. When libraries are underfunded, the children with the fewest alternatives lose the most. My research this year showed me how much Jamaica's libraries need advocates, so JLF directs funds to library improvements as well as to children.
- **Community.** The programme connects groups that rarely meet: donors, librarians and the families in each parish.
- **Transparency.** Most donors never learn what happens after they give. They are asked to trust, not shown. JLF is designed to replace that trust with a public ledger: a record that anyone can read, listing every donation (donor or "Anonymous", amount and parish) and every payment out (each scholarship paid to a family, each allocation to a library). Money in can be matched to money out, with no middlemen in between, so a donor can follow their gift to the scholarship or library it funded.

The goal is change at a systemic level, not a one-off campaign. This repository holds the data platform that makes that possible. It turns each of these aims into something anyone can measure and check: who read, how consistently, who was recognised, and where the money went.

> **Status: built, paused before launch.**
> The platform ran end to end on AWS in a development environment from February to July 2026. The launch date is to be announced. To keep running cost near zero until launch, the operational database is kept as an encrypted snapshot and all schedules are disabled.
>
> **All names in this repository are fictional demonstration data.** No real child's data is stored here.

## Architecture

```mermaid
flowchart LR
    subgraph Ingest["Ingest"]
        PWA["Librarian PWA<br/>offline-first, IndexedDB"]
        APIGW["API Gateway<br/>JWT authorizer"]
        API["Lambda: api"]
        PG[("PostgreSQL<br/>operational store<br/>+ outbox table")]
    end

    subgraph Lake["Data lake"]
        RELAY["Lambda: outbox-relay-worker<br/>every minute"]
        SQS["SQS + DLQ"]
        BW["Lambda: bronze-writer"]
        BRONZE[("S3 Bronze<br/>Object Lock")]
        DBT["dbt on Athena<br/>staging → marts → gold"]
        GOLD[("S3 Gold<br/>scores and rankings")]
    end

    subgraph Monthly["Monthly selection"]
        SCHED["EventBridge Scheduler<br/>1st of month, 06:00 Jamaica"]
        SFN["Step Functions"]
        GEN["Lambda: honoree-generator"]
        HUMAN{{"Human approval<br/>via email link"}}
        APPR["Lambda: honoree-approver"]
    end

    subgraph Serve["Public"]
        SITE["Public site<br/>S3 + CloudFront"]
    end

    PWA -->|Cognito login| APIGW --> API --> PG
    PG --> RELAY --> SQS --> BW --> BRONZE --> DBT --> GOLD
    SCHED --> SFN --> GEN
    GOLD --> GEN --> HUMAN --> APPR
    APPR --> PG
    APPR -->|honouree history| BRONZE
    SITE -->|/public routes| APIGW
```

### How data moves

1. **Capture.** A librarian checks a child in and out on the PWA. The PWA writes to IndexedDB first, so it keeps working when the branch internet connection drops, and syncs when the connection returns.
2. **Record.** The `api` Lambda writes the session and an outbox event in one PostgreSQL transaction. If the API reports success, the event exists.
3. **Land.** The relay worker publishes pending outbox events to SQS. The Bronze writer stores each event as one JSON file in S3 Bronze, under a key derived from the event ID, so a retry overwrites the same file instead of creating a duplicate.
4. **Transform.** dbt on Athena builds staging models, session and book facts, monthly metrics, scores and rankings.
5. **Select.** On the 1st of each month, Step Functions runs the honouree generator. The generator reads the rankings, emails the list to an administrator, and waits up to seven days for approval. Nothing is published without a human decision.
6. **Record the decision.** The approver Lambda writes honourees to PostgreSQL and to S3. dbt reads that history to stop the same child being selected in consecutive months.

## Repository map

| Folder | Contents | AWS resource |
|---|---|---|
| `apps/librarian-pwa/` | Offline-first librarian app | S3 `jlf-librarian-portal` + CloudFront |
| `apps/public-site/` | Public site, parish pages, ledger | S3 `jlf-public-site` + CloudFront |
| `lambdas/api/` | Check-in, checkout, registration, librarian routes | `jlf-api` |
| `lambdas/outbox-relay-worker/` | Outbox to SQS relay | `jlf-outbox-relay-worker-dev` |
| `lambdas/bronze-writer/` | SQS to S3 Bronze writer | `jlf-bronze-writer-dev` |
| `lambdas/auto-checkout-sessions/` | Closes sessions left open at end of day | `jlf-auto-checkout-sessions-dev` |
| `lambdas/honoree-generator/` | Reads rankings, requests approval | `jlf-honoree-generator-dev` |
| `lambdas/honoree-approval-endpoint/` | Receives the approval decision | `jlf-honoree-approval-endpoint-dev` |
| `lambdas/honoree-approver/` | Records approved honourees | `jlf-honoree-approver-dev` |
| `stepfunctions/` | Monthly workflow definition | `jlf-honoree-workflow-dev` |
| `dbt/` | Transformation models and tests | Athena `jlf_silver`, `jlf_gold` |
| `infra/schedules/` | Exported schedule configuration | EventBridge |

## Scoring model

Each child receives a monthly score out of 100, built from four factors. Each factor is capped, so no single behaviour can dominate.

| Factor | Weight | Calculation | What it rewards |
|---|---|---|---|
| Consistency | 40 | `min(visit_days / 16, 1) × 40` | Regular visits across the month |
| Volume | 30 | `min(books / 20, 1) × 30` | Books completed |
| Diversity | 20 | `min(genres / 5, 1) × 20` | Range of genres read |
| Completeness | 10 | `sessions_with_a_book / sessions × 10` | Sessions closed with a book logged |

Consistency carries the most weight on purpose. A child who visits steadily all month scores higher than a child who reads many books in one week.

Children are ranked within their parish and age bracket: Primary (6 to 11) and Secondary (12 and over). A child selected in any of the previous three months is not eligible.

Source: `dbt/models/marts/int_monthly_metrics.sql`, `fct_monthly_scores.sql`, `fct_monthly_rankings.sql`.

## Data quality

Every dbt run is followed by tests. In addition to schema tests, custom tests check that:

- each parish, age bracket and month has exactly one rank 1;
- every score stays within its bounds;
- no checkout happens before its check-in;
- minutes read are never negative;
- no book has a blank title.

Health models (`rpt_bronze_health_daily`, `rpt_silver_health_daily`) report pipeline freshness and volume. `rpt_anomaly_detection` flags three patterns that can indicate gaming or a fault: sudden session spikes, branches that go silent, and activity concentrated on one child.

## Safeguarding by design

- **Public display rule.** Children appear publicly as first initial, surname, parish and age only. A first name is never shown.
- **Policy acknowledgement.** Librarians acknowledge the safeguarding policy at every login. Changing the policy version forces everyone to acknowledge it again.
- **Authenticated capture.** Every event carries a librarian identity from Cognito, verified at the API Gateway before any code runs.
- **Consent and anonymisation.** Recognition consent is recorded for each child. Anonymisation removes a child's personal data and excludes them from every API query.
- **Known limitation.** The monthly ranking does not yet check recognition consent, because the Bronze child record does not carry the consent flag. Adding it is the next safeguarding change.
- **No real child data in this repository.** All names are fictional.

## Running cost

| State | Approximate monthly cost |
|---|---|
| Paused (now) | about US$2, mostly snapshot storage |
| Development environment, running | about US$20 to 25 (estimate, mostly the database) |

## Running it yourself

The data pipeline runs locally on synthetic data. No AWS account is needed.

```bash
python3 -m venv .venv
.venv/bin/pip install "dbt-core~=1.11.0" "dbt-duckdb~=1.10.0"
scripts/run_local.sh
```

The script generates a five-month programme season (14 fictional branches, about 200 children) in the same file layout as S3 Bronze. It then builds every model on DuckDB and runs every test.

The synthetic season contains planted cases with known correct outcomes: a repeat honouree, a tie, a child on an age-bracket boundary, and one case for each anomaly signal. Golden tests in `dbt/tests/synthetic/` check each outcome. In production the same models run unchanged on Athena; the macros in `dbt/macros/cross_engine.sql` handle the differences between the two engines.

## Architecture decisions

The main design choices are recorded as short ADRs in [`docs/adr/`](docs/adr/README.md): why PostgreSQL, why the outbox, why Object Lock runs in Governance mode, why one dbt codebase runs on two engines, why a human approves every honouree, and what changed after the December 2026 audit.

## Image credits

Some images on the public site are AI-generated and are labelled on the site. See [`CREDITS.md`](CREDITS.md).

## Author

Built by Phoebe Ranger.
