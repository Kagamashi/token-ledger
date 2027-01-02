# Next

State on 2027-01-02. The repository is public and the break-even calculator is online at
<https://kagamashi.github.io/token-ledger/>. The Azure lab is written but has never run, and Azure
is parked until **11 January 2027**.

## What works

- `token-ledger breakeven` and the same calculator as a web page in `web/`. CI compares the two on
  about 3,000 workloads, including Microsoft's worked example.
- The price tools: `prices show`, `validate`, `fetch` and `refresh`.

## What is untested

- **Everything in Azure.** `terraform plan` has never run, no Kusto engine has executed the queries,
  and `chargeback` and `scripts/lab_preflight.py` have only met fake answers.
- **The gateway policies.** API Management has to compile the request check of ADR-0019. Send one call
  with `"service_tier": "priority"`, which must give `400`, and a normal one, which must work.
- **The web page** in Safari, in Firefox, on a real phone and with a screen reader. It was checked in
  a Chromium browser at desktop and phone size, in both themes and with the keyboard.

## Walls: only the owner can do these

| Wall | What to do |
| --- | --- |
| Azure, from 11 January | Run `az login --tenant <directory-id>`, then `python3 scripts/lab_preflight.py`. |
| Deploy the lab? | Decide after a clean plan. About $48 a month while it exists (a hypothesis, see [docs/COSTS.md](docs/COSTS.md)). |

## Keeping the web page current

Merging does not update the published page. After a price refresh or a change in `web/`, start
Actions → **Publish web calculator** → Run workflow.

## First step for the next session

From 11 January: run the preflight check and fix what it reports. Then follow
[infra/terraform/README.md](infra/terraform/README.md) up to `terraform plan`. **Do not apply.**
