"""Offline checks for the KQL files and the workbook that embeds them.

There is no Kusto engine here, so these tests cannot prove that a query runs. They catch
what would fail silently: a misspelled column, a query that drifts from its siblings, or
one that reads prompt text.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
QUERIES = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / "queries").glob("*.kql")}
TOKEN_QUERIES = sorted(set(QUERIES) - {"throttling.kql"})

#: Columns these queries may read, from the Azure Monitor table reference (2027-01-01):
#: https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewayllmlog
#: https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewaylogs
DOCUMENTED = {
    "ApiManagementGatewayLlmLog",
    "ApiManagementGatewayLogs",
    "ApimSubscriptionId",
    "BackendResponseCode",
    "CompletionTokens",
    "CorrelationId",
    "DeploymentName",
    "ModelName",
    "ProductId",
    "PromptTokens",
    "RequestHeaders",
    "ResponseCode",
    "TimeGenerated",
    "TotalTokens",
}


def _code(text: str) -> str:
    """Query text without comments or string contents."""
    return re.sub(r'"[^"]*"', '""', re.sub(r"//.*", "", text))


def _shared_block(text: str) -> str:
    match = re.search(
        r"^// --- shared usage block.*?^// --- end of shared usage block ---$", text, re.S | re.M
    )
    assert match, "shared usage block is missing"
    return match.group(0)


def test_the_planned_queries_exist():
    assert set(QUERIES) == {
        "chargeback-monthly.kql",
        "throttling.kql",
        "tokens-by-app.kql",
        "tokens-by-model.kql",
        "tokens-by-team.kql",
    }


def test_every_token_query_counts_the_same_way():
    """If one copy changes alone, the dashboard and the bill would disagree."""
    assert len({_shared_block(QUERIES[name]) for name in TOKEN_QUERIES}) == 1


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_columns_are_documented_or_defined_in_the_query(name):
    code = _code(QUERIES[name])
    defined = set(re.findall(r"\b([A-Z]\w*)\s*=(?![=~])", code))
    used = set(re.findall(r"\b[A-Z]\w*", code))
    assert used - defined <= DOCUMENTED


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_period_comes_from_the_caller(name):
    code = _code(QUERIES[name])
    assert "TimeGenerated >= _from and TimeGenerated < _to" in code
    assert not re.search(r"\bago\(|\bnow\(|\bdatetime\(|let _(from|to)\b", code)


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_runs_as_one_block_in_the_portal(name):
    """The Logs editor ends a query at a blank line."""
    text = QUERIES[name]
    assert "\n\n" not in text
    code = _code(text)
    for opening, closing in ("()", "[]"):
        assert code.count(opening) == code.count(closing)


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_never_reads_prompt_or_response_text(name):
    assert not re.search(r"(Request|Response)(Messages|Body)", QUERIES[name])


@pytest.mark.parametrize("name", TOKEN_QUERIES)
def test_unmatched_calls_stay_in_the_total(name):
    code = _code(QUERIES[name])
    assert "join kind=leftouter" in code
    assert "CallsWithoutTokens" in code


def test_the_workbook_embeds_every_query():
    workbook = (ROOT / "infra/terraform/envs/lab/workbook.tf").read_text(encoding="utf-8")
    assert set(re.findall(r'file\s*=\s*"([\w-]+\.kql)"', workbook)) == set(QUERIES)
