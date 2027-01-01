"""List prices of provisioned throughput, per deployment type and billing term.

These are starting points for `--ptu-hourly-rate`, never defaults: hourly and reservation
rates differ by three to six times, so the choice has to be the user's (ADR-0012, ADR-0015).
Every price is a hypothesis, not a quote.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from .breakeven import DEPLOYMENT_TYPES, HOURS_PER_MONTH
from .prices import (
    PriceSource,
    PriceTableError,
    default_table_path,
    parse_source,
    rewrite_blocks,
    start_date,
)

RATE_TABLE_NAME = "ptu-rates.yaml"

#: Term name -> hours it covers. A reservation's price is for the whole term.
TERM_HOURS = {"hourly": 1, "1-month": HOURS_PER_MONTH, "1-year": HOURS_PER_MONTH * 12}

#: Term name -> (`type`, `reservationTerm`) as the Retail Prices API reports them.
_API_TERMS = {
    "hourly": ("Consumption", None),
    "1-month": ("Reservation", "1 Month"),
    "1-year": ("Reservation", "1 Year"),
}


@dataclass(frozen=True)
class PtuRate:
    deployment: str
    term: str
    price: Decimal
    meter_id: str
    effective_start_date: str

    @property
    def hourly(self) -> Decimal:
        """$/PTU/hour, rounded to four places: the form `--ptu-hourly-rate` takes."""
        rate = self.price / TERM_HOURS[self.term]
        return rate.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RateTable:
    source: PriceSource
    rates: tuple[PtuRate, ...]


def parse(data: Any) -> RateTable:
    """Validate a decoded rate table. Every deployment type needs every term."""
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise PriceTableError("PTU rate table must be a mapping with schema_version 1")
    source = parse_source(data)
    rates: dict[tuple[str, str], PtuRate] = {}
    if not isinstance(data.get("rates"), list):
        raise PriceTableError("PTU rate table: 'rates' must be a list")
    for index, raw in enumerate(data["rates"]):
        context = f"rates[{index}]"
        if not isinstance(raw, dict):
            raise PriceTableError(f"{context}: must be a mapping")
        key = (str(raw.get("deployment")), str(raw.get("term")))
        if key[0] not in DEPLOYMENT_TYPES or key[1] not in TERM_HOURS or key in rates:
            raise PriceTableError(f"{context}: unknown or duplicate deployment and term {key}")
        try:
            price = Decimal(str(raw.get("price")))
        except InvalidOperation as exc:
            raise PriceTableError(f"{context}: price is not a number") from exc
        if not (price.is_finite() and price > 0) or not raw.get("meter_id"):
            raise PriceTableError(f"{context}: needs a meter_id and a price above zero")
        rates[key] = PtuRate(
            deployment=key[0],
            term=key[1],
            price=price,
            meter_id=raw["meter_id"],
            effective_start_date=str(raw.get("effective_start_date", "")),
        )
    missing = [(d, t) for d in DEPLOYMENT_TYPES for t in TERM_HOURS if (d, t) not in rates]
    if missing:
        raise PriceTableError(f"PTU rate table has no price for {missing}")
    return RateTable(source=source, rates=tuple(rates.values()))


def load(path: str | Path | None = None) -> RateTable:
    path = Path(path) if path else default_table_path(RATE_TABLE_NAME)
    try:
        return parse(yaml.safe_load(path.read_text(encoding="utf-8")))
    except FileNotFoundError as exc:
        raise PriceTableError(f"PTU rate table not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise PriceTableError(f"PTU rate table {path} is not valid YAML: {exc}") from exc
    except PriceTableError as exc:
        raise PriceTableError(f"{path}: {exc}") from exc


def refresh_text(
    text: str, items: list[dict[str, Any]], today: date | None = None
) -> tuple[str, list[str]]:
    """Update the rate table's text from API items, matched by meter ID and term."""

    def wanted(raw: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        label = f"{raw['deployment']}/{raw['term']}"
        found = [
            item
            for item in items
            if item.get("meterId") == raw["meter_id"]
            and (item.get("type"), item.get("reservationTerm")) == _API_TERMS[raw["term"]]
        ]
        offers = {(str(i["retailPrice"]), i["unitOfMeasure"]) for i in found}
        if len(offers) != 1 or found[0]["unitOfMeasure"] != "1/Hour":
            raise PriceTableError(
                f"{label}: meter {raw['meter_id']} should have one price per '1/Hour' in the "
                f"API, found {sorted(offers)}; nothing was changed."
            )
        latest = max(found, key=lambda i: str(i["effectiveStartDate"]))
        return label, {
            "price": Decimal(str(latest["retailPrice"])),
            "effective_start_date": start_date(latest),
        }

    updated, changes = rewrite_blocks(text, "rates", "deployment", wanted, today)
    parse(yaml.safe_load(updated))
    return updated, changes
