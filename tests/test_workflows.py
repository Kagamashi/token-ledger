"""CLAUDE.md: no workflow may deploy, delete or change a cloud resource unless started by hand.

Anything that starts by itself must hold nothing it could do that with: no secrets, no write
permission, no cloud sign-in, no protected environment and no workflow from elsewhere.
"""

from __future__ import annotations

import re

import pytest
import yaml

from token_ledger.prices import default_table_path

WORKFLOWS = sorted((default_table_path().parents[1] / ".github/workflows").glob("*.y*ml"))

#: Reviewed: none of these can change anything outside the run. Add to the list deliberately.
HARMLESS_ACTIONS = {
    "actions/checkout",
    "actions/setup-node",
    "astral-sh/setup-uv",
    "gitleaks/gitleaks-action",
    "hashicorp/setup-terraform",
    "terraform-linters/setup-tflint",
}
CLOUD_COMMAND = re.compile(r"\b(az|azd|gh)\s|\bterraform\b[^\n]*\b(apply|destroy|import)\b")


def _load(path):
    # YAML 1.1 reads the key `on` as the boolean True.
    data = yaml.safe_load(path.read_text())
    triggers = data[True]
    return data, {triggers} if isinstance(triggers, str) else set(triggers)


def _problems(path):
    """Everything that could let a workflow change something outside its own run."""
    data, _ = _load(path)
    jobs = data["jobs"].values()
    found = []
    if data.get("permissions") is None:
        found.append("no permissions block, so the token may write")
    for block in [data.get("permissions"), *(job.get("permissions") for job in jobs)]:
        if "write" in str(block):
            found.append(f"write permission: {block}")
    secrets = set(re.findall(r"secrets\.(\w+)|secrets\[", path.read_text())) - {"GITHUB_TOKEN"}
    if secrets or any("secrets" in job for job in jobs):
        found.append(f"uses secrets: {secrets or 'inherit'}")
    for job in jobs:
        found += [f"job has {key!r}" for key in ("uses", "environment") if key in job]
        if job.get("runs-on") != "ubuntu-latest":
            found.append("not on a clean GitHub runner")
        for step in job.get("steps", []):
            action = str(step.get("uses", "")).split("@")[0]
            if action and action not in HARMLESS_ACTIONS:
                found.append(f"action not on the list: {action}")
            if CLOUD_COMMAND.search(str(step.get("run", ""))):
                found.append(f"cloud command: {step['run']}")
    return found


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflows_that_start_by_themselves_can_change_nothing(path):
    if _load(path)[1] != {"workflow_dispatch"}:
        assert _problems(path) == []


READ = "permissions: {contents: read}\n"


@pytest.mark.parametrize(
    "body",
    [
        "jobs: {a: {runs-on: ubuntu-latest, steps: [{run: make}]}}",
        "permissions: write-all\njobs: {a: {runs-on: ubuntu-latest, steps: [{run: make}]}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, permissions: {id-token: write}, steps: []}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, steps: [{run: terraform apply}]}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, steps: [{run: terraform -chdir=x destroy}]}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, steps: [{run: az group delete -n rg}]}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, steps: [{run: azd up}]}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, steps: [{uses: azure/login@v2}]}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, environment: production, steps: []}}",
        READ + "jobs: {a: {runs-on: self-hosted, steps: [{run: make}]}}",
        READ + "jobs: {a: {uses: octo/infra/.github/workflows/x.yml@main, secrets: inherit}}",
        READ + "jobs: {a: {runs-on: ubuntu-latest, env: {K: '${{ secrets.KEY }}'}, steps: []}}",
    ],
)
def test_the_guard_sees(body, tmp_path):
    path = tmp_path / "x.yml"
    path.write_text("on: push\n" + body)
    assert _problems(path)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_actions_are_pinned_to_a_commit(path):
    """A tag can be moved to other code. A commit cannot."""
    for job in _load(path)[0]["jobs"].values():
        for step in job.get("steps", []):
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), step["uses"]


def test_publishing_is_manual():
    path = next(p for p in WORKFLOWS if p.name == "pages.yml")
    assert _load(path)[1] == {"workflow_dispatch"}
