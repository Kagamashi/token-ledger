<img src=".github/assets/icon.svg" alt="" width="80" height="80">

# token-ledger

**Should you buy provisioned throughput for your Azure AI model, or pay per token?**

`token-ledger breakeven` answers that for your workload: which option is cheaper, by how much a
month, and at what load the answer changes. It runs offline, needs no Azure account and spends
nothing.

| Part | Status |
| --- | --- |
| Break-even calculator, on the command line and as a web page | **Works.** Tested against Microsoft's published example |
| [Azure gateway lab](#the-azure-gateway-lab-written-never-run): Terraform, queries, chargeback report | **Written, never run in Azure.** Offline tests only |

## Is provisioned throughput worth it?

Azure sells model capacity in two ways. Pay-as-you-go bills each token. Provisioned throughput
bills a fixed number of units (PTUs) every hour, whether you use them or not. PTUs are sized for
your peak, so they only pay off if you keep them busy.

Here is a workload that peaks at 1,000 requests a minute and averages 700, with half of each
prompt served from the cache:

```bash
uv sync
uv run token-ledger breakeven --model gpt-5.4-mini --rpm 1000 --average-rpm 700 \
    --prompt-tokens 2000 --response-tokens 200 --cache-rate 0.5 --ptu-hourly-rate 0.3562
```

```text
gpt-5.4-mini (2026-03-17), global deployment

Workload
  peak load            1,000 RPM
  average load         700 RPM (70% of peak)
  prompt tokens        2,000 per request
  response tokens      200 per request
  cache rate           50%

PTU sizing
  normalized TPM       2,200,000
  calculated           278.48 PTU
  minimum deployment   15 PTU
  scale increment      5 PTU
  deployable           280 PTU (set by the workload)
  minimum by type      global 15, data-zone 15, regional 25

Monthly cost (730 hours, USD)
  PTU                  72,807.28
  pay-as-you-go        52,888.50 (GlobalStandard)

Crossover
  volume               42,207,119 requests a month
  as average load      963.6 RPM
  break-even PTU rate  0.2588 USD/PTU/hour, your volume
  PTU pays off once average load passes 96% of your peak.

Pay-as-you-go is cheaper by 19,918.78 USD a month at this volume.

Hypotheses, not quotes
  PTU rate             0.3562 USD/PTU/hour, supplied by you
  token prices         public list prices fetched 2027-01-01
  sizing constants     Microsoft Learn, accessed 2027-01-01

A provisioned deployment cannot be paused: it bills from creation to deletion.
A reservation lowers the rate but does not reserve capacity. Deploy first, then buy.
```

### Where 0.3562 comes from

`--ptu-hourly-rate` is the price of one PTU for one hour. **0.3562 is the one-month reservation
rate:** 260 USD per PTU for the month, divided by 730 hours. Without a reservation the hourly list
price is 1.00, almost three times as much. Because of that gap the rate has no default: you state
which one you mean.

The same workload at each Global list rate:

| How you buy the PTUs | USD per PTU per hour | PTU, per month | Pay-as-you-go, per month | PTU pays off above |
| --- | --- | --- | --- | --- |
| One-year reservation | 0.3027 | 61,871.88 | 52,888.50 | 82% of peak |
| One-month reservation | 0.3562 | 72,807.28 | 52,888.50 | 96% of peak |
| Hourly, no commitment | 1.00 | 204,400.00 | 52,888.50 | never |

Pay-as-you-go wins in all three rows, because this workload averages 70% of its peak. At the
hourly price it would win even at full load: the 280 PTUs are full before they become the cheaper
option.

These are public list prices for Sweden Central, read from the
[Azure Retail Prices API](https://prices.azure.com/api/retail/prices) on 2027-01-01. They are
**hypotheses, not quotes**. `token-ledger prices show` prints them all.

### As a web page

**Try it: <https://kagamashi.github.io/token-ledger/>**

`web/` holds the same calculator as one static page. To run it yourself, any file server will do:

```bash
python3 -m http.server 8000 --directory web
```

Then open <http://localhost:8000>. There is no build step and no tracking, and the page loads
nothing from other hosts. Your numbers stay in the browser: they go into the part of the address
after `#`, so you can share a result without sending it to a server.

The page has its own JavaScript version of the formula. The tests run about 3,000 workloads,
including Microsoft's worked example, through both versions and compare the full reports and
refusals.

### What it refuses to do

The calculator stops with an error rather than guess:

- **GPT-6 and newer models.** Microsoft counts their tokens with a different method, and the
  formula used here gives a wrong answer for them.
- **Models without published sizing constants, or without a pay-as-you-go price** for the same
  data residency in the price table.
- **Prompts over the published limit** of a provisioned deployment. Only the gpt-4.1 family has one
  in the table (128,000 tokens); for other models, check that your prompts fit.

The method is Microsoft's published one. Its worked example reproduces exactly: 105.88 PTU,
rounded up to 110. See ADR-0006 and ADR-0012 in [docs/DECISIONS.md](docs/DECISIONS.md).

### Update the prices

```bash
uv run token-ledger prices show       # the committed prices, with source and date
uv run token-ledger prices refresh    # update them from the public API, no sign-in
uv run python scripts/build_web_data.py   # then rebuild the web page's copy
uv run token-ledger prices fetch --region swedencentral --contains "5.4 mini"   # find a new meter
```

## On prices

**Every price in this repository is a hypothesis, not a quote.** Each carries its source and
the date it was read. List prices vary by region, currency and agreement, and they change.

Azure's pricing web pages render prices client-side — an automated client sees `$-` — so the
machine-readable source is the [Azure Retail Prices API](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices).
Token prices live in [`prices/foundry-models.yaml`](prices/foundry-models.yaml) and PTU rates in
[`prices/ptu-rates.yaml`](prices/ptu-rates.yaml), committed to git so that re-running last month's
report reproduces last month's numbers.

Meter names are mapped to models by hand on purpose. The same model appears as
`gpt 4.1 mini Inp glbl Tokens`, `gpt-4.1-mini-ft input global Tokens` and
`4.1 mini pp Inp Gl Tokens`: base, fine-tuned and a separate offer. Automatic classification
would risk pricing a fine-tuned meter as a base one without anyone noticing. — ADR-0005

## The Azure gateway lab (written, never run)

The second half of this repository answers another question: **who spends how much on AI?** It puts
Azure API Management in front of a Microsoft Foundry model deployment, with token limits per team
and a monthly cost report.

> **None of this has run in Azure.** The Terraform passes `validate` and `tflint` but has never
> been planned or applied. The queries have never run against a workspace, and the report has only
> been tested with made-up usage. Treat it as a design with code, not a tested product.

| | Deliverable | Status |
| --- | --- | --- |
| **M1** | Terraform: gateway, model deployment, telemetry, per-team limits | Written, never planned or applied |
| **M2** | KQL queries and an Azure Workbook: tokens by team, app and model | Written, never run |
| **M3** | Chargeback report: one CSV per team per month, tokens × price | Written, never run on real data |
| **M4** | Break-even calculator | Works |

To pick it up, start with [NEXT.md](NEXT.md). Milestone specs are in [PLAN.md](PLAN.md).

### The problem

A shared model deployment gives you one bill and no idea who caused it.

Azure Cost Management reports spend per *resource*. If five teams call one Foundry
deployment, that is one undifferentiated line item. You cannot tell which team to talk to,
which app regressed, or whether a budget was nearly breached — and a per-deployment
tokens-per-minute limit is a single shared bucket, so one team can starve everyone else.

A gateway between callers and the model fixes all three: it knows who is calling, it can
enforce a budget per caller, and it can record tokens against that caller for every request.

### The shape of it

```
                 subscription key = TEAM
                 header x-app-id  = APP
  caller ─────────────────────────────────► Azure API Management
                                            llm-token-limit  (429 / 403 when over)
                                            llm-emit-token-metric
                                                     │
                                      managed identity, no keys
                                                     ▼
                                     Microsoft Foundry · gpt-5.4-mini
                                                     │
                            ┌────────────────────────┴───────────────────┐
                            ▼                                            ▼
                  Application Insights                          Log Analytics
                  dashboards, alerting                   ApiManagementGatewayLlmLog
                  (capped, lossy — not billing)          ⋈ ApiManagementGatewayLogs
                                                          chargeback source of truth
```

Full reasoning in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); every decision with its
sources and access dates in [docs/DECISIONS.md](docs/DECISIONS.md).

### Three findings that shaped the design

**Token limits do not work on the cheapest tier.** The `llm-token-limit` policy is not
supported on API Management's Consumption tier. Per-team limits are the point of this
project, so Developer (classic) is the cheapest viable floor. — ADR-0002

**Custom metrics silently lose data.** `llm-emit-token-metric` is capped at 5 custom
dimensions, 100 unique values per dimension, and 1,000 active time series per namespace.
Past a cap, API Management does not error — it discards the data. So metrics drive the
dashboard, and the `ApiManagementGatewayLlmLog` table is the source of truth for anything
anyone gets billed for. — ADR-0003

**The gateway costs more than the tokens.** At list price, a lab would need roughly
64 million `gpt-5.4-mini` input tokens a month before model spend matched a Developer-tier
gateway running 24/7. Destroy the lab when you are done. — [docs/COSTS.md](docs/COSTS.md)

### Cost warning

Nothing here deploys automatically, and nothing should be applied without reading
[docs/COSTS.md](docs/COSTS.md) first.

API Management bills per unit-hour from creation to deletion — there is no pause, and the
classic tier takes 30–45 minutes to create and a similar time to destroy. Log Analytics
bills on ingestion and retention. This project never deploys provisioned (PTU) capacity;
M4 only models what one would cost.

## Layout

| Path | Contents |
| --- | --- |
| `infra/terraform/` | M1 — API Management, Foundry deployment, Application Insights, Log Analytics |
| `queries/` | M2 — KQL queries and the Workbook definition |
| `src/token_ledger/` | The CLI: break-even calculator, price tables, chargeback report |
| `prices/` | Token prices, PTU rates and PTU sizing constants |
| `web/` | The calculator as a static page; `data.js` is generated from `prices/` |
| `docs/` | Architecture, decision log, cost notes |

## Contributing

Secrets are blocked by a `gitleaks` pre-commit hook. Install the hooks before your first
commit:

```bash
pre-commit install
pre-commit run --all-files
```

Working conventions, including the documentation and citation rules, are in
[CLAUDE.md](CLAUDE.md).

## License

[MIT](LICENSE)
