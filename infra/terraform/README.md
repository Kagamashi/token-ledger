# infra/terraform

**M1 is written but has never been planned or applied against Azure.** It passes `fmt`,
`validate` and `tflint`. The milestone spec is in [PLAN.md](../../PLAN.md#m1--terraform), and the
design choices are in ADR-0008 to ADR-0011 in [docs/DECISIONS.md](../../docs/DECISIONS.md).

## Rules for this directory

- **Never run `terraform apply` without explicit, in-the-moment approval.** `plan` is fine.
- `terraform destroy` at the end of a lab session. API Management bills per unit-hour from
  creation to deletion and cannot be paused — see [docs/COSTS.md](../../docs/COSTS.md).
- Never commit `*.tfvars` or `*.tfstate*`. Both are gitignored, and gitleaks runs
  pre-commit, but the habit matters more than the tooling.
- Commit `.terraform.lock.hcl` so provider versions are reproducible.
- CI runs `fmt -check`, `validate` with `-backend=false`, and `tflint`. CI has no Azure
  credentials by design and must never need them.

## Layout

| Path | Purpose |
| --- | --- |
| `envs/lab/` | The only environment: the owner's personal subscription |
| `envs/lab/policies/` | API Management policy XML, templated by Terraform |
| `envs/lab/openapi/` | The one API operation the gateway exposes |

## What it costs

The gateway is the cost: a hypothesis of about $0.07 per hour, or $48 per month, for the
Developer tier, whether or not anyone calls it. Model tokens are billed per use. Sources and
confidence levels are in [docs/COSTS.md](../../docs/COSTS.md).

## Before the first plan

Sign in, then run the preflight check. It only reads: the account, the resource providers, the
model quota and the region's capacity for the model. It has been tested with a fake `az`, never
against a real subscription.

```bash
python3 scripts/lab_preflight.py
```

Reading the quota needs the `Cognitive Services Usages Reader` or `Reader` role on the
subscription.

Two steps are done by hand, once per subscription. Both need `az login`.

1. Register the resource providers. This is a write, so it needs the same approval as any
   other `az` command that writes:

   ```bash
   for p in Microsoft.ApiManagement Microsoft.CognitiveServices Microsoft.Insights Microsoft.OperationalInsights; do
     az provider register --namespace "$p"
   done
   ```

2. Point Terraform at the subscription through the environment, never through a file:

   ```bash
   export ARM_SUBSCRIPTION_ID="$(az account show --query id -o tsv)"
   ```

## Plan

```bash
cd infra/terraform/envs/lab
terraform init
terraform plan
```

State is local and contains the team subscription keys. It is gitignored; keep it private.

## After an approved apply

1. Switch on custom metrics, which Terraform cannot do. In the Application Insights resource:
   **Usage and estimated costs → Custom metrics (Preview) → With dimensions**. Without it,
   `llm-emit-token-metric` emits nothing.
2. Send a request as one team:

   ```bash
   curl "$(terraform output -raw gateway_base_url)chat/completions" \
     -H "api-key: $(terraform output -json team_subscription_keys | jq -r '."team-alpha"')" \
     -H "x-app-id: smoke-test" \
     -H "Content-Type: application/json" \
     -d '{"model": "gpt-5.4-mini", "max_completion_tokens": 200, "messages": [{"role": "user", "content": "Say hello."}]}'
   ```

   With an OpenAI SDK, set the base URL to `gateway_base_url` and pass the team key as an extra
   `api-key` header; the SDK's own key is ignored.
3. Check that `ApiManagementGatewayLlmLog` has a row with token counts, and that the
   matching `ApiManagementGatewayLogs` row has the header. ADR-0008 explains what to check if
   either is missing.
4. Point the chargeback report at the workspace. It needs the `Log Analytics Reader` role there:

   ```bash
   export TOKEN_LEDGER_WORKSPACE_ID="$(terraform output -raw log_analytics_workspace_id)"
   ```

## Destroy

```bash
terraform destroy
```

Expect 30–45 minutes on the Developer tier. Destroy deletes the whole resource group,
including the collected logs, so export anything you want to keep first.
