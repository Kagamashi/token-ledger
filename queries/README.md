# queries

KQL for the usage dashboard and the chargeback report. **Written, not run:** no query here has
been tried against a real workspace yet.

| File | Answers |
| --- | --- |
| `tokens-by-team.kql` | Which team uses the most tokens |
| `tokens-by-app.kql` | Which app inside a team is responsible |
| `tokens-by-model.kql` | Prompt and completion split per model |
| `throttling.kql` | Who is refused, how often, and by which limit |
| `chargeback-monthly.kql` | Billable usage per team, app and model, for the M3 report |

## Running one

Each file expects the period in `_from` and `_to`; `_to` is exclusive. In the Logs editor of the
workspace, put this line directly above the query, with no blank line between:

```kusto
let _from = datetime(2027-01-01); let _to = datetime(2027-02-01);
```

The workbook in `infra/terraform/envs/lab/workbook.tf` loads the same files and sets the period
from its time picker.

## How a call finds its caller

`ApiManagementGatewayLlmLog` knows the token counts but not who called.
`ApiManagementGatewayLogs` knows who called but not the token counts. `CorrelationId`
connects them. `ApimSubscriptionId` is the team and the `x-app-id` header is the app (ADR-0003,
ADR-0004, ADR-0013 in [docs/DECISIONS.md](../docs/DECISIONS.md)).

## Rules for this directory

- **These queries are the source of truth for cost**, not the Application Insights custom
  metrics, which silently discard data past a cap.
- **The four token queries share one block, copied exactly.** Change it in all of them;
  `tests/test_queries.py` fails if they differ.
- **The M3 chargeback CLI runs `chargeback-monthly.kql` verbatim**, so the workbook and the
  report can never disagree.
- **No blank lines.** The Logs editor ends a query at the first one.
- If every app shows as `unknown`, check that the M1 diagnostic still logs the `x-app-id`
  header. Do not work around it in the query.
- **Never read the prompt or response columns.** Chargeback needs counts, not content.
