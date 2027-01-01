# What this lab costs

**Every figure on this page is a hypothesis, not a quote.** Each carries a source and the
date it was read. Azure list prices vary by region, currency, and agreement, and they
change. Verify against the [Azure pricing calculator](https://azure.microsoft.com/pricing/calculator/)
or an actual invoice before trusting any number here.

A note on sourcing: Azure's pricing web pages render prices in the browser. An automated
client fetching them receives `$-` placeholders, so **no figure below was read directly
from a Microsoft pricing page**. Token prices come from the public
[Azure Retail Prices API](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices);
infrastructure figures come from third-party trackers that query the same API and are
flagged as unverified.

## The expensive part is the gateway, not the tokens

This is the finding worth internalising before running anything. For a lab workload, API
Management costs far more than the model it fronts.

| Component | Billing model | Hypothesis | Confidence |
| --- | --- | --- | --- |
| API Management, Developer (classic) | per unit-hour, runs continuously | **~$0.07/hr, ~$48/mo** | Low — third-party, not verified |
| API Management, Basic v2 (alternative) | per unit-hour, runs continuously | **~$0.21/hr, ~$150/mo** | Low — third-party, not verified |
| Foundry `gpt-5.4-mini`, Global Standard | per token, pay as you go | **$0.75/1M in, $4.50/1M out** | Good — Retail Prices API, 2027-01-01, Sweden Central, USD |
| Log Analytics | per GB ingested + retained | Depends entirely on traffic | Not estimated |
| Application Insights | workspace-based, as above | Shares the Log Analytics workspace | Not estimated |

The gateway bills whether or not a single request is made. At the `gpt-5.4-mini` prices
above, roughly **64 million input tokens per month** would be needed before model spend
matched a ~$48/month Developer-tier gateway. No lab generates that. **Shut the lab down
when you are not using it.**

## Deleting is the only way to stop paying

- **API Management** bills per unit-hour from creation to deletion. There is no pause.
- **Foundry Standard deployments** bill per token, so an idle deployment costs nothing. The
  Foundry account itself is free to keep.
- **Provisioned (PTU) deployments** bill per deployed PTU per hour regardless of
  utilisation, and Microsoft is explicit that they "can't be paused. Billing stops only
  when the deployment is deleted." This project does **not** deploy PTU; M4 only models
  the cost of one.
- **Log Analytics** bills on ingestion and retention. Data already ingested keeps costing
  until it ages out or the workspace is deleted.

Classic-tier API Management takes roughly 30–45 minutes to create and a comparable time to
delete, which is the real argument for `terraform destroy` at the end of a session rather
than leaving it running "just for now".

## If you model PTU (M4)

The calculator takes `--ptu-hourly-rate` as an explicit input, so the rate is always your own
hypothesis. These are the public list prices per PTU for Sweden Central in USD, as a starting
point. They are hypotheses, not quotes:

| Deployment type | Hourly | 1-month reservation | 1-year reservation |
| --- | --- | --- | --- |
| Global | 1.00 | 260 (0.3562/hour) | 2,652 (0.3027/hour) |
| Data Zone | 1.20 | 312 (0.4274/hour) | 3,180 (0.3630/hour) |
| Regional | 2.36 | 338 (0.4630/hour) | 3,444 (0.3932/hour) |

The bracketed figure is the price of the whole term divided by 730 or 8,760 hours. Use it as
`--ptu-hourly-rate` to model a reservation. The API labels reservation rows `1/Hour`, but the
price is for the term.

Source: [Azure Retail Prices API](https://prices.azure.com/api/retail/prices), `Foundry Models`,
product `Azure OpenAI` for hourly rates and `Azure AI Foundry Provisioned Throughput
Reservation` for reservations (accessed 2027-01-01). The table copies
[`prices/ptu-rates.yaml`](../prices/ptu-rates.yaml), and a test fails if they differ.

**At list prices, hourly PTU billing rarely pays off.** With no caching, one Global PTU that is
fully used all month does about $260 of pay-as-you-go work on `gpt-5.4-mini`, `gpt-5.2` or
`gpt-4.1`. That is the price of the one-month reservation, and about a third of the $730 that
hourly billing costs. Prompt caching moves the balance towards PTU, because cached tokens use no
PTU capacity but are still billed on pay-as-you-go.

Three things dominate any PTU estimate and are easy to get wrong:

1. **Minimums, not the raw calculation.** `gpt-4.1` has a minimum deployment of 15 PTU on
   Global and Data Zone, but **50 PTU on Regional**, in increments of 50. The smallest
   deployable Regional configuration can cost several times a naive estimate.
2. **Peak is not average.** PTUs are sized for peak traffic, but pay-as-you-go bills actual
   volume. Without `--average-rpm` the calculator assumes the peak lasts all month, which is
   the best case for PTU.
3. **Reservations do not reserve capacity.** Microsoft's guidance is to create the
   deployment first to confirm capacity exists, *then* buy the reservation. Buying first
   risks committing to PTUs that cannot be deployed. Deleting a deployment does not cancel
   a reservation.

Source: <https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/provisioned-throughput-billing>
(accessed 2027-01-01).

## Keeping the figures honest

- Refresh token prices and PTU rates with `token-ledger prices refresh`, which also updates
  each `source.fetched_at`. Review the diff, run
  `uv run python scripts/build_web_data.py`, then `uv run pytest`: it fails until the web page and
  the figures quoted here and in the README match the tables again.
- `token-ledger prices show` warns when either table is more than 90 days old.
- Reconcile a chargeback total against Azure Cost Management for the same period. Cost
  Management cannot split spend by team — all teams share one deployment — but it is the
  right check that the overall total is in the right range.
