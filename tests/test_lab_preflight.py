"""The preflight script against a fake `az`. No test can reach a real one.

The script runs with a PATH that holds only the fake. Its answers follow the shapes in the
documentation (ADR-0018); nobody has compared them with a live subscription yet.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/lab_preflight.py"
LAB = ROOT / "infra/terraform"
SUBSCRIPTION = "00000000-0000-0000-0000-000000000000"

spec = importlib.util.spec_from_file_location("lab_preflight", SCRIPT)
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)

FAKE_AZ = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "calls.jsonl", "a") as log:
    log.write(json.dumps(args) + "\\n")
for prefix, answer in json.loads((here / "answers.json").read_text()):
    if all(part in args for part in prefix):
        if isinstance(answer, str):
            print(answer, file=sys.stderr)
            sys.exit(1)
        print(json.dumps(answer))
        sys.exit(0)
sys.exit("fake az has no answer for " + " ".join(args))
"""


def _answers(**changes):
    answers = {
        "account": {
            "id": SUBSCRIPTION,
            "name": "contoso-lab",
            "state": "Enabled",
            "tenantId": SUBSCRIPTION,
            "user": {"name": "someone@example.com", "type": "user"},
        },
        "providers": {namespace: "Registered" for namespace in preflight.PROVIDERS},
        "usage": [
            {"name": {"value": "AccountCount"}, "currentValue": 0, "limit": 200},
            {
                "name": {"value": "OpenAI.GlobalStandard.gpt-5.4-mini"},
                "currentValue": 10.0,
                "limit": 200.0,
                "unit": "Count",
            },
        ],
        "capacity": {"value": [_capacity("swedencentral", "GlobalStandard", 300)]},
    } | changes
    providers = answers["providers"]
    return [
        (["account", "show"], answers["account"]),
        *((["provider", "show", n], {"registrationState": s}) for n, s in providers.items()),
        (["usage", "list"], answers["usage"]),
        (["rest"], answers["capacity"]),
    ]


def _capacity(location, sku, units):
    return {"location": location, "properties": {"skuName": sku, "availableCapacity": units}}


@pytest.fixture
def run(tmp_path):
    def _run(answers=None, env=None):
        fake = tmp_path / "az"
        fake.write_text(FAKE_AZ.format(python=sys.executable))
        fake.chmod(0o755)
        (tmp_path / "answers.json").write_text(json.dumps(answers or _answers()))
        result = subprocess.run(
            [sys.executable, SCRIPT],
            env={"PATH": str(tmp_path), "PYTHONUTF8": "1"} | (env or {}),
            capture_output=True,
            text=True,
            check=False,
        )
        log = tmp_path / "calls.jsonl"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls

    return _run


def test_ready(run):
    result, calls = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Ready for `terraform plan`" in result.stdout
    assert "190K of 200K tokens per minute free" in result.stdout
    assert len(calls) == 3 + len(preflight.PROVIDERS)


def test_sends_exactly_these_commands(run):
    """Every argument: all of them read, and all of them ask about the right subscription."""
    _, calls = run()
    capacity_url = (
        f"https://management.azure.com/subscriptions/{SUBSCRIPTION}/providers/"
        "Microsoft.CognitiveServices/modelCapacities?api-version=2024-10-01"
        "&modelFormat=OpenAI&modelName=gpt-5.4-mini&modelVersion=2026-03-17"
    )
    last = f"--subscription {SUBSCRIPTION} --output json"
    assert [" ".join(call) for call in calls] == [
        "account show --output json",
        f"provider show --namespace Microsoft.ApiManagement {last}",
        f"provider show --namespace Microsoft.CognitiveServices {last}",
        f"provider show --namespace Microsoft.Insights {last}",
        f"provider show --namespace Microsoft.OperationalInsights {last}",
        f"cognitiveservices usage list --location swedencentral {last}",
        f"rest --method get --url {capacity_url} --output json",
    ]


@pytest.mark.parametrize(
    "command",
    [
        ("provider", "register", "--namespace", "x"),
        ("rest", "--method", "put"),
        ("group", "create"),
        ("login",),
        (),
        ("rest", "--method", "get", "--method", "put", "--url", "https://management.azure.com/"),
        ("rest", "--method", "get", "--url", "https://management.azure.com/", "--body", "{}"),
        ("rest", "--method", "get", "--url", "https://example.com/"),
        ("rest", "--method", "get", "--url", "--method=put"),
        ("rest", "--method", "get", "--url"),
        ("account", "show", "--debug"),
    ],
)
def test_refuses_commands_that_are_not_on_the_list(command, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))  # if the guard fails, there is still no `az` to run
    with pytest.raises(AssertionError, match="not a read-only command"):
        preflight.az(*command)


def test_identifiers_are_shortened(run):
    error = f"ERROR: (AuthorizationFailed) no access to '/subscriptions/{SUBSCRIPTION.upper()}'"
    for answers in (_answers(), _answers(usage=error)):
        result, _ = run(answers)
        assert "0000..." in result.stdout
        assert not preflight.GUID.search(result.stdout + result.stderr)


def test_shows_the_error_and_not_the_warning_before_it(run):
    result, _ = run(_answers(usage="WARNING: preview\nERROR: (AuthorizationFailed) no access"))
    assert "AuthorizationFailed" in result.stdout


def test_no_answer_in_time(monkeypatch):
    def slow(command, **options):
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.setattr(preflight.subprocess, "run", slow)
    with pytest.raises(preflight.CannotCheck, match=r"^az account gave no answer in 120 s$"):
        preflight.az("account", "show")


def test_a_name_the_terminal_cannot_show(run):
    account = _answers()[0][1] | {"name": "laboratorium Łódź"}
    result, _ = run(_answers(account=account), env={"PYTHONIOENCODING": "ascii"})
    assert result.returncode == 0, result.stderr


def test_an_answer_that_is_not_json(tmp_path, monkeypatch):
    fake = tmp_path / "az"
    fake.write_text("#!/bin/sh\necho not json\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(preflight.CannotCheck, match="did not return JSON"):
        preflight.az("account", "show")


def test_exactly_enough_is_enough(run):
    result, _ = run(
        _answers(
            usage=[_answers()[-2][1][1] | {"limit": 45.0}],
            capacity={"value": [_capacity("swedencentral", "GlobalStandard", 35)]},
        )
    )
    assert result.returncode == 0, result.stdout


def test_no_answer_outranks_something_to_do(run):
    account = _answers()[0][1] | {"state": "Disabled"}
    result, _ = run(_answers(account=account, usage=[]))
    assert "TO DO " in result.stdout
    assert result.returncode == 2


def test_not_signed_in_stops_at_once(run):
    answers = _answers(account="ERROR: Please run 'az login' to setup account.")
    result, calls = run(answers)
    assert result.returncode == 2
    assert "Please run 'az login'" in result.stdout
    assert "Nothing else was checked" in result.stdout
    assert len(calls) == 1


def test_another_subscription_than_terraform_would_use(run):
    result, _ = run(env={"ARM_SUBSCRIPTION_ID": "11111111-1111-1111-1111-111111111111"})
    assert result.returncode == 1
    assert "Terraform would use another one" in result.stdout


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"account": _answers()[0][1] | {"state": "Disabled"}}, "must be Enabled"),
        (
            {
                "providers": dict.fromkeys(preflight.PROVIDERS, "Registered")
                | {"Microsoft.Insights": "NotRegistered"}
            },
            "TO DO    Microsoft.Insights: NotRegistered",
        ),
        (
            {
                "providers": dict.fromkeys(preflight.PROVIDERS, "Registered")
                | {"Microsoft.ApiManagement": "Registering"}
            },
            "TO DO    Microsoft.ApiManagement: Registering",
        ),
        (
            {"usage": [_answers()[-2][1][1] | {"limit": 44.0}]},
            "34K of 44K tokens per minute free, the lab needs 35K",
        ),
        (
            {"capacity": {"value": [_capacity("swedencentral", "GlobalStandard", 34)]}},
            "34 units available, the lab needs 35",
        ),
    ],
)
def test_something_to_do(run, changes, expected):
    result, _ = run(_answers(**changes))
    assert result.returncode == 1
    assert expected in result.stdout
    assert "Not ready" in result.stdout


USAGE = _answers()[-2][1][1]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"usage": []}, "0 quota entries named OpenAI.GlobalStandard.gpt-5.4-mini"),
        ({"usage": {"unexpected": True}}, "unexpected answer from Azure"),
        ({"usage": "ERROR: (AuthorizationFailed) no access"}, "AuthorizationFailed"),
        ({"capacity": {"value": [_capacity("westeurope", "GlobalStandard", 300)]}}, "no Global"),
        ({"capacity": {"value": [_capacity("swedencentral", "Standard", 300)]}}, "no Global"),
        ({"capacity": {}}, "unexpected answer from Azure"),
        ({"account": {"name": "no id"}}, "unexpected answer from Azure"),
        ({"account": _answers()[0][1] | {"id": None}}, "no subscription ID"),
        ({"usage": [USAGE | {"limit": float("inf")}]}, "where a number was expected"),
        ({"usage": [USAGE | {"currentValue": -10}]}, "where a number was expected"),
        ({"usage": [USAGE | {"limit": 10**400}]}, "unexpected answer from Azure"),
        (
            {"capacity": {"value": [_capacity("swedencentral", "GlobalStandard", "300")]}},
            "where a number was expected",
        ),
    ],
)
def test_no_answer_is_never_reported_as_ready(run, changes, expected):
    result, _ = run(_answers(**changes))
    assert result.returncode == 2
    assert expected in result.stdout


def test_azure_cli_missing(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = subprocess.run(
        [sys.executable, SCRIPT],
        env={"PATH": str(empty)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "not installed" in result.stderr


def test_constants_match_the_lab():
    variables = (LAB / "envs/lab/variables.tf").read_text()

    def default(name):
        return variables.split(f'variable "{name}"')[1].split("\nvariable ")[0]

    assert f'"{preflight.LOCATION}"' in default("location")
    assert f'"{preflight.MODEL}"' in default("model")
    assert f'"{preflight.MODEL_VERSION}"' in default("model")
    limits = [int(n) for n in re.findall(r"tokens_per_minute = (\d+)", default("teams"))]
    assert len(limits) == 3
    assert -(-sum(limits) // 1000) == preflight.NEEDED_CAPACITY
    assert f'"{preflight.SKU}"' in (LAB / "envs/lab/foundry.tf").read_text()

    runbook = (LAB / "README.md").read_text()
    loop = re.search(r"for p in (.+); do", runbook)
    assert sorted(loop[1].split()) == sorted(preflight.PROVIDERS)
