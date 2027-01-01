"""Price table loading, validation, and refresh from the Azure Retail Prices API.

Every price in this project is a **hypothesis**, not a quote. A price table records
where its numbers came from and when they were fetched, so a report can always be
traced back to a source. See docs/DECISIONS.md (ADR-0005).

The table is committed to git and refreshed by an explicit, reviewable command
(`token-ledger prices refresh`) rather than fetched at report time, so chargeback
runs are reproducible and work offline.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

RETAIL_PRICES_API = "https://prices.azure.com/api/retail/prices"
RETAIL_PRICES_API_VERSION = "2023-01-01-preview"

SCHEMA_VERSION = 1

#: Token categories we price separately. Azure publishes a distinct meter for each.
TOKEN_TYPES = frozenset({"input", "cached_input", "cache_write", "output"})

#: Recognised `unitOfMeasure` strings mapped to the number of tokens they cover.
#: As of 2026-12-31 the Retail Prices API reports Azure OpenAI token meters as
#: ``"1K"`` (the word "Tokens" lives in the meter name, not the unit), while some
#: third-party Foundry models use ``"1M Tokens"``. Both forms are accepted; the
#: trailing word is optional. Anything unrecognised fails loudly rather than
#: defaulting to a multiplier and silently mispricing a report by 1000x.
_UNIT_PATTERN = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([KMB]?)\s*(?:tokens?)?\s*$", re.IGNORECASE)
_UNIT_MULTIPLIERS = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}


class PriceTableError(Exception):
    """Raised when a price table is malformed, incomplete, or missing a needed meter."""


def tokens_per_unit(unit_of_measure: str) -> int:
    """Return how many tokens one billing unit covers, e.g. ``"1M Tokens"`` -> 1000000.

    Raises:
        PriceTableError: if the unit string is not a recognised token quantity.
    """
    match = _UNIT_PATTERN.match(unit_of_measure)
    if match is None:
        raise PriceTableError(
            f"unrecognised unit_of_measure {unit_of_measure!r}; expected something like '1M Tokens'"
        )
    quantity = Decimal(match.group(1).replace(",", "."))
    multiplier = _UNIT_MULTIPLIERS[match.group(2).upper()]
    total = quantity * multiplier
    if total <= 0:
        raise PriceTableError(f"unit_of_measure {unit_of_measure!r} resolves to {total} tokens")
    return int(total)


@dataclass(frozen=True)
class Meter:
    """One priced token category for one model on one deployment type."""

    model: str
    deployment_type: str
    token_type: str
    unit_price: Decimal
    unit_of_measure: str
    meter_id: str | None = None
    meter_name: str | None = None
    effective_start_date: str | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.model, self.deployment_type, self.token_type)

    def cost_for(self, tokens: int) -> Decimal:
        """Cost of ``tokens`` tokens at this meter's rate, unrounded.

        Rounding is deliberately left to the caller: a chargeback report rounds
        once at the end, not once per row.
        """
        if tokens < 0:
            raise ValueError(f"token count must be non-negative, got {tokens}")
        return (Decimal(tokens) / Decimal(tokens_per_unit(self.unit_of_measure))) * self.unit_price


@dataclass(frozen=True)
class PriceSource:
    """Provenance for a price table: where the numbers came from and when."""

    api: str
    docs: str
    filter: str
    fetched_at: str
    currency: str
    note: str = ""

    @property
    def fetched_on(self) -> date:
        return date.fromisoformat(self.fetched_at)

    def age_in_days(self, today: date | None = None) -> int:
        return ((today or date.today()) - self.fetched_on).days


@dataclass(frozen=True)
class PriceTable:
    """A committed, provenance-carrying set of token meters."""

    schema_version: int
    source: PriceSource
    meters: tuple[Meter, ...] = field(default_factory=tuple)

    def lookup(self, model: str, deployment_type: str, token_type: str) -> Meter:
        """Find the meter for a model/deployment/token-type combination.

        Raises:
            PriceTableError: if no meter matches. Missing prices must fail loudly;
                silently costing an unknown model at zero would understate a
                chargeback report without anyone noticing.
        """
        wanted = (model, deployment_type, token_type)
        for meter in self.meters:
            if meter.key == wanted:
                return meter
        known = sorted({f"{m.model}/{m.deployment_type}" for m in self.meters})
        raise PriceTableError(
            f"no price for model={model!r} deployment_type={deployment_type!r} "
            f"token_type={token_type!r}. Known combinations: {', '.join(known) or '(none)'}. "
            "Run `token-ledger prices fetch` and update the table by hand."
        )

    def models(self) -> list[str]:
        return sorted({m.model for m in self.meters})


def _require(mapping: dict[str, Any], key: str, context: str) -> Any:
    if key not in mapping:
        raise PriceTableError(f"{context}: missing required field {key!r}")
    return mapping[key]


def parse_source(data: dict[str, Any]) -> PriceSource:
    """Validate the provenance block every price table carries."""
    raw_source = _require(data, "source", "price table")
    if not isinstance(raw_source, dict):
        raise PriceTableError("price table: 'source' must be a mapping")
    source = PriceSource(
        api=_require(raw_source, "api", "source"),
        docs=_require(raw_source, "docs", "source"),
        filter=_require(raw_source, "filter", "source"),
        fetched_at=str(_require(raw_source, "fetched_at", "source")),
        currency=_require(raw_source, "currency", "source"),
        note=raw_source.get("note", ""),
    )
    try:
        _ = source.fetched_on  # validate the date format now, not during a report
    except ValueError as exc:
        raise PriceTableError(f"source.fetched_at must be an ISO date (YYYY-MM-DD): {exc}") from exc
    return source


def parse(data: dict[str, Any]) -> PriceTable:
    """Validate a decoded price-table mapping and build a :class:`PriceTable`."""
    if not isinstance(data, dict):
        raise PriceTableError(f"price table must be a mapping, got {type(data).__name__}")

    version = _require(data, "schema_version", "price table")
    if version != SCHEMA_VERSION:
        raise PriceTableError(
            f"unsupported schema_version {version!r}; this build understands {SCHEMA_VERSION}"
        )

    source = parse_source(data)

    raw_meters = data.get("meters") or []
    if not isinstance(raw_meters, list):
        raise PriceTableError("price table: 'meters' must be a list")

    meters: list[Meter] = []
    seen: set[tuple[str, str, str]] = set()
    for index, raw in enumerate(raw_meters):
        context = f"meters[{index}]"
        if not isinstance(raw, dict):
            raise PriceTableError(f"{context}: must be a mapping")

        token_type = _require(raw, "token_type", context)
        if token_type not in TOKEN_TYPES:
            raise PriceTableError(
                f"{context}: token_type {token_type!r} is not one of {sorted(TOKEN_TYPES)}"
            )

        unit_of_measure = _require(raw, "unit_of_measure", context)
        tokens_per_unit(unit_of_measure)  # validate now, not at report time

        try:
            unit_price = Decimal(str(_require(raw, "unit_price", context)))
        except Exception as exc:
            raise PriceTableError(f"{context}: unit_price is not a number: {exc}") from exc
        if unit_price < 0:
            raise PriceTableError(f"{context}: unit_price must be non-negative, got {unit_price}")

        meter = Meter(
            model=_require(raw, "model", context),
            deployment_type=_require(raw, "deployment_type", context),
            token_type=token_type,
            unit_price=unit_price,
            unit_of_measure=unit_of_measure,
            meter_id=raw.get("meter_id") or None,
            meter_name=raw.get("meter_name") or None,
            effective_start_date=raw.get("effective_start_date") or None,
        )
        if meter.key in seen:
            raise PriceTableError(
                f"{context}: duplicate meter for {meter.key}; a combination must be priced once"
            )
        seen.add(meter.key)
        meters.append(meter)

    return PriceTable(schema_version=version, source=source, meters=tuple(meters))


def load(path: str | Path) -> PriceTable:
    """Load and validate a price table from a YAML file."""
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PriceTableError(f"price table not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise PriceTableError(f"price table {path} is not valid YAML: {exc}") from exc
    try:
        return parse(raw)
    except PriceTableError as exc:
        raise PriceTableError(f"{path}: {exc}") from exc


DEFAULT_TABLE_NAME = "foundry-models.yaml"


def repository_file(relative: str, hint: str = "") -> Path:
    """Locate a file committed to the repository, such as a price table or a query.

    These files live in the repository, not inside the installed package: they are
    meant to be reviewed as diffs. That makes this a repo-relative lookup, which
    works when running from a checkout or an editable install, and does not when the
    package is installed as a plain wheel. Both candidate locations are tried and the
    failure names them, so the fix is obvious rather than mysterious.
    """
    candidates = [Path(__file__).resolve().parents[2] / relative, Path.cwd() / relative]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    searched = "\n  ".join(str(c) for c in candidates)
    raise PriceTableError(
        f"could not find {relative}. Searched:\n  {searched}\nRun from a repository checkout{hint}."
    )


def default_table_path(name: str = DEFAULT_TABLE_NAME) -> Path:
    """Locate a committed table, by default the Foundry model price table."""
    return repository_file(f"prices/{name}", hint=", or pass --table with an explicit path")


def build_filter(region: str, service_name: str = "Foundry Models") -> str:
    """Build the OData ``$filter`` for consumption meters in one region.

    ``armRegionName`` must be lowercase with no spaces, e.g. ``swedencentral``.
    Filter values are case-sensitive on api-version 2023-01-01-preview and later.
    """
    region = region.lower().replace(" ", "")
    return (
        f"serviceName eq '{service_name}' "
        f"and armRegionName eq '{region}' "
        f"and priceType eq 'Consumption'"
    )


def fetch_retail_prices(
    odata_filter: str,
    currency: str = "USD",
    *,
    timeout: float = 30.0,
    max_pages: int = 50,
) -> list[dict[str, Any]]:
    """Fetch price items from the public Azure Retail Prices API.

    The API needs no authentication, returns at most 1000 items per page, and
    paginates via ``NextPageLink``. Nothing identifying the caller is sent.
    """
    import httpx  # imported lazily so offline commands never need the dependency loaded

    params = {
        "api-version": RETAIL_PRICES_API_VERSION,
        "$filter": odata_filter,
        "currencyCode": currency,
    }
    items: list[dict[str, Any]] = []
    url: str | None = RETAIL_PRICES_API

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        pages = 0
        while url and pages < max_pages:
            response = client.get(url, params=params if pages == 0 else None)
            response.raise_for_status()
            payload = response.json()
            items.extend(payload.get("Items", []))
            url = payload.get("NextPageLink") or None
            pages += 1

    return items


def start_date(item: dict[str, Any]) -> str:
    """The day an API price took effect, as YYYY-MM-DD."""
    return date.fromisoformat(str(item["effectiveStartDate"])[:10]).isoformat()


def rewrite_blocks(
    text: str,
    list_key: str,
    first_key: str,
    wanted_for: Callable[[dict[str, Any]], tuple[str, dict[str, Any]]],
    today: date | None = None,
) -> tuple[str, list[str]]:
    """Rewrite changed fields in the entries of ``list_key``, leaving every other line alone.

    Entries must start with ``  - <first_key>:``, or they would be skipped and keep an old price
    under a new date; that raises instead. ``wanted_for`` gets a decoded entry and returns its
    label and the field values it should have. ``source.fetched_at`` is set to today.
    """
    changes: list[str] = []
    blocks = re.split(rf"(?m)^(?=  - {first_key}:)", text)
    entries = yaml.safe_load(text)[list_key]
    if len(blocks) - 1 != len(entries):
        raise PriceTableError(
            f"every entry in {list_key!r} must start with '  - {first_key}:' to be refreshed; "
            "nothing was changed"
        )
    for index, block in enumerate(blocks[1:], start=1):
        raw = yaml.safe_load(block)[0]
        try:
            label, wanted = wanted_for(raw)
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise PriceTableError(
                f"unexpected API data for meter {raw.get('meter_id')}: {exc!r}; nothing was changed"
            ) from exc
        for field_name, new in wanted.items():
            old = raw.get(field_name)
            if (Decimal(str(old)) if isinstance(new, Decimal) else str(old)) == new:
                continue
            shown = format(new, "f") if isinstance(new, Decimal) else json.dumps(new)
            block, count = re.subn(
                rf"(?m)^(    {field_name}: ).*$", lambda m, v=shown: m.group(1) + v, block
            )
            if count != 1:
                raise PriceTableError(f"{label}: cannot find one {field_name} line to update")
            changes.append(f"{label} {field_name}: {old} -> {shown}")
        blocks[index] = block

    stamp = (today or date.today()).isoformat()
    updated, count = re.subn(
        r"(?m)^(  fetched_at: ).*$", lambda m: f'{m.group(1)}"{stamp}"', "".join(blocks)
    )
    if count != 1:
        raise PriceTableError("cannot find one source.fetched_at line to update")
    return updated, changes


def refresh_text(
    text: str, items: list[dict[str, Any]], today: date | None = None
) -> tuple[str, list[str]]:
    """Update a price table's text from API items, matching on the reviewed meter IDs.

    The mapping from meter to model stays a human decision: this only updates meters that
    are already in the table. Lines that do not change are left alone, comments included,
    so the result reviews as a small diff. Returns the new text and a list of changes.

    Raises:
        PriceTableError: if a meter is missing from the API or has more than one price.
    """
    by_id: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_id.setdefault(str(item.get("meterId")), []).append(item)

    def wanted(raw: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        label = f"{raw['model']}/{raw['deployment_type']}/{raw['token_type']}"
        found = by_id.get(str(raw.get("meter_id")), [])
        offers = {(i["meterName"], i["unitOfMeasure"], str(i["retailPrice"])) for i in found}
        if len(offers) != 1:
            raise PriceTableError(
                f"{label}: meter {raw.get('meter_id')} has {len(offers)} prices in the API, "
                "expected 1. Review it with `token-ledger prices fetch`; nothing was changed."
            )
        latest = max(found, key=lambda i: str(i["effectiveStartDate"]))
        return label, {
            "meter_name": latest["meterName"],
            "unit_of_measure": latest["unitOfMeasure"],
            "unit_price": Decimal(str(latest["retailPrice"])),
            "effective_start_date": start_date(latest),
        }

    updated, changes = rewrite_blocks(text, "meters", "model", wanted, today)
    parse(yaml.safe_load(updated))  # never hand back a table that will not load
    return updated, changes
