# Decision log

Architecture decisions for token-ledger, newest last. Every entry records what was
decided, why, and the documentation it rests on, with the date that documentation
was read. Vendor behaviour changes; a citation without a date is worthless.

**All prices in this repository are hypotheses, not quotes.**

---

## ADR-0001 — Azure API Management as the AI gateway, not the new Azure AI Gateway

**Status:** Accepted · 2026-12-31

**Context.** Microsoft now ships two products that can govern LLM traffic. The
established one is the set of *AI gateway capabilities* in Azure API Management
(`Microsoft.ApiManagement/service`). The newer one is **Azure AI Gateway**, a distinct
resource type (`Microsoft.ApiManagement/aigateways`) with its own portal
(`ai.gateway.azure.com`) and CLI (`az aigateway`). Microsoft's own comparison states that
"AI Gateway is the primary path for Microsoft's latest AI gateway capabilities", while
also confirming that "API Management service continues to support comprehensive API
management and foundational AI capabilities" and that "existing AI workloads in API
Management service can remain in place and continue to be supported".

**Decision.** Build on API Management.

**Why.**

- The `azurerm` Terraform provider has mature, GA coverage of API Management. There is
  no `azurerm` resource for `aigateways`, so that path would mean `azapi` or imperative
  CLI calls, which conflicts with a Terraform-first repository.
- The three capabilities this project depends on — `llm-token-limit`,
  `llm-emit-token-metric`, and the `ApiManagementGatewayLlmLog` diagnostic log — are all
  documented and generally available on API Management today.
- The two products are explicitly described as complementary, and adopting AI Gateway
  later "doesn't require migrating your API program or replacing existing AI gateway
  configurations", so this is a reversible decision.

**Consequence.** A reader arriving from Microsoft's current documentation may ask why
this repo does not use AI Gateway. `docs/ARCHITECTURE.md` answers that question
directly, and `PLAN.md` holds the option open as a possible M5.

**Sources** (accessed 2026-12-31):

- <https://learn.microsoft.com/en-us/azure/ai-gateway/compare-api-management-service>
- <https://learn.microsoft.com/en-us/azure/api-management/genai-gateway-capabilities>
- <https://learn.microsoft.com/en-us/azure/foundry/configuration/enable-ai-api-management-gateway-portal>

---

## ADR-0002 — API Management Developer (classic) tier for the lab

**Status:** Accepted · 2026-12-31

**Context.** The cheapest API Management tier is Consumption, but the `llm-token-limit`
policy reference states it applies to
`Developer | Basic | Basic v2 | Standard | Standard v2 | Premium | Premium v2`, and lists
supported gateways as `classic, v2, self-hosted, workspace`. **Consumption is absent from
both lists.** Per-team token limits are a core feature of this project, so Consumption is
not viable.

By contrast `llm-emit-token-metric` applies to "All API Management tiers" and does list
the `consumption` gateway, so the metrics half of the project would have worked there.

**Decision.** Use the **Developer (classic)** tier for the lab environment, exposed as
the Terraform variable `apim_sku_name` so it can be changed without editing resources.

**Why.** Developer is the cheapest tier that supports `llm-token-limit`. Microsoft
describes it as intended for "non-production use cases and evaluations" with no SLA,
which is exactly what a personal lab is.

**Consequence.** Classic-tier provisioning is slow — expect roughly 30–45 minutes per
create and a comparable wait to delete. Plan lab sessions around that, or switch
`apim_sku_name` to `BasicV2`, which provisions in minutes at a higher hourly rate.

**Cost hypothesis.** Azure's API Management pricing page renders prices client-side and
returns `$-` placeholders to automated clients, so no figure here was read from
Microsoft directly. Third-party trackers citing the Azure Retail Prices API put
Developer at roughly **$0.07/hour (~$48/month)** and Basic v2 at roughly
**$0.21/hour (~$150/month)** in US regions. **Treat both as unverified hypotheses** and
confirm against the Azure pricing calculator or an actual invoice before relying on them.

**Sources** (accessed 2026-12-31):

- <https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy>
- <https://learn.microsoft.com/en-us/azure/api-management/llm-emit-token-metric-policy>
- <https://azure.microsoft.com/en-us/pricing/details/api-management/>

---

## ADR-0003 — Log Analytics is the billing source of truth, not custom metrics

**Status:** Accepted · 2026-12-31

**Context.** The obvious way to attribute tokens is `llm-emit-token-metric`, which emits
custom metrics with custom dimensions to Application Insights. Reading the reference
closely, that mechanism is capped in ways that make it unsuitable for billing:

- Azure Monitor allows 10 dimension keys per metric; API Management consumes some for
  default dimensions, leaving **a maximum of 5 custom dimensions per policy**.
- API Management "limits each dimension to 100 unique values and each metric namespace
  to 1,000 active time series. When either limit is reached, any new dimension values or
  time series are not tracked, and **the corresponding metric data is silently
  discarded**."
- Active time series grow as the *product* of dimension cardinalities, so adding a team
  or an app multiplies the series count.
- Custom metrics with dimensions remain an Azure Monitor **preview** feature.

Silent data loss is disqualifying for a number someone is billed against.

**Decision.** Two telemetry paths with distinct jobs.

| Path | Mechanism | Used for |
| --- | --- | --- |
| Metrics | `llm-emit-token-metric` → Application Insights `customMetrics` | Near-real-time dashboard and alerting |
| Logs | Diagnostic setting → Log Analytics `ApiManagementGatewayLlmLog` | **Chargeback, the source of truth** |

`ApiManagementGatewayLlmLog` carries one row per request with `PromptTokens`,
`CompletionTokens`, `TotalTokens`, `ModelName`, `DeploymentName` and `CorrelationId`. It
does **not** carry the caller's identity, so it is joined on `CorrelationId` to
`ApiManagementGatewayLogs`, which supplies `ApimSubscriptionId`, `ProductId` and `ApiId`.
That join is the backbone of every M2 query and of the M3 report.

**Consequence.** The lab needs a Log Analytics workspace and pays Log Analytics ingestion
and retention. Both tables support the Basic and Auxiliary table plans, which is the lever
to pull if ingestion cost becomes a problem. API Management also notes that token usage
"might not be logged or is inaccurate" when a stream breaks or a connection terminates —
a real accuracy caveat that belongs in the report output, not just in a doc.

**Sources** (accessed 2026-12-31):

- <https://learn.microsoft.com/en-us/azure/api-management/llm-emit-token-metric-policy>
- <https://learn.microsoft.com/en-us/azure/api-management/api-management-howto-llm-logs>
- <https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewayllmlog>
- <https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewaylogs>

---

## ADR-0004 — Team is an API Management subscription; app is a request header

**Status:** Accepted · 2026-12-31

**Context.** The reporting dimensions are team and app. They need to work for both
enforcement (limits) and attribution (reporting), and the metric dimension budget is 5.

**Decision.**

- **Team = one API Management product plus one subscription.** The policy sets
  `counter-key="@(context.Subscription.Id)"`, and the same subscription id appears in
  `ApiManagementGatewayLogs.ApimSubscriptionId`.
- **App = the `x-app-id` request header**, captured as a logged frontend request header. It was
  also a metric dimension until ADR-0019.

**Why.** Keying the limit on the same identifier used for attribution means a team's quota
and a team's bill can never disagree. The policy reference confirms a single counter is
used per `counter-key` value across all scopes it is configured at.

Metric dimensions used: `Team`, `Model` and `Subscription ID`.

**Consequence.** A caller that omits `x-app-id` is attributed to an explicit `unknown`
bucket rather than being dropped, so the roll-up always reconciles to the total. Teams are
capped at 100 distinct values by the metric dimension limit; the Log Analytics path has no
such cap, which is another reason it is the source of truth.

Known caveat recorded for M1: v2 tiers use a token bucket algorithm while classic tiers
use a sliding window, and the policy "tracks token usage independently at each gateway
where it is applied" rather than aggregating across an instance.

**Source** (accessed 2026-12-31):
<https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy>

---

## ADR-0005 — Prices are committed YAML refreshed from the Retail Prices API

**Status:** Accepted · 2026-12-31

**Context.** The ground rule is that every price is a hypothesis carrying a link and an
access date. Two facts shape the implementation:

1. Azure's public pricing pages render prices client-side. An automated client fetching
   `azure.microsoft.com/pricing/details/api-management/` sees `$-` placeholders. These
   pages cannot be used as a machine-readable source.
2. The **Azure Retail Prices API** (`https://prices.azure.com/api/retail/prices`) is
   public, unauthenticated, OData-filterable and returns `meterId`, `unitOfMeasure`,
   `retailPrice` and `effectiveStartDate`. Azure OpenAI meters now sit under
   `serviceName eq 'Foundry Models'`.

**Decision.** Keep the price table committed in `prices/foundry-models.yaml`, with
per-table provenance (`api`, `docs`, `filter`, `fetched_at`, `currency`). Refresh it with
an explicit command, never at report time.

**Why.** A chargeback report must be reproducible: re-running last month's report must
produce last month's numbers. Fetching live prices at report time would make output depend
on the day it ran and would break without network access. Committing the table also makes
a price change a reviewable diff.

**Consequence — meter name mapping is a human decision.** Azure's meter naming is
irregular enough that automatic classification would be a silent correctness risk. Observed
on 2026-12-31 in Sweden Central, the same model appears as:

- `gpt 4.1 mini Inp glbl Tokens` — base Global Standard input (spaces)
- `gpt-4.1-mini-ft input global Tokens` — fine-tuned input (hyphens)
- `4.1 mini pp Inp Gl Tokens` — provisioned/other naming again

Abbreviations are inconsistent across families (`Gl`/`glbl`/`Glbl`, `Dz`/`DZone`/`Data Zone`,
`Opt`/`Outp`/`output`). So `token-ledger prices fetch` prints the matching meters for
review and the YAML mapping is maintained by hand. Automating it would risk pricing a
fine-tuned meter as a base meter without anyone noticing.

**Consequence — unit of measure.** Azure OpenAI token meters report `unitOfMeasure` as
`"1K"`, not `"1M Tokens"`; the word "Tokens" lives in the meter name. The parser accepts
both and **raises on anything else** rather than assuming a multiplier, because guessing
wrong misprices a report by a factor of 1000.

**Sources** (accessed 2026-12-31):

- <https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices>
- <https://azure.microsoft.com/en-us/pricing/details/api-management/>

---

## ADR-0006 — PTU sizing uses Microsoft's published formulas and constants

**Status:** Accepted · 2026-12-31

**Context.** The M4 break-even calculator must compare a provisioned deployment against
pay-as-you-go. The temptation is to invent a tokens-per-PTU heuristic. Microsoft publishes
the real method, so there is no reason to.

**Decision.** Implement the published sizing method exactly, and store the per-model
constants in `prices/ptu-models.yaml` with their source URL and access date:

```
Input TPM      = peak RPM x average prompt size
Output TPM     = peak RPM x average response size
Normalized TPM = (input TPM x (1 - cache rate)) + (output-to-input ratio x output TPM)
PTUs required  = normalized TPM / Input TPM per PTU
```

rounded **up** to the deployment type's scale increment or its minimum deployment size,
whichever is larger.

**Why the rounding matters.** Minimums dominate small workloads. `gpt-4.1` needs a minimum
of 15 PTU on Global/Data Zone but **50 PTU** on Regional, in increments of 50. A calculator
that reports a raw fractional PTU count would understate the real cost of the smallest
deployable configuration by a wide margin, which is precisely the mistake the tool exists
to prevent.

**Validation.** The published output-to-input ratio for `gpt-4.1` is 4, and the Retail
Prices API returns $0.002/1K input and $0.008/1K output for that model — a ratio of exactly
4. The sizing constants and the price data agree, which is a useful cross-check to repeat
on every refresh.

**Scope limit.** GPT-6 and newer models use a different *normalized token* accounting
method with per-category weights for cached input, cache writes, and long versus short
context. They are deliberately excluded from `ptu-models.yaml`; the calculator must refuse
a model it has no constants for rather than silently applying the wrong formula.

**Price hypothesis.** The calculator takes `--ptu-hourly-rate` as an explicit input so the
user owns that hypothesis. This ADR first said that Azure publishes no machine-readable PTU
rate. That was wrong: the Retail Prices API lists them (ADR-0012). Microsoft notes that a deployment is
billed from creation to deletion regardless of utilisation and **cannot be paused**.

**Sources** (accessed 2026-12-31):

- <https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-throughput-sizing>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/provisioned-throughput>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/provisioned-throughput-billing>

---

## ADR-0007 — Enabling custom metrics needs an out-of-band API call

**Status:** Superseded by ADR-0008 · 2027-01-01 (accepted 2026-12-31). The Application
Insights portal toggle described below is still required; the `azapi` call is not.

**Context.** Emitting custom metrics requires `"metrics": true` on the API Management
`applicationinsights` diagnostic entity. Microsoft's guidance states: "Currently, you must
add this property by using the API Management Diagnostic - Create or Update REST API." The
`azurerm_api_management_diagnostic` resource does not expose it. Custom metrics must also
be switched on in the Application Insights resource itself, under
**Usage and estimated costs → Custom metrics (Preview) → With dimensions**.

**Decision.** Set the single property with `azapi_update_resource` in M1, alongside the
`azurerm` resources, and document the Application Insights portal toggle as a manual
prerequisite in the M1 runbook.

**Why not pure `azapi`.** One property does not justify giving up `azurerm`'s coverage of
the rest of the estate. Mixing providers for a documented provider gap is the narrower
change.

**Consequence.** M1 carries a provider dependency on `azapi` for exactly one resource, and
this ADR is the reason. Revisit when `azurerm` exposes the field.

**Source** (accessed 2026-12-31):
<https://learn.microsoft.com/en-us/azure/api-management/api-management-howto-app-insights>

---

## ADR-0008 — `azurerm` alone covers M1 telemetry; prompts are not logged

**Status:** Accepted · 2027-01-01 · supersedes ADR-0007

**Context.** ADR-0007 added `azapi` because `azurerm` could not set `"metrics": true` on
the API Management diagnostic entity. That gap is closed: `azurerm` **5.11.0** (October 23,
2026) added `metrics_enabled` to both `azurerm_api_management_diagnostic` and
`azurerm_api_management_api_diagnostic`. Microsoft's how-to still says the property must be
added through the REST API; it has not caught up with the provider.

Two open items from M0 were also answerable from documentation:

- **Log category.** The category behind "Logs related to generative AI gateway" is
  `GatewayLlmLogs`, which writes to `ApiManagementGatewayLlmLog`.
- **LLM message logging.** The ARM schema exposes it as `largeLanguageModel` on the
  diagnostic entity, and the `azurerm` documentation lists no equivalent argument. But it
  controls whether prompt and completion *text* is logged. Microsoft describes token counts
  and model name as arriving with the diagnostic setting, and messages as optional.

**Decision.**

- Use `azurerm` only, pinned to `>= 5.11`. Set `metrics_enabled = true` on the
  `applicationinsights` diagnostic.
- Leave LLM message logging **off**.
- Add a second `azurerm_api_management_diagnostic` with identifier `azuremonitor` that logs
  the `x-app-id` request header. Without it, `RequestHeaders` cannot carry the app.

**Why not log messages.** Chargeback needs counts, not content. Prompts are the most
sensitive data crossing the gateway, and Log Analytics bills on ingestion, so logging them
would add both risk and cost for nothing this project reports.

**Consequence.** No `azapi` dependency. The reading that token counts arrive without message
logging comes from documentation and has **not** been confirmed on a live gateway. If
`ApiManagementGatewayLlmLog` stays empty after the first approved apply, check
`largeLanguageModel.logs` first; setting it would bring `azapi` back.

**Sources** (accessed 2027-01-01):

- <https://github.com/hashicorp/terraform-provider-azurerm/blob/main/CHANGELOG.md>
- <https://github.com/hashicorp/terraform-provider-azurerm/blob/main/website/docs/r/api_management_diagnostic.html.markdown>
- <https://learn.microsoft.com/en-us/azure/azure-monitor/reference/supported-logs/microsoft-apimanagement-service-logs>
- <https://learn.microsoft.com/en-us/azure/api-management/api-management-howto-llm-logs>
- <https://learn.microsoft.com/en-us/azure/api-management/api-management-howto-app-insights>
- <https://learn.microsoft.com/en-us/azure/templates/microsoft.apimanagement/service/apis/diagnostics>

---

## ADR-0009 — Lab gateway: how the M1 Terraform is put together

**Status:** Accepted · 2027-01-01

**Context.** Writing M1 raised questions that `PLAN.md` left open or answered differently.

**Decision.**

- **The `azuremonitor` diagnostic is service-level and uses the built-in logger.** In
  `azurerm` 5.16.0 the API-level resource rejects that identifier (a fix is in open pull
  request 29713), and `azurerm_api_management_logger` cannot create an Azure Monitor logger
  (open issue 20358). The gateway's own `<service id>/loggers/azuremonitor` is referenced
  instead, as reported working in issue 29050.
- **Authentication and routing sit at API scope, limits and metrics at product scope.** The
  managed identity token is then attached in one place, next to the backend it is meant for.
- **Calls without a product get a `403`.** The built-in all-access subscription belongs to no
  product, so it would otherwise reach the model with no limit and no team.
- **Policy values are rendered by Terraform.** `PLAN.md` showed `{{team_tpm}}`, which is API
  Management's named-value syntax. Named values are shared by the whole service, so they
  cannot differ per team.
- **No keys behind the gateway.** Key authentication is off on the Foundry account, and the
  Application Insights logger uses the managed identity.
- **The API definition is a small committed OpenAPI file** with only chat completions. The
  full Azure OpenAI specification would expose operations that the lab does not meter.
- **Model capacity equals the sum of the team limits**, so the shared deployment limit cannot
  trigger before a team's own limit.
- **Log retention is 90 days.** A monthly report runs after the month closes, so 30 days
  would lose the start of the month.
- **Terraform registers no resource providers.** That is the `azurerm` 5.x default, and it
  keeps `terraform plan` free of writes. They are registered once by hand.

**Not verified.** Nothing here has been applied. If the service already has an `azuremonitor`
diagnostic, apply stops with an "already exists" error and the resource has to be imported.

**Sources** (accessed 2027-01-01):

- <https://github.com/hashicorp/terraform-provider-azurerm/pull/29713>
- <https://github.com/hashicorp/terraform-provider-azurerm/issues/20358>
- <https://github.com/hashicorp/terraform-provider-azurerm/issues/29050>
- <https://github.com/hashicorp/terraform-provider-azurerm/blob/v5.16.0/website/docs/guides/5.0-upgrade-guide.html.markdown>
- <https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy>
- <https://learn.microsoft.com/en-us/azure/api-management/llm-emit-token-metric-policy>
- <https://learn.microsoft.com/en-us/azure/api-management/authentication-managed-identity-policy>
- <https://learn.microsoft.com/en-us/azure/api-management/api-management-authenticate-authorize-ai-apis>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/reference>

---

## ADR-0010 — The lab deploys `gpt-5.4-mini`

**Status:** Accepted · 2027-01-01

**Context.** M0 chose `gpt-4.1-mini`. Microsoft now lists version 2025-04-14 as *Deprecated*,
retiring on 2027-04-14. In that stage only a subscription that has already deployed this exact
version can create deployments, so a first apply could be refused, and the lab would stop
working in April either way. `gpt-4.1` has the same status and date.

**Decision.** Deploy `gpt-5.4-mini` version 2026-03-17 as Global Standard.

**Why.**

- It is GA until 2027-09-21, supports Chat Completions, and is listed for Sweden Central.
- It has plain input, cached input and output meters, which the price table can express. The
  cheaper `gpt-5.6-luna` and `gpt-6-luna` price long context and cache writes separately.

**Consequences.**

- List prices are higher: $0.75 input, $0.075 cached input and $4.50 output per 1M tokens,
  against $0.40, $0.10 and $1.60. These are hypotheses, not quotes.
- It is a reasoning model. Reasoning tokens are billed as output, so a short visible answer can
  still cost a lot. Callers must send `max_completion_tokens`; `max_tokens` is not supported.
- Its meters are per 1M tokens, while the `gpt-4.1` meters are per 1K. The table now mixes both
  units, and a test covers it.
- The `gpt-4.1` rows stay in the price table so that older usage can still be priced. They were
  fetched again on 2027-01-01 and had not changed.

**Sources** (accessed 2027-01-01):

- <https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirement-schedule>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirements>
- <https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-sold-directly-by-azure>
- <https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-sold-directly-by-azure-region-availability>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/reasoning>
- <https://prices.azure.com/api/retail/prices>

---

## ADR-0011 — The gateway exposes the Azure OpenAI v1 path

**Status:** Accepted · 2027-01-01

**Context.** The first M1 draft exposed the dated path,
`/openai/deployments/{deployment-id}/chat/completions` with an `api-version`. Microsoft's
examples for reasoning models such as `gpt-5.4-mini` (ADR-0010) all use `/openai/v1`, and
nothing we found documents that model on the dated path.

**Decision.** Expose `/openai/v1/chat/completions` and route it to the same path on the Foundry
account. Callers send the deployment name as `model` in the request body, and no `api-version`.

**Consequences.**

- **The `Model` metric dimension is set by Terraform.** The deployment name is no longer in the
  URL. Reading it from the body would put caller-controlled text into a dimension that silently
  drops data past 100 values (ADR-0003). The lab has one deployment, so its name is exact. A
  second deployment would need this revisited. Chargeback is unaffected: it reads the model from
  the logs.
- **The team key stays in the `api-key` header.** OpenAI SDKs send their own key as a bearer
  token, which the `azurerm` API resource has no setting to accept as a subscription key. SDK
  callers therefore add `api-key` as an extra header. The gateway removes any `Authorization`
  header from the caller before it attaches its own token.
- The managed identity role and token audience do not change. The v1 reference lists the
  `https://cognitiveservices.azure.com/.default` scope, although Microsoft's SDK examples use
  `https://ai.azure.com/.default`.

**Sources** (accessed 2027-01-01):

- <https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/latest>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/reasoning>
- <https://learn.microsoft.com/en-us/azure/api-management/azure-ai-foundry-api>
- <https://github.com/Azure-Samples/AI-Gateway/blob/main/modules/apim/v3/inference-api.bicep>

---

## ADR-0012 — Break-even compares like with like, and separates peak from average

**Status:** Accepted · 2027-01-01

**Context.** ADR-0006 fixed the sizing formula. Building the calculator raised four questions
that the formula does not answer.

**Decision.**

- **Peak sizes the PTUs; average drives the bill.** `--rpm` is the peak and `--average-rpm` the
  monthly average. The average defaults to the peak, and the output says that this assumes the
  peak is sustained 24/7, which favours PTU.
- **Each provisioned type is compared with the pay-as-you-go type that has the same data
  residency:** Global with `GlobalStandard`, Data Zone with `DataZoneStandard`, Regional with
  `Standard`. If that price is not in the table, the calculator refuses. Regional `gpt-5.4-mini`
  and `gpt-5.2` are refused today because the API lists no Regional Standard meters for them in
  Sweden Central.
- **A crossover the deployment cannot carry is reported as "never reached".** Cost and capacity
  both grow with the PTU count, so adding PTUs does not fix it. Only a lower rate does, so the
  output also gives the PTU rate that would break even.
- **The PTU rate stays a required input**, although list rates turned out to be published. Hourly
  and reservation prices differ by almost three times, so a silent default would decide the
  answer. The list rates are in [COSTS.md](COSTS.md).

A month is 730 hours (8,760 / 12).

**Validation.** Microsoft's worked example reproduces exactly: 105.88 → 110 PTU, and
76.47 → 80 PTU with a 50% cache rate. All committed constants were checked again against the
sizing page. A test checks that each model's output-to-input ratio equals its Global Standard
price ratio, as Microsoft describes.

**Not modelled.** Spillover, a mix of reserved and hourly PTUs, and uneven prompt sizes.
Microsoft advises benchmarking real traffic when prompt sizes vary widely.

**Sources** (accessed 2027-01-01):

- <https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-throughput-sizing>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/provisioned-throughput-billing>
- <https://prices.azure.com/api/retail/prices>

---

## ADR-0013 — Usage queries keep every token, and cannot see cached input

**Status:** Accepted · 2027-01-01

**Context.** Writing the M2 queries meant checking both log tables column by column.

**Decision.**

- **Collapse to one row per `CorrelationId` before summing.** API Management splits large
  messages over several log rows. The documentation does not say whether token counts repeat on
  each row, so the queries take the maximum, which is right whether they repeat or appear once.
- **Join with `leftouter`, not `inner`.** An inner join would silently drop tokens whose caller
  row is missing. They are reported under the team `unattributed`, as ADR-0004 does for apps.
- **Count calls without token data.** API Management may log no usage when a stream breaks.
  `CallsWithoutTokens` shows how many calls that affects.
- **Separate refusals by cause.** A 429 can be the team limit or the model's own capacity, and a
  403 can be the monthly quota, a key without a team product, or the model refusing the gateway.
- **The caller sets the period** through `_from` and `_to`, so the workbook and the CLI run
  identical files.

**Limitation: cached input.** `ApiManagementGatewayLlmLog` has no cached-token column.
`gpt-5.4-mini` cached input costs a tenth of normal input, so pricing all prompt tokens at the
full rate overstates the bill of any team whose prompts are cached. Each option has a drawback;
ADR-0014 chooses the first:

| Source of cached counts | Drawback |
| --- | --- |
| None: price all input at the full rate and call it an upper bound | Overstates cached workloads |
| Foundry metric `AzureOpenAIContextTokensCached` | Per deployment, so it cannot be split by team |
| `llm-emit-token-metric` cached counts | Preview, and capped like every custom metric (ADR-0003) |

**Not verified.** No query has run against a real workspace. That needs the lab.

**Sources** (accessed 2027-01-01):

- <https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewayllmlog>
- <https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewaylogs>
- <https://learn.microsoft.com/en-us/azure/api-management/api-management-howto-llm-logs>
- <https://learn.microsoft.com/en-us/azure/api-management/llm-emit-token-metric-policy>
- <https://learn.microsoft.com/en-us/azure/foundry/openai/monitor-openai-reference>
- <https://learn.microsoft.com/en-us/azure/azure-monitor/visualize/workbooks-time>
- <https://github.com/microsoft/Application-Insights-Workbooks/blob/master/schema/workbook.json>

---

## ADR-0014 — The chargeback report refuses to understate a bill

**Status:** Accepted · 2027-01-01

**Decision.**

- **All input is charged at the full rate.** The logs have no cached-token count (ADR-0013), and
  both alternatives are worse: one cannot be split by team, the other is a capped preview. The
  report and every CSV row say that the cost is an upper bound. Teams that rely on prompt
  caching look more expensive than they are. The owner confirmed this choice on 2027-01-01.
- **The run stops rather than bill too little.** An unpriced model, a partial result, a missing
  count or a month without usage is an error, and no file is written. The SDK returns partial
  results without raising, so the code checks for them.
- **Calls without token counts are reported, not priced.** So are costs without a team.
- **The deployment type is an input**, `--deployment-type`, because the logs do not record it. It
  applies to the whole report. A second deployment type would need a mapping by deployment name.
- **Prices are looked up by model name without a version date**, so
  `gpt-5.4-mini-2026-03-17` is priced as `gpt-5.4-mini`. No other name is guessed.
- **Names from the logs are untrusted.** `x-app-id` is free text from the caller, so a value that
  a spreadsheet would run as a formula gets a leading apostrophe. Team names cannot choose a path.
- **`prices refresh` only updates meters already in the table**, matched by meter ID, and stops if
  one is missing or has several prices. Mapping a new meter to a model stays manual (ADR-0005).

**Not verified.** The report has never read a real workspace, so the contents of `ModelName` are
an assumption. If it holds something else, the run stops with the unpriced name.

**Sources** (accessed 2027-01-01):

- <https://learn.microsoft.com/en-us/python/api/overview/azure/monitor-query-readme>
- <https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices>

---

## ADR-0015 — PTU list rates get their own table

**Status:** Accepted · 2027-01-01

**Context.** The PTU list rates were only written out by hand in `docs/COSTS.md`. The web
calculator needs them as data, and a second hand-written copy would drift.

**Decision.**

- The rates live in `prices/ptu-rates.yaml`, one row per deployment type and term, holding the
  price the API returns. The hourly equivalent is derived: divided by 1, 730 or 8,760 hours and
  rounded to four places.
- `prices refresh` updates this table and the token prices together, and writes neither if any
  price is missing, ambiguous or malformed. All terms of one deployment type share a meter ID, so rows are matched by meter ID, price
  type and reservation term.
- `--ptu-hourly-rate` stays a required input (ADR-0012). `prices show` lists the rates to choose
  from.

**Checked.** A refresh on 2027-01-01 found no change in any of the 30 token meters or 9 PTU rates.

**Sources** (accessed 2027-01-01):

- <https://prices.azure.com/api/retail/prices>
- <https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices>

---

## ADR-0016 — The web calculator is a second implementation, held to the first

**Status:** Accepted · 2027-01-01

**Context.** The calculator should also work as a static page: no build step, no tracking, no
requests to other hosts. Running the Python code in the browser would need a large runtime from
another host or in the repository.

**Decision.**

- **The formula is written again in JavaScript** (`web/breakeven.js`) with exact `BigInt`
  fractions, and it produces the same report text as the command line.
- **Tests hold the two together.** pytest exports about 3,000 workloads and Microsoft's worked
  example from Python, runs them through the JavaScript in Node, and compares the exact fractions,
  the full report and the text of every refusal. CI fails if Node is missing.
- **Prices have one source.** `scripts/build_web_data.py` generates `web/data.js` from `prices/`,
  and CI fails when it is out of date.
- **The command line now rounds the exact result once.** It used to convert some figures to floats
  first, which can round an exact half the other way.
- **Inputs go in the URL fragment**, under the command line's option names. A browser does not send
  the fragment to the server. A link with a missing number asks for it instead of filling it in.
- **The page starts with the README's example**, including the one-month reservation rate. That is
  not a silent default (ADR-0012): the chosen rate is labelled, and a table shows all three.
- **A Content-Security-Policy blocks every other host**, so a later edit cannot add one unnoticed.

**Difference from the command line.** The page takes plain numbers of at most 12 digits before and
12 after the point. Python also accepts forms such as `1e3` and `1_000`. The limit keeps a crafted
link from freezing the tab.

**Sources** (accessed 2027-01-01):

- <https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-throughput-sizing>
- <https://github.com/actions/setup-node>

---

## ADR-0017 — GitHub Pages publishes the calculator, started by hand

**Status:** Accepted · 2027-01-01

**Decision.** `.github/workflows/pages.yml` publishes `web/` as it is, with GitHub's own Pages
actions. It has one trigger, `workflow_dispatch`, runs only on `main`, and runs the tests first.
Only the publishing job may write to Pages. A test fails if any workflow with another trigger gets
a secret, write permission, a cloud command, an environment or an action that is not on its list.

**Why a workflow.** Publishing from a branch only offers the repository root or `docs/`, and it
would publish on every push.

**Verified on 2027-01-01.** Pages was switched on with GitHub Actions as its source, and the first run
published the page. The live files were identical to `web/`. A run while Pages is off was not tried;
the `configure-pages` step is expected to stop it.

**Sources** (accessed 2027-01-01):

- <https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages>
- <https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site>
- <https://github.com/actions/configure-pages>, <https://github.com/actions/upload-pages-artifact>
  and <https://github.com/actions/deploy-pages>

---

## ADR-0018 — A read-only preflight check before the first plan

**Status:** Accepted · 2027-01-01

**Decision.** `scripts/lab_preflight.py` checks the signed-in account, the four resource providers,
the quota for `gpt-5.4-mini` and the region's capacity for it.

- **It only reads.** Every call goes through one function with a list of allowed commands, each with
  its exact options: `account show`, `provider show`, `cognitiveservices usage list` and
  `rest --method get` to `management.azure.com`. Tests compare every argument it sends.
- **No answer is not a pass.** An error, a missing entry or an unknown shape is reported as
  `UNKNOWN` and exits with 2.
- **The sign-in and the provider registration stay manual.** Registration is a write.

**What the documentation does not say.** These are assumptions until the script meets a real
subscription:

- The CLI pages show no output for `account show`, `provider show` or `usage list`. The quota shape
  comes from the REST reference.
- The quota entry is expected to be named `OpenAI.GlobalStandard.gpt-5.4-mini`, after the
  documented pattern `{Provider}.{DeploymentType}.{Model}`.
- Quota is read as thousands of tokens per minute, because the documented sample is labelled
  "Tokens Per Minute (thousands)". The unit of the capacity figure is not defined; the script
  treats it as the same unit.

**Sources** (accessed 2027-01-01):

- <https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/quota>
- <https://learn.microsoft.com/en-us/rest/api/aiservices/accountmanagement/usages/list>
- <https://learn.microsoft.com/en-us/rest/api/aiservices/accountmanagement/model-capacities/list>
- <https://learn.microsoft.com/en-us/cli/azure/cognitiveservices/usage>
- <https://learn.microsoft.com/en-us/cli/azure/provider>

---

## ADR-0019 — The gateway refuses what the report cannot price

**Status:** Accepted · 2027-01-02 · The policy has never run in Azure

**Context.** A review of the lab looked for usage that would be charged too low, and for callers who
could disturb other teams.

**Decision.**

- **Refuse `service_tier` (except `auto` and `default`) and `web_search_options` with `400`.** Both
  cost more than the price table says, and the token log does not show them. The report calls itself
  an upper bound, and these would break that. The `OpenAI-Service-Tier` header is removed for the
  same reason.
- **`App` is no longer a metric dimension.** `x-app-id` is free text. One caller who sends a new
  value with each request would fill the 100 values of the dimension, and API Management would then
  drop metrics of every team without an error. The workbook already reads apps from the logs.

**Consequence.** A new option with its own price would open the gap again, so this list needs a look
whenever the API changes. A body that is not a JSON object fails in the policy and is not forwarded.

**Sources** (accessed 2027-01-02):

- <https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/priority-processing>
- <https://learn.microsoft.com/en-us/azure/api-management/llm-emit-token-metric-policy>
- <https://learn.microsoft.com/en-us/azure/api-management/api-management-policy-expressions>

---

## Open items to resolve during M1

1. **Capacity** for `gpt-5.4-mini` Global Standard in Sweden Central. The documentation lists
   the region, but whether this subscription has quota needs a read-only check:
   `scripts/lab_preflight.py` (ADR-0018).

The log category name and the LLM message logging question were resolved in ADR-0008.
