# Plan

Milestones for token-ledger. The research behind every design choice here, with sources and
access dates, is in [docs/DECISIONS.md](docs/DECISIONS.md).

**Status on 2027-01-01:** M0 and M4 are done, including the web page. M1, M2 and M3 are written but
have never run against Azure, which is parked until 11 January 2027. See [NEXT.md](NEXT.md) to
resume.

| Milestone | Deliverable | Status |
| --- | --- | --- |
| M0 | Repo scaffold, decision log, price table, CI | **Done** |
| M1 | Terraform: APIM + Foundry deployment + observability | Written, not applied |
| M2 | KQL queries and an Azure Workbook | Written, not run |
| M3 | Chargeback CLI producing monthly per-team CSVs | Written, not run on real data |
| M4 | PTU vs pay-as-you-go break-even calculator, command line and web page | **Done** |

---

## M0 — Scaffold (done)

- [x] Repository layout, `README.md`, `CLAUDE.md`, MIT license, `.gitignore`
- [x] pre-commit with gitleaks; GitHub Actions CI (green)
- [x] `docs/DECISIONS.md` — every claim sourced and dated
- [x] `docs/ARCHITECTURE.md`, `docs/COSTS.md`
- [x] `prices/foundry-models.yaml` — real meters from the Retail Prices API, not placeholders
- [x] `prices/ptu-models.yaml` — PTU sizing constants for M4
- [x] `token-ledger` CLI with working `prices show / validate / fetch`
- [x] Lab defaults chosen: Sweden Central, three teams with uneven quotas

---

## M1 — Terraform

- [x] Terraform, policies and runbook written; `validate` and `tflint` pass
- [ ] Model quota checked and `terraform plan` reviewed
- [ ] Applied, tested and destroyed

**Goal.** One `terraform apply` stands up a lab where three teams call one model through a
gateway that limits and records them. One `terraform destroy` removes it.

### Resources

| Resource | Notes |
| --- | --- |
| `azurerm_resource_group` | Everything in one group so teardown is one action |
| `azurerm_log_analytics_workspace` | Chargeback source of truth (ADR-0003) |
| `azurerm_application_insights` | Workspace-based, sharing the above |
| `azurerm_cognitive_account` | kind `AIServices`, SKU `S0`, `custom_subdomain_name` set |
| `azurerm_cognitive_deployment` | `gpt-5.4-mini`, `GlobalStandard`, capacity equal to the sum of the team limits (ADR-0009, ADR-0010) |
| `azurerm_api_management` | `apim_sku_name` variable, default `Developer_1` (ADR-0002) |
| `azurerm_role_assignment` | APIM system-assigned identity → **Cognitive Services OpenAI User** on the Foundry account |
| `azurerm_api_management_backend` | Points at the Foundry endpoint |
| `azurerm_api_management_api` + `_api_policy` | Chat completions from a committed OpenAPI file; the `/openai/v1` path, routing and managed identity (ADR-0009, ADR-0011) |
| `azurerm_api_management_product` + `_subscription` | One pair per entry in `var.teams` |
| `azurerm_api_management_product_policy` | Per-team limits and metrics, as below |
| `azurerm_api_management_logger` | Application Insights, connection string + managed identity |
| `azurerm_api_management_diagnostic` (`applicationinsights`) | Sampling 100 for the lab, `metrics_enabled = true` (ADR-0008) |
| `azurerm_api_management_diagnostic` (`azuremonitor`) | Logs the `x-app-id` request header, which carries the app (ADR-0008) |
| `azurerm_monitor_diagnostic_setting` | `GatewayLogs` + `GatewayLlmLogs` categories → Log Analytics |

### Lab defaults

Region **Sweden Central**, matching the seeded price table. Three teams, deliberately
differentiated so the dashboard has something to show and so the quota-exhaustion path
(`403`) is actually reachable during a test rather than theoretical:

```hcl
variable "teams" {
  type = map(object({
    monthly_token_quota = number
    tokens_per_minute   = number
  }))
  default = {
    team-alpha = { monthly_token_quota = 2000000, tokens_per_minute = 20000 }
    team-beta  = { monthly_token_quota = 1000000, tokens_per_minute = 10000 }
    team-gamma = { monthly_token_quota = 500000, tokens_per_minute = 5000 }
  }
}
```

Worst case if every team exhausts its quota is 3.5M tokens/month. At the committed
`gpt-5.4-mini` list price that is under $16 even if every token were output — the
gateway, not the model, remains the cost (see [docs/COSTS.md](docs/COSTS.md)).

Team names are synthetic placeholders and must stay that way: this repo is written as if
already public.

### Policies

The policies are templates in `infra/terraform/envs/lab/policies/`:

- **`team.xml.tftpl`, product scope:** `llm-token-limit`, keyed on the subscription ID, with the
  team's per-minute limit and monthly quota; `llm-emit-token-metric` with the dimensions
  Team, App, Model and Subscription ID, which is four of the five allowed.
- **`api.xml.tftpl`, API scope:** rejects calls without a team product, routes to the Foundry
  backend, removes the caller's credentials and attaches the managed identity token.

### Check to run before the code is final

**Capacity** for `gpt-5.4-mini` Global Standard in the target region, via the model
capacities API. `scripts/lab_preflight.py` asks for it, together with the quota, the providers and
the signed-in account (ADR-0018). It has only been tested with a fake `az`.

The other two unknowns from M0, the log category name and LLM message logging, were settled
from documentation in ADR-0008.

### Manual prerequisite

Custom metrics must be enabled on the Application Insights resource in the portal:
**Usage and estimated costs → Custom metrics (Preview) → With dimensions**. Document this
in the M1 runbook; it is not expressible in Terraform.

### Definition of done

`terraform plan` is clean; the README documents the cost of running it and how to destroy
it; **no `apply` without explicit approval**.

---

## M2 — KQL and Workbook

- [x] Five queries and the workbook written, with offline tests
- [ ] Queries and workbook run against the real workspace

**Goal.** Answer "who spends how much" in the portal, from the same queries the CLI uses, so
the dashboard and the report can never disagree.

Every query builds on the `CorrelationId` join (ADR-0003):

```kusto
ApiManagementGatewayLlmLog
| where TimeGenerated between (_from .. _to)
| join kind=leftouter (
    ApiManagementGatewayLogs
    | project CorrelationId, ApimSubscriptionId, ProductId, ApiId, RequestHeaders
  ) on CorrelationId
| extend App = tostring(RequestHeaders["x-app-id"])
| extend App = iff(isempty(App), "unknown", App)
```

| File | Answers |
| --- | --- |
| `queries/tokens-by-team.kql` | Which team burns the most tokens |
| `queries/tokens-by-app.kql` | Which app inside a team is responsible |
| `queries/tokens-by-model.kql` | Prompt vs completion split per model |
| `queries/throttling.kql` | Who is hitting 429/403, and how often |
| `queries/chargeback-monthly.kql` | The M3 report's query, verbatim |

Deployed as an Azure Workbook via `azurerm_application_insights_workbook`. The real files
collapse split log rows first and keep unmatched calls as `unattributed` (ADR-0013).

Still to do, once the lab exists: run each query against the real workspace and open the workbook.

**Watch for:** `RequestHeaders` is only populated if the diagnostic setting is configured to
log that header. If `x-app-id` is absent from the logs, M1's diagnostic configuration is
wrong, not the query.

---

## M3 — Chargeback CLI

- [x] `chargeback` and `prices refresh` written, with offline tests
- [ ] One real month reconciled against Azure Cost Management

```
token-ledger chargeback --month 2027-01 --out ./out
```

**Reads** Log Analytics via `azure-monitor-query` with `DefaultAzureCredential`.
**Writes** one CSV per team plus a combined roll-up.

The workspace comes from `--workspace-id` or `TOKEN_LEDGER_WORKSPACE_ID`.

Columns: `team, app, model, deployment, deployment_type, calls, calls_without_tokens,
prompt_tokens, completion_tokens, total_tokens, input_price_per_1m, output_price_per_1m,
currency, cost, cost_basis, price_fetched_at`. The roll-up has one row per team.

There is no `cached_tokens` column, because the logs do not separate cached input. All input is
charged at the full rate and the report says it is an upper bound (ADR-0014).

Still to do, once the lab has usage: run one month and reconcile it against Cost Management.

### Rules

- **An unpriced model/deployment/token-type combination fails the run.** Costing an unknown
  model at zero silently understates a bill. `PriceTable.lookup` already raises; do not
  catch it.
- **Every row carries `price_fetched_at`**, so a report traces back to the prices used.
- **Warn when the price table is stale** (over 90 days) and when the requested month
  predates `effective_start_date` for any meter used.
- **Round once**, at the end, not per row.
- **Report the accuracy caveats** in a footer: streaming estimates counts, broken streams
  may lose them entirely, and sampling affects the metrics path. See
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Reconcile** the total against Azure Cost Management for the same period as a sanity
  check. Cost Management cannot split by team, but it validates the magnitude.

`token-ledger prices refresh` also landed here. It updates the meters already in the table,
matched by their reviewed meter IDs. Adding a model still goes through `prices fetch` by hand.

---

## M4 — Break-even calculator

- [x] Microsoft's worked examples reproduce exactly
- [x] GPT-6 and unknown models are refused
- [x] The minimum deployment is shown apart from the calculation
- [x] Sizing constants checked against Microsoft Learn on 2027-01-01
- [x] Web page in `web/`, tested against the command line (ADR-0016)
- [ ] Web page published with GitHub Pages (ADR-0017)

```
token-ledger breakeven --model gpt-4.1 --rpm 1000 \
    --prompt-tokens 200 --response-tokens 20 \
    --cache-rate 0.5 --ptu-hourly-rate 1.00
```

Implements Microsoft's published sizing method against the constants in
`prices/ptu-models.yaml` (ADR-0006):

```
Input TPM      = peak RPM x average prompt size
Output TPM     = peak RPM x average response size
Normalized TPM = (input TPM x (1 - cache rate)) + (output-to-input ratio x output TPM)
PTUs required  = normalized TPM / Input TPM per PTU
```

rounded **up** to the scale increment or the minimum deployment, whichever is larger.

Output: raw PTU count, deployable PTU count, monthly PTU cost at the supplied rate, monthly
pay-as-you-go cost for the same volume from the committed price table, and the crossover
volume where they meet.

### Rules

- **Refuse unknown models.** GPT-6 and newer use normalized-token accounting with different
  weights; applying the GPT-4.1-era formula to them produces a confidently wrong answer.
- **Report the minimum separately from the calculation.** For small workloads the minimum
  dominates, and that is the single most useful thing the tool can tell a user.
- **Label the PTU rate as the user's hypothesis** in the output. It stays a required input even
  though list rates are published, because hourly and reservation rates differ by almost three
  times (ADR-0012).
- **Size on peak, bill on average.** `--average-rpm` sets the monthly average (ADR-0012).
- Verify against the worked example in Microsoft's sizing doc as a test case: 1,000 RPM,
  200 prompt tokens, 20 response tokens, `gpt-5.2` → 105.88 raw → 110 PTU.

---

## Possible M5 — Azure AI Gateway comparison

Deploy the same scenario on `Microsoft.ApiManagement/aigateways` and compare setup effort,
feature coverage, and cost against the API Management build. Microsoft calls AI Gateway the
primary path for its newest AI gateway capabilities (ADR-0001), so this keeps the repo
honest about alternatives. Blocked on `azurerm` provider support, or accepted as an `azapi`
or CLI-driven exception.

---

## Before making the repo public

Publish a **fresh copy with one commit**, never this repository's history: old commits carry author
addresses that should stay private. The commands are in [NEXT.md](NEXT.md).

- [x] `gitleaks detect --source . --config .gitleaks.toml` over **full history**: no leaks
      (2027-01-01). Run it again on the fresh copy.
- [x] Re-read every file for employer, client, internal hostname, tenant or subscription
      identifiers: none found (2027-01-01). The only GUIDs are placeholders and public Azure meter
      IDs.
- [x] Confirm no workflow deploys, deletes or changes a cloud resource on `push` or
      `pull_request` (see `CLAUDE.md`), and that CI still needs no Azure credentials.
      `tests/test_workflows.py` checks it on every run.
- [ ] On launch day, before making the copy, refresh the prices so `fetched_at` is not stale:
      `uv run token-ledger prices refresh`, then `uv run python scripts/build_web_data.py`. Update
      the dates and figures in `README.md` and `docs/COSTS.md` until `uv run pytest` passes, and
      merge that. The last refresh, on 2027-01-01, changed no price.
- [ ] Turn on branch protection for `main` immediately after going public. GitHub offers it only
      for public repositories or on a paid plan.
