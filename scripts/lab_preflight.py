"""Check, without changing anything, that the Azure lab could be planned.

    az login --tenant <directory-id>     # you do this first
    python3 scripts/lab_preflight.py

It asks Azure four things: which account is signed in, whether the resource providers are
registered, whether the model quota covers the lab, and whether the region has capacity for the
model. Every call only reads; `az()` refuses any command or option that is not on its list.

Exit code: 0 everything is ready, 1 something needs doing, 2 something could not be checked.
Needs only Python and the Azure CLI. IDs are shortened in the output, but the account and
subscription names are not, so do not paste it in public.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys

# What the lab Terraform deploys. tests/test_lab_preflight.py compares these with variables.tf.
LOCATION = "swedencentral"
MODEL = "gpt-5.4-mini"
MODEL_VERSION = "2026-03-17"
SKU = "GlobalStandard"
NEEDED_CAPACITY = 35  # thousands of tokens per minute: the sum of the team limits
PROVIDERS = (
    "Microsoft.ApiManagement",
    "Microsoft.CognitiveServices",
    "Microsoft.Insights",
    "Microsoft.OperationalInsights",
)

#: The only commands this script may run, each with exactly these options. All of them read.
READ_ONLY = {
    ("account", "show"): (),
    ("provider", "show"): ("--namespace", "--subscription"),
    ("cognitiveservices", "usage", "list"): ("--location", "--subscription"),
    ("rest", "--method", "get"): ("--url",),
}
AZURE = "https://management.azure.com/"
TIMEOUT_SECONDS = 120
GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)

READY, TODO, UNKNOWN = "ready", "TO DO", "UNKNOWN"


class CannotCheck(Exception):
    """Azure did not give an answer this script understands."""


def _only_reads(args: tuple[str, ...]) -> bool:
    for command, options in READ_ONLY.items():
        rest = args[len(command) :]
        if args[: len(command)] == command and rest[::2] == options:
            values = dict(zip(options, rest[1::2], strict=False))
            return (
                len(values) == len(options)
                and not any(value.startswith("-") for value in values.values())
                and values.get("--url", AZURE).startswith(AZURE)
            )
    return False


def az(*args: str):
    """Run one read-only Azure CLI command and return its decoded JSON."""
    if not _only_reads(args):
        raise AssertionError(f"not a read-only command: az {' '.join(args)}")
    # Never let the CLI stop to ask a question or install an extension.
    env = os.environ | {"AZURE_EXTENSION_USE_DYNAMIC_INSTALL": "no"}
    try:
        run = subprocess.run(
            ["az", *args, "--output", "json"],
            capture_output=True,
            text=True,
            errors="replace",
            env=env,
            stdin=subprocess.DEVNULL,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CannotCheck(f"az {args[0]} gave no answer in {TIMEOUT_SECONDS} s") from exc
    if run.returncode != 0:
        lines = run.stderr.strip().splitlines() or ["no error message"]
        reason = next((line for line in lines if line.startswith("ERROR")), lines[0])
        raise CannotCheck(f"az {' '.join(args[:3])} failed: {reason}")
    try:
        return json.loads(run.stdout)
    except ValueError as exc:
        raise CannotCheck(f"az {' '.join(args[:3])} did not return JSON") from exc


def shorten(identifier: str) -> str:
    return f"{identifier[:4]}..." if identifier else "(none)"


def number(value) -> float:
    """A quota figure, or an error: text, NaN, infinity and negative numbers are not figures."""
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise CannotCheck(f"Azure gave {value!r} where a number was expected")
    return float(value)


def check_account() -> tuple[str, str, str]:
    """Status, message, and the subscription ID for the later checks."""
    account = az("account", "show")
    subscription = str(account["id"])
    if not GUID.fullmatch(subscription):
        raise CannotCheck(f"the signed-in account has no subscription ID, only {subscription!r}")
    who = (account.get("user") or {}).get("name", "(unknown)")
    summary = (
        f"{who}, subscription {account.get('name')!r} ({shorten(subscription)}), "
        f"directory {shorten(str(account.get('tenantId', '')))}, state {account.get('state')}"
    )
    wanted = os.environ.get("ARM_SUBSCRIPTION_ID", "")
    if wanted and wanted.lower() != subscription.lower():
        message = f"{summary}. Terraform would use another one: ARM_SUBSCRIPTION_ID is "
        return TODO, f"{message}{shorten(wanted)}", subscription
    if account.get("state") != "Enabled":
        return TODO, f"{summary}. The subscription must be Enabled", subscription
    return READY, f"{summary}. Is this the lab subscription?", subscription


def check_provider(namespace: str, subscription: str) -> tuple[str, str]:
    provider = az("provider", "show", "--namespace", namespace, "--subscription", subscription)
    state = provider["registrationState"]
    if state == "Registered":
        return READY, state
    return TODO, f"{state}. Registering is a write: see infra/terraform/README.md"


def check_quota(subscription: str) -> tuple[str, str]:
    wanted = f"OpenAI.{SKU}.{MODEL}"
    usages = az(
        "cognitiveservices", "usage", "list",
        "--location", LOCATION, "--subscription", subscription,
    )  # fmt: skip
    found = [u for u in usages if u["name"]["value"].lower() == wanted.lower()]
    if len(found) != 1:
        raise CannotCheck(f"{len(found)} quota entries named {wanted} in {LOCATION}, expected 1")
    limit, used = number(found[0]["limit"]), number(found[0]["currentValue"])
    free = limit - used
    message = f"{free:g}K of {limit:g}K tokens per minute free, the lab needs {NEEDED_CAPACITY}K"
    return (READY if free >= NEEDED_CAPACITY else TODO), message


def check_capacity(subscription: str) -> tuple[str, str]:
    url = (
        f"https://management.azure.com/subscriptions/{subscription}/providers/"
        "Microsoft.CognitiveServices/modelCapacities?api-version=2024-10-01"
        f"&modelFormat=OpenAI&modelName={MODEL}&modelVersion={MODEL_VERSION}"
    )
    answer = az("rest", "--method", "get", "--url", url)
    found = [
        number(entry["properties"]["availableCapacity"])
        for entry in answer["value"]
        if entry["location"].lower() == LOCATION and entry["properties"]["skuName"] == SKU
    ]
    if not found:
        more = " on the first page of results" if answer.get("nextLink") else ""
        raise CannotCheck(f"no {SKU} entry for {MODEL} {MODEL_VERSION} in {LOCATION}{more}")
    free = max(found)
    message = f"{free:g} units available, the lab needs {NEEDED_CAPACITY}"
    return (READY if free >= NEEDED_CAPACITY else TODO), message


def main() -> int:
    sys.stdout.reconfigure(errors="replace")  # a name the terminal cannot show is not a failure
    if shutil.which("az") is None:
        print("The Azure CLI (`az`) is not installed.", file=sys.stderr)
        return 2

    statuses = []

    def report(label: str, check, *args):
        try:
            status, message, *rest = check(*args)
        except CannotCheck as exc:
            status, message, rest = UNKNOWN, str(exc), []
        except Exception as exc:  # whatever went wrong, the check did not pass
            status, message, rest = UNKNOWN, f"unexpected answer from Azure: {exc!r}", []
        statuses.append(status)
        message = GUID.sub(lambda match: shorten(match[0]), message)
        print(f"{status:<8} {label}: {message}")
        return rest[0] if rest else None

    subscription = report("Account", check_account)
    if subscription is None:
        print("\nSign in first: az login --tenant <directory-id>. Nothing else was checked.")
        return 2
    for namespace in PROVIDERS:
        report(namespace, check_provider, namespace, subscription)
    report("Model quota", check_quota, subscription)
    report("Region capacity", check_capacity, subscription)

    if UNKNOWN in statuses:
        print("\nSome checks gave no answer. Look at those before you plan.")
        return 2
    if TODO in statuses:
        print("\nNot ready. Nothing was changed.")
        return 1
    print("\nReady for `terraform plan`. Nothing was changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
