# Architecture

The question: **who spends how much on AI?**

Answering it needs three things that a raw model endpoint cannot provide — a per-consumer
identity, an enforced budget, and a per-request record of tokens attributable to that
identity. A gateway in front of the model supplies all three.

## Request path

```
                 subscription key = TEAM
                 header x-app-id  = APP
  caller ─────────────────────────────────► Azure API Management
                                            (Developer tier, classic)
                                                     │
                      inbound policy, product scope: │
                        llm-token-limit              │  counter-key = context.Subscription.Id
                        llm-emit-token-metric        │  dimensions: Team, App, Model, Subscription ID
                                                     │
                                      managed identity, no keys
                                                     │
                                                     ▼
                                     Microsoft Foundry (AIServices)
                                       gpt-5.4-mini, GlobalStandard
```

A request that exceeds the per-minute token rate gets `429`; one that exhausts the monthly
quota gets `403`. The gateway authenticates to Foundry with its own system-assigned managed
identity holding **Cognitive Services OpenAI User**, so no model API key exists to leak.

## Telemetry paths

Two paths, deliberately. They are not redundant — they have different jobs and different
trustworthiness.

```
                            API Management
                                  │
            ┌─────────────────────┴──────────────────────┐
            ▼                                            ▼
  Application Insights                          Log Analytics
  customMetrics                                 ApiManagementGatewayLlmLog
                                                  ⋈ on CorrelationId
                                                ApiManagementGatewayLogs

  near-real-time dashboards                     chargeback reporting
  and alerting                                  THE SOURCE OF TRUTH

  capped: 5 dimensions, 100 values              one row per request,
  each, 1000 series per namespace;              no cardinality cap
  excess is SILENTLY DISCARDED.
  Preview feature.
```

**Why metrics cannot be the billing source.** When a dimension exceeds 100 unique values or
a namespace exceeds 1,000 active time series, API Management does not error — it discards
the data. A bill built on a number that can silently go missing is not a bill. Metrics are
for the dashboard; logs are for the invoice. See ADR-0003.

**The join.** `ApiManagementGatewayLlmLog` knows the tokens but not the caller.
`ApiManagementGatewayLogs` knows the caller but not the tokens. `CorrelationId` connects
them, and that join underpins every M2 query and the M3 report:

| From `ApiManagementGatewayLlmLog` | From `ApiManagementGatewayLogs` |
| --- | --- |
| `PromptTokens`, `CompletionTokens`, `TotalTokens` | `ApimSubscriptionId` → team |
| `ModelName`, `DeploymentName` | `ProductId`, `ApiId` |
| `CorrelationId` | `RequestHeaders` → `x-app-id` → app |

## Identity model

| Concept | Carried by | Why |
| --- | --- | --- |
| Team | API Management product + subscription | The subscription id is both the rate-limit `counter-key` and the attribution key, so a team's quota and a team's bill cannot disagree |
| App | `x-app-id` request header | Finer than a subscription, and does not require minting a subscription per app |
| Model | `ModelName` in the log | Different models have different prices; cost is meaningless without it |

A request missing `x-app-id` is attributed to an explicit `unknown` bucket rather than
dropped, so a team's apps always sum to the team's total. Tokens whose caller row is missing
are kept the same way, under the team `unattributed` (ADR-0013).

## From tokens to money

Tokens are not cost. Converting them requires a price per token type per model per
deployment type, and those prices are public list prices that change.

```
  ApiManagementGatewayLlmLog         prices/foundry-models.yaml
  tokens by team/app/model     ×     unit_price per token type        =  chargeback CSV
                                     (+ meter_id, fetched_at)
```

Every report carries the `fetched_at` of the prices it used. The price table is committed
and refreshed deliberately rather than fetched at run time, so re-running last month's
report reproduces last month's numbers. See ADR-0005.

## Why not the other options

**Why not Azure AI Gateway?** Microsoft now ships a dedicated product
(`Microsoft.ApiManagement/aigateways`) and calls it the primary path for its newest AI
gateway features. It has no `azurerm` Terraform resource, which conflicts with a
Terraform-first repo, and API Management remains explicitly supported for this use case.
The two are complementary and the decision is reversible. See ADR-0001.

**Why not the Consumption tier?** `llm-token-limit` does not run on it. Per-team limits are
the point of the project, so the cheapest tier is unavailable. See ADR-0002.

**Why not rate-limit at the model deployment?** A deployment-level TPM limit is a single
bucket shared by every caller. One team can starve the rest, and nothing attributes usage.
That is the problem this project exists to solve.

**Why not read cost from Azure Cost Management?** It reports spend per resource, not per
team or app. All teams share one Foundry deployment, so Cost Management sees a single
undifferentiated line. It is the right tool to reconcile the total against, and the wrong
tool to split it.

## Known accuracy limits

Recorded here so they can be surfaced in report output rather than discovered later.

- **Streaming.** When responses stream, token counts are estimated rather than measured,
  and a broken or terminated stream may log inaccurate counts or none at all. Some models
  omit usage entirely while streaming unless the request sets `include_usage: true`.
- **Concurrency.** Token consumption is not known until the backend responds, so
  concurrent requests can briefly exceed a configured limit before throttling applies.
- **Image input.** With estimation or streaming enabled, each image is overcounted as up to
  1,200 tokens.
- **Per-gateway counters.** The token limit policy tracks usage independently at each
  gateway it runs on and does not aggregate across an instance.
- **Sampling.** Application Insights sampling below 100% drops requests from the metrics
  path. The diagnostic-settings log path is unaffected.

Sources and dates for all of the above are in [DECISIONS.md](DECISIONS.md).
