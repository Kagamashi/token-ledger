# Next

State on 2027-01-01. The break-even calculator is ready to publish. The Azure lab is written but has
never run, and Azure is parked until **11 January 2027**.

## What works

- `token-ledger breakeven` and the same calculator as a web page in `web/`. CI compares the two on
  about 3,000 workloads, including Microsoft's worked example.
- The price tools: `prices show`, `validate`, `fetch` and `refresh`.

## What is untested

- **Everything in Azure.** `terraform plan` has never run, no Kusto engine has executed the queries,
  and `chargeback` and `scripts/lab_preflight.py` have only met fake answers.
- **The Pages workflow.** It has never been started.
- **The web page** in Safari, in Firefox, on a real phone and with a screen reader. It was checked in
  a Chromium browser at desktop and phone size, in both themes and with the keyboard.

## Walls: only the owner can do these

| Wall | What to do |
| --- | --- |
| Publish | Refresh the prices as in the list at the end of [PLAN.md](PLAN.md). Make the fresh copy below, push it to a new repository and make that one public. Then switch on branch protection. |
| Web page online | After that: Settings → Pages → Source: **GitHub Actions**. Then Actions → **Publish web calculator** → Run workflow. |
| Azure, from 11 January | Run `az login --tenant <directory-id>`, then `python3 scripts/lab_preflight.py`. |
| Deploy the lab? | Decide after a clean plan. About $48 a month while it exists (a hypothesis, see [docs/COSTS.md](docs/COSTS.md)). |

The fresh copy, run from this folder. It copies `main` from GitHub, not local files, and stops if the
target folder exists:

```bash
git fetch origin && mkdir ../token-ledger-public &&
  git archive origin/main | tar -x -C ../token-ledger-public &&
  cd ../token-ledger-public && git init -b main &&
  git config user.email "<your GitHub noreply address>" &&
  git add -A && git commit -m "Publish token-ledger" &&
  gitleaks detect --source . --config .gitleaks.toml
```

## First step for the next session

From 11 January: run the preflight check and fix what it reports. Then follow
[infra/terraform/README.md](infra/terraform/README.md) up to `terraform plan`. **Do not apply.**
