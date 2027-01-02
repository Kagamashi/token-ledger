"""The gateway policies, as text. What API Management does with them can only be seen in Azure."""

from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

POLICIES = Path(__file__).resolve().parents[1] / "infra/terraform/envs/lab/policies"


def _inbound(name: str) -> ElementTree.Element:
    text = re.sub(r"\$\{\w+\}", "1", (POLICIES / name).read_text(encoding="utf-8"))
    if name == "team.xml.tftpl":
        # API Management accepts plain quotes inside an expression. XML does not.
        text = re.sub(r'"@\(.*?\)"', '"expression"', text)
    return ElementTree.fromstring(text).find("inbound")


def test_no_caller_text_becomes_a_metric_dimension():
    dimensions = _inbound("team.xml.tftpl").findall("llm-emit-token-metric/dimension")
    assert [d.get("name") for d in dimensions] == ["Team", "Model", "Subscription ID"]
    assert "Request" not in "".join(d.get("value", "") for d in dimensions)


@pytest.mark.parametrize("option", ["service_tier", "web_search_options"])
def test_options_without_a_price_are_looked_for(option):
    check = _inbound("api.xml.tftpl").find("set-variable[@name='refused']").get("value")
    assert f'return "{option}";' in check


def test_a_request_is_judged_before_it_is_routed():
    steps = [element.tag for element in _inbound("api.xml.tftpl")]
    assert steps.index("set-variable") < steps.index("set-backend-service")
    refusal = _inbound("api.xml.tftpl").findall("choose/when")[1]
    assert refusal.get("condition") == '@((string)context.Variables["refused"] != "")'
    assert refusal.find("return-response/set-status").get("code") == "400"


def test_no_caller_credential_reaches_the_model():
    inbound = _inbound("api.xml.tftpl")
    removed = [e.get("name") for e in inbound if e.get("exists-action") == "delete"]
    assert {"api-key", "Authorization", "subscription-key"} <= set(removed)
