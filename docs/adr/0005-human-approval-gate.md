# ADR 0005: A human approves every honouree, with a seven-day timeout

**Status:** Accepted

## Context

The ranking model selects the top eligible reader in each parish and age bracket. But the data cannot see everything: a family situation, a data error, or a child who has asked not to be recognised. A wrong public recognition of a child cannot be undone.

## How the decision was reached

The human gate was part of the design from the start. Its implementation changed three times.

1. **Approval by command line.** The first working version paused on a Step Functions task token and emailed the raw token. Approval meant running `aws stepfunctions send-task-success` by hand. No one outside engineering could approve.
2. **Approval by link.** An approval endpoint was added behind API Gateway, so the email carries a link that returns the token. The task token is the credential: it is long, random, and valid only while that run waits.
3. **A timeout.** An early design let the workflow wait with no limit. The deployed workflow waits at most seven days.

The original plan also had Step Functions run dbt and its tests before generating candidates. The built version is simpler: the daily dbt run builds and tests the rankings, and the workflow reads them.

## Decision

The monthly workflow pauses on a task token (`waitForTaskToken`) after it generates the candidates. It emails the list through SNS with an approval link and waits up to seven days (`TimeoutSeconds: 604800`). Only an approval records honourees. If no one approves, the run fails and nothing is recorded.

## Options considered

- **Fully automatic.** Faster, but an error becomes public before anyone sees it.
- **Manual selection.** Loses the consistency and transparency of the scoring model.
- **Wait with no timeout.** Old runs stay open and could be approved months later by mistake.

## Consequences

- The system fails safe: no decision means no honourees, never wrong honourees.
- While the programme was paused, six monthly runs ended by timeout. This is the gate working as designed.
- The approval link uses GET. Link scanners in email clients can follow GET links, so approval will move to POST behind a confirmation page.
