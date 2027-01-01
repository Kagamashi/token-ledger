"""Offline tests for price-table loading and validation.

These run without network access and without Azure credentials, so CI can gate
every commit on them.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest
import yaml

from token_ledger.prices import (
    PriceTableError,
    build_filter,
    default_table_path,
    load,
    parse,
    refresh_text,
    tokens_per_unit,
)

MINIMAL = {
    "schema_version": 1,
    "source": {
        "api": "https://prices.azure.com/api/retail/prices",
        "docs": "https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices",
        "filter": "serviceName eq 'Foundry Models'",
        "fetched_at": "2026-12-31",
        "currency": "USD",
    },
    "meters": [
        {
            "model": "gpt-4.1-mini",
            "deployment_type": "GlobalStandard",
            "token_type": "input",
            "unit_of_measure": "1K",
            "unit_price": 0.0004,
        }
    ],
}


def _table(**overrides):
    data = yaml.safe_load(yaml.safe_dump(MINIMAL))
    data.update(overrides)
    return data


# --- unit parsing -------------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ("1K", 1_000),
        ("1M", 1_000_000),
        ("1M Tokens", 1_000_000),
        ("1m tokens", 1_000_000),
        ("100 Tokens", 100),
        ("1B Tokens", 1_000_000_000),
    ],
)
def test_tokens_per_unit_accepts_known_forms(unit, expected):
    assert tokens_per_unit(unit) == expected


@pytest.mark.parametrize("unit", ["1 Hour", "", "per token", "K", "0 Tokens"])
def test_tokens_per_unit_rejects_unknown_forms(unit):
    """An unparsed unit must raise, never default. A wrong multiplier misprices 1000x."""
    with pytest.raises(PriceTableError):
        tokens_per_unit(unit)


# --- schema validation --------------------------------------------------------


def test_parse_accepts_minimal_table():
    table = parse(_table())
    assert len(table.meters) == 1
    assert table.models() == ["gpt-4.1-mini"]
    assert table.source.currency == "USD"


def test_parse_rejects_unknown_schema_version():
    with pytest.raises(PriceTableError, match="schema_version"):
        parse(_table(schema_version=99))


def test_parse_rejects_missing_source():
    data = _table()
    del data["source"]
    with pytest.raises(PriceTableError, match="source"):
        parse(data)


def test_parse_rejects_non_iso_fetched_at():
    data = _table()
    data["source"]["fetched_at"] = "31/12/2026"
    with pytest.raises(PriceTableError, match="ISO date"):
        parse(data)


def test_parse_rejects_unknown_token_type():
    data = _table()
    data["meters"][0]["token_type"] = "reasoning"
    with pytest.raises(PriceTableError, match="token_type"):
        parse(data)


def test_parse_rejects_negative_price():
    data = _table()
    data["meters"][0]["unit_price"] = -1
    with pytest.raises(PriceTableError, match="non-negative"):
        parse(data)


def test_parse_rejects_duplicate_meter():
    data = _table()
    data["meters"].append(dict(data["meters"][0]))
    with pytest.raises(PriceTableError, match="duplicate"):
        parse(data)


def test_parse_rejects_unparsable_unit_at_load_time():
    """A bad unit must fail when the table loads, not later during a report."""
    data = _table()
    data["meters"][0]["unit_of_measure"] = "1 Hour"
    with pytest.raises(PriceTableError, match="unit_of_measure"):
        parse(data)


# --- lookup and costing -------------------------------------------------------


def test_lookup_returns_matching_meter():
    meter = parse(_table()).lookup("gpt-4.1-mini", "GlobalStandard", "input")
    assert meter.unit_price == Decimal("0.0004")


def test_lookup_fails_loudly_on_unknown_model():
    """Missing prices must raise. Costing an unpriced model at zero understates a bill."""
    with pytest.raises(PriceTableError, match="no price for model"):
        parse(_table()).lookup("gpt-5", "GlobalStandard", "input")


def test_cost_for_scales_by_unit():
    meter = parse(_table()).lookup("gpt-4.1-mini", "GlobalStandard", "input")
    # 1,000,000 tokens at $0.0004 per 1K = $0.40
    assert meter.cost_for(1_000_000) == Decimal("0.4")
    assert meter.cost_for(0) == Decimal("0")


def test_cost_for_rejects_negative_tokens():
    meter = parse(_table()).lookup("gpt-4.1-mini", "GlobalStandard", "input")
    with pytest.raises(ValueError):
        meter.cost_for(-1)


# --- the committed table ------------------------------------------------------


def test_committed_table_is_valid():
    table = load(default_table_path())
    assert table.meters, "committed price table must not be empty"
    assert "gpt-4.1-mini" in table.models()


def test_committed_table_prices_the_model_the_lab_deploys():
    """Changing the Terraform model without its prices would fail every report."""
    variables = default_table_path().parents[1] / "infra/terraform/envs/lab/variables.tf"
    block = variables.read_text().split('variable "model"')[1].split("default = {")[1]
    match = re.search(r'name\s*=\s*"([^"]+)"', block)
    assert match, "no default model name in variables.tf"
    table = load(default_table_path())
    for token_type in ("input", "cached_input", "output"):
        table.lookup(match.group(1), "GlobalStandard", token_type)


def test_committed_table_handles_mixed_units():
    """gpt-5.4-mini is priced per 1M tokens and gpt-4.1-mini per 1K."""
    table = load(default_table_path())
    new = table.lookup("gpt-5.4-mini", "GlobalStandard", "input")
    old = table.lookup("gpt-4.1-mini", "GlobalStandard", "input")
    assert new.cost_for(1_000_000) == Decimal("0.75")
    assert old.cost_for(1_000_000) == Decimal("0.4")


def test_committed_table_prices_every_token_type_it_claims_to_support():
    """Each model/deployment pair must price input and output, or a report will fail mid-run."""
    table = load(default_table_path())
    pairs = {(m.model, m.deployment_type) for m in table.meters}
    for model, deployment in pairs:
        for token_type in ("input", "output"):
            table.lookup(model, deployment, token_type)


def test_committed_table_output_costs_more_than_input():
    """Sanity check against a transcription slip: output tokens always cost more."""
    table = load(default_table_path())
    for model, deployment in {(m.model, m.deployment_type) for m in table.meters}:
        inp = table.lookup(model, deployment, "input")
        out = table.lookup(model, deployment, "output")
        assert out.cost_for(1_000_000) > inp.cost_for(1_000_000), f"{model}/{deployment}"


# --- API filter construction --------------------------------------------------


def test_build_filter_normalises_region():
    assert "armRegionName eq 'swedencentral'" in build_filter("Sweden Central")
    assert "priceType eq 'Consumption'" in build_filter("swedencentral")


def test_load_reports_missing_file_clearly():
    with pytest.raises(PriceTableError, match="not found"):
        load("/nonexistent/prices.yaml")


# --- refresh ------------------------------------------------------------------


def _api_items(**changes):
    """API items that match the committed table, with changes to gpt-5.4-mini global input."""
    items = []
    for meter in load(default_table_path()).meters:
        item = {
            "meterId": meter.meter_id,
            "meterName": meter.meter_name,
            "unitOfMeasure": meter.unit_of_measure,
            "retailPrice": float(meter.unit_price),
            "effectiveStartDate": f"{meter.effective_start_date}T00:00:00Z",
        }
        if meter.key == ("gpt-5.4-mini", "GlobalStandard", "input"):
            item |= changes
        items.append(item)
    return items


def test_refresh_without_price_changes_only_moves_the_date():
    text = default_table_path().read_text()
    updated, changes = refresh_text(text, _api_items(), today=date(2027, 3, 1))
    assert changes == []
    before, after = text.splitlines(), updated.splitlines()
    assert [b for a, b in zip(before, after, strict=True) if a != b] == [
        '  fetched_at: "2027-03-01"'
    ]


def test_refresh_updates_one_price_and_keeps_the_comments():
    text = default_table_path().read_text()
    items = _api_items(retailPrice=0.00005, effectiveStartDate="2027-02-01T00:00:00Z")
    updated, changes = refresh_text(text, items, today=date(2027, 3, 1))
    assert len(changes) == 2
    meter = parse(yaml.safe_load(updated)).lookup("gpt-5.4-mini", "GlobalStandard", "input")
    assert meter.unit_price == Decimal("0.00005")
    assert meter.effective_start_date == "2027-02-01"
    assert updated.count("#") == text.count("#")
    assert len(updated.splitlines()) == len(text.splitlines())


def test_refresh_stops_when_a_meter_is_gone():
    with pytest.raises(PriceTableError, match=r"has 0 prices.*nothing was changed"):
        refresh_text(default_table_path().read_text(), _api_items()[1:])


def test_refresh_stops_when_a_meter_has_two_prices():
    items = _api_items()
    items.append(items[0] | {"retailPrice": 9.0})
    with pytest.raises(PriceTableError, match="has 2 prices"):
        refresh_text(default_table_path().read_text(), items)


def test_refresh_refuses_a_price_that_would_not_load():
    with pytest.raises(PriceTableError, match="non-negative"):
        refresh_text(default_table_path().read_text(), _api_items(retailPrice=-1.0))
