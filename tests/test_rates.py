"""Offline tests for the PTU list rates."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest
import yaml

from token_ledger import cli, rates
from token_ledger.prices import PriceTableError, default_table_path, load

PATH = default_table_path(rates.RATE_TABLE_NAME)


#: Written out, not read from the code under test: this is what the API really returns.
API_TERMS = {
    "hourly": {"type": "Consumption"},
    "1-month": {"type": "Reservation", "reservationTerm": "1 Month"},
    "1-year": {"type": "Reservation", "reservationTerm": "1 Year"},
}


def _api_items(**changes):
    """API items that match the committed rates, with changes to the global 1-month price."""
    items = []
    for rate in rates.load().rates:
        item = {
            "meterId": rate.meter_id,
            "unitOfMeasure": "1/Hour",
            "retailPrice": float(rate.price),
            "effectiveStartDate": f"{rate.effective_start_date}T00:00:00Z",
        } | API_TERMS[rate.term]
        if (rate.deployment, rate.term) == ("global", "1-month"):
            item |= changes
        items.append(item)
    return items


def _token_items():
    return [
        {
            "meterId": m.meter_id,
            "meterName": m.meter_name,
            "unitOfMeasure": m.unit_of_measure,
            "retailPrice": 99.0,
            "effectiveStartDate": "2027-02-01T00:00:00Z",
        }
        for m in load(default_table_path()).meters
    ]


@pytest.mark.parametrize(
    ("term", "price", "hourly"),
    [("hourly", "1.00", "1"), ("1-month", "260", "0.3562"), ("1-year", "2652", "0.3027")],
)
def test_hourly_rate_divides_the_term_price(term, price, hourly):
    assert rates.PtuRate("global", term, Decimal(price), "id", "").hourly == Decimal(hourly)


def test_costs_page_shows_the_committed_rates():
    """docs/COSTS.md repeats the rates for people; it must not drift from the table."""
    page = (PATH.parents[1] / "docs/COSTS.md").read_text()
    table = rates.load()
    prices = {(r.deployment, r.term): r for r in table.rates}
    for label, name in (("Global", "global"), ("Data Zone", "data-zone"), ("Regional", "regional")):
        month, year = prices[name, "1-month"], prices[name, "1-year"]
        row = (
            f"| {label} | {prices[name, 'hourly'].price:.2f} "
            f"| {month.price:,} ({month.hourly}/hour) | {year.price:,} ({year.hourly}/hour) |"
        )
        assert row in page
    assert f"reservations (accessed {table.source.fetched_at})" in re.sub(r"\s+", " ", page)


def test_refresh_without_changes_only_moves_the_date():
    text = PATH.read_text()
    updated, changes = rates.refresh_text(text, _api_items(), today=date(2027, 3, 1))
    assert changes == []
    pairs = zip(text.splitlines(), updated.splitlines(), strict=True)
    assert [b for a, b in pairs if a != b] == ['  fetched_at: "2027-03-01"']


def test_refresh_changes_only_the_matching_term():
    """All three terms share one meter ID, so matching on the ID alone would mix them up."""
    items = _api_items(retailPrice=300.0, effectiveStartDate="2027-02-01T00:00:00Z")
    updated, changes = rates.refresh_text(PATH.read_text(), items)
    assert len(changes) == 2
    before = {(r.deployment, r.term): r for r in rates.load().rates}
    after = {(r.deployment, r.term): r for r in rates.parse(yaml.safe_load(updated)).rates}
    changed = after.pop(("global", "1-month"))
    assert (changed.price, changed.effective_start_date) == (300, "2027-02-01")
    del before["global", "1-month"]
    assert after == before


def test_refresh_keeps_the_latest_date_when_a_price_is_listed_twice():
    later = _api_items(effectiveStartDate="2027-02-01T00:00:00Z")[1]
    updated, _ = rates.refresh_text(PATH.read_text(), [later, *_api_items()])
    assert rates.parse(yaml.safe_load(updated)).rates[1].effective_start_date == "2027-02-01"


@pytest.mark.parametrize(
    "items",
    [
        [],
        [*_api_items(), _api_items(retailPrice=9.0)[1]],
        _api_items(reservationTerm="3 Years"),
        _api_items(unitOfMeasure="100/Hour"),
        _api_items(retailPrice=None),
        _api_items(effectiveStartDate=None),
        [{k: v for k, v in i.items() if k != "retailPrice"} for i in _api_items()],
    ],
)
def test_refresh_stops_when_a_rate_is_missing_ambiguous_or_malformed(items):
    with pytest.raises(PriceTableError, match="nothing was changed"):
        rates.refresh_text(PATH.read_text(), items)


def test_refresh_stops_rather_than_skip_an_entry_it_cannot_find():
    """Valid YAML in another key order would keep an old price under a new date."""
    text = PATH.read_text().replace(
        "  - deployment: global\n    term: 1-month", "  - term: 1-month\n    deployment: global"
    )
    rates.parse(yaml.safe_load(text))
    with pytest.raises(PriceTableError, match="must start with"):
        rates.refresh_text(text, _api_items(retailPrice=300.0))


@pytest.mark.parametrize(
    "change",
    [
        {"price": 0},
        {"price": "cheap"},
        {"price": float("nan")},
        {"meter_id": ""},
        {"term": "3-year"},
        {"deployment": "data-zone"},  # leaves global without an hourly rate
        {"deployment": ["global"]},
    ],
)
def test_rejects_a_malformed_table(change):
    data = yaml.safe_load(PATH.read_text())
    data["rates"][0].update(change)
    with pytest.raises(PriceTableError):
        rates.parse(data)


def test_rejects_rates_that_are_not_a_list_or_repeat():
    data = yaml.safe_load(PATH.read_text())
    with pytest.raises(PriceTableError, match="must be a list"):
        rates.parse(data | {"rates": 5})
    with pytest.raises(PriceTableError, match="duplicate"):
        rates.parse(data | {"rates": [*data["rates"], data["rates"][0]]})


@pytest.fixture
def tables(tmp_path, monkeypatch):
    """Copies of both tables that the CLI can refresh, and a fake API."""
    for name in ("foundry-models.yaml", rates.RATE_TABLE_NAME):
        (tmp_path / name).write_text(default_table_path(name).read_text())
    monkeypatch.setattr(
        cli, "default_table_path", lambda name="foundry-models.yaml": tmp_path / name
    )
    monkeypatch.setattr(
        cli, "fetch_retail_prices", lambda *a, **k: _token_items() + _api_items(retailPrice=300.0)
    )
    return tmp_path


def test_cli_refresh_writes_both_tables(tables):
    assert cli.main(["prices", "refresh"]) == 0
    assert load(tables / "foundry-models.yaml").meters[0].unit_price == 99
    assert rates.load(tables / rates.RATE_TABLE_NAME).rates[1].price == 300


def test_cli_refresh_of_one_table_leaves_the_rates_alone(tables):
    before = (tables / rates.RATE_TABLE_NAME).read_text()
    assert cli.main(["prices", "refresh", "--table", str(tables / "foundry-models.yaml")]) == 0
    assert (tables / rates.RATE_TABLE_NAME).read_text() == before


def test_cli_refresh_writes_nothing_if_one_table_fails(tables, monkeypatch):
    """A half-refreshed pair of tables would carry two dates that look deliberate."""
    before = {p.name: p.read_text() for p in tables.iterdir()}
    monkeypatch.setattr(cli, "fetch_retail_prices", lambda *a, **k: _token_items())
    assert cli.main(["prices", "refresh"]) == 2
    assert {p.name: p.read_text() for p in tables.iterdir()} == before


def test_cli_shows_and_validates_the_rates(capsys):
    assert cli.main(["prices", "show"]) == 0
    assert f"{rates.load().rates[1].hourly} / PTU / hour" in capsys.readouterr().out
    assert cli.main(["prices", "validate"]) == 0
    assert "OK: PTU rates (9" in capsys.readouterr().out
