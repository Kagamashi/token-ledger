"""Command-line entry point for token-ledger.

Built on argparse so the offline commands (`prices show`, `prices validate`) need
no third-party CLI dependency and keep working in CI without network access.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import __version__, rates
from .breakeven import DEPLOYMENT_TYPES, BreakevenError, calculate, load_ptu_table, render
from .chargeback import ChargebackError, chargeback
from .chargeback import render as render_chargeback
from .prices import (
    PriceTableError,
    build_filter,
    default_table_path,
    fetch_retail_prices,
    load,
    refresh_text,
)

WORKSPACE_ID_VARIABLE = "TOKEN_LEDGER_WORKSPACE_ID"


def _add_prices_parser(subparsers: argparse._SubParsersAction) -> None:
    prices = subparsers.add_parser(
        "prices",
        help="inspect, validate and refresh the committed price tables",
        description="Price tables are committed to git so reports are reproducible.",
    )
    actions = prices.add_subparsers(dest="action", required=True)

    show = actions.add_parser("show", help="print the committed price table")
    show.add_argument("--table", default=None, help="path to a price table YAML")
    show.set_defaults(func=cmd_prices_show)

    validate = actions.add_parser(
        "validate", help="validate a price table and exit non-zero on error"
    )
    validate.add_argument("--table", default=None, help="path to a price table YAML")
    validate.set_defaults(func=cmd_prices_validate)

    fetch = actions.add_parser(
        "fetch",
        help="fetch current meters from the Azure Retail Prices API (network)",
        description=(
            "Prints matching meters as JSON for review. Mapping a meter name to a "
            "model/deployment/token-type is a human decision: Azure's meter naming is "
            "irregular and an automatic guess would silently misprice a report."
        ),
    )
    fetch.add_argument("--region", required=True, help="ARM region name, e.g. swedencentral")
    fetch.add_argument("--currency", default="USD", help="ISO currency code (default: USD)")
    fetch.add_argument("--contains", default=None, help="only show meters whose name contains this")
    fetch.set_defaults(func=cmd_prices_fetch)

    refresh = actions.add_parser(
        "refresh",
        help="update the committed price table from the API (network)",
        description=(
            "Updates the token meters and PTU rates already in the tables, matched by meter ID, "
            "using the region filter and currency each table records. Nothing is written if "
            "any price is missing. Review the result with `git diff`."
        ),
    )
    refresh.add_argument(
        "--table", default=None, help="refresh only this token price table, not the PTU rates"
    )
    refresh.set_defaults(func=cmd_prices_refresh)


def cmd_prices_show(args: argparse.Namespace) -> int:
    table = load(args.table or default_table_path())
    age = table.source.age_in_days()
    print(f"source:    {table.source.api}")
    print(f"filter:    {table.source.filter}")
    print(f"currency:  {table.source.currency}")
    print(f"fetched:   {table.source.fetched_at} ({age} days ago)")
    if age > 90:
        print("warning:   price data is over 90 days old; run `token-ledger prices refresh`")
    print()
    width = max((len(m.model) for m in table.meters), default=5)
    for meter in table.meters:
        print(
            f"  {meter.model:<{width}}  {meter.deployment_type:<16} "
            f"{meter.token_type:<13} {meter.unit_price} / {meter.unit_of_measure}"
        )
    print(f"\n{len(table.meters)} meters across {len(table.models())} models.")
    if not args.table:
        rate_table = rates.load()
        currency = rate_table.source.currency
        print(f"\nPTU list rates in {currency}, fetched {rate_table.source.fetched_at}:")
        for rate in rate_table.rates:
            note = "" if rate.term == "hourly" else f"  ({rate.price:,} for the whole term)"
            print(f"  {rate.deployment:<10} {rate.term:<8} {rate.hourly} / PTU / hour{note}")
        if rate_table.source.age_in_days() > 90:
            print("warning:   PTU rates are over 90 days old; run `token-ledger prices refresh`")
    print("\nAll prices are hypotheses, not quotes. See the file headers.")
    return 0


def cmd_prices_validate(args: argparse.Namespace) -> int:
    path = args.table or default_table_path()
    table = load(path)
    print(f"OK: {path} ({len(table.meters)} meters, fetched {table.source.fetched_at})")
    if not args.table:
        rate_table = rates.load()
        print(f"OK: PTU rates ({len(rate_table.rates)}, fetched {rate_table.source.fetched_at})")
    return 0


def cmd_prices_fetch(args: argparse.Namespace) -> int:
    odata = build_filter(args.region)
    items = fetch_retail_prices(odata, currency=args.currency)
    if args.contains:
        needle = args.contains.lower()
        items = [i for i in items if needle in str(i.get("meterName", "")).lower()]
    trimmed = [
        {
            "meterName": i.get("meterName"),
            "meterId": i.get("meterId"),
            "unitOfMeasure": i.get("unitOfMeasure"),
            "retailPrice": i.get("retailPrice"),
            "armRegionName": i.get("armRegionName"),
            "effectiveStartDate": i.get("effectiveStartDate"),
        }
        for i in items
    ]
    trimmed.sort(key=lambda i: str(i["meterName"]))
    json.dump(trimmed, sys.stdout, indent=2)
    sys.stdout.write("\n")
    print(f"{len(trimmed)} meters from {args.region} in {args.currency}.", file=sys.stderr)
    return 0


def cmd_prices_refresh(args: argparse.Namespace) -> int:
    path = Path(args.table) if args.table else default_table_path()
    tables = [(path, load(path).source, refresh_text)]
    if not args.table:
        rate_path = default_table_path(rates.RATE_TABLE_NAME)
        tables.append((rate_path, rates.load(rate_path).source, rates.refresh_text))

    results = []
    for table_path, source, refresh in tables:
        items = fetch_retail_prices(source.filter, currency=source.currency)
        results.append((table_path, *refresh(table_path.read_text(encoding="utf-8"), items)))
    for table_path, updated, changes in results:  # only once every table refreshed cleanly
        table_path.write_text(updated, encoding="utf-8")
        for change in changes:
            print(f"  {change}")
        print(f"{len(changes)} changes written to {table_path}. Review them with `git diff`.")
    return 0


def cmd_chargeback(args: argparse.Namespace) -> int:
    workspace_id = args.workspace_id or os.environ.get(WORKSPACE_ID_VARIABLE)
    if not workspace_id:
        raise ChargebackError(
            f"no Log Analytics workspace: pass --workspace-id or set {WORKSPACE_ID_VARIABLE}"
        )
    report, paths = chargeback(
        month=args.month,
        out=args.out,
        table=load(args.table or default_table_path()),
        workspace_id=workspace_id,
        deployment_type=args.deployment_type,
    )
    print(render_chargeback(report))
    print()
    for path in paths:
        print(f"wrote {path}")
    return 0


def _decimal(text: str) -> Decimal:
    """argparse type for money and ratios: binary floats would distort exact boundaries."""
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from exc


def cmd_breakeven(args: argparse.Namespace) -> int:
    result = calculate(
        ptu_table=load_ptu_table(),
        price_table=load(args.table or default_table_path()),
        model=args.model,
        rpm=args.rpm,
        average_rpm=args.average_rpm,
        prompt_tokens=args.prompt_tokens,
        response_tokens=args.response_tokens,
        cache_rate=args.cache_rate,
        ptu_hourly_rate=args.ptu_hourly_rate,
        deployment=args.deployment,
    )
    print(render(result))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="token-ledger",
        description="Token metering, limits and chargeback for LLMs on Azure.",
        epilog="Every price this tool reports is a hypothesis with a recorded source and date.",
    )
    parser.add_argument("--version", action="version", version=f"token-ledger {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    _add_prices_parser(subparsers)

    # M3
    report = subparsers.add_parser(
        "chargeback", help="monthly per-team cost report from Log Analytics (M3)"
    )
    report.add_argument("--month", required=True, help="billing month as YYYY-MM")
    report.add_argument("--out", default="./out", help="output directory for CSVs")
    report.add_argument("--table", default=None, help="path to a price table YAML")
    report.add_argument(
        "--workspace-id",
        default=None,
        help=f"Log Analytics workspace ID (default: ${WORKSPACE_ID_VARIABLE})",
    )
    report.add_argument(
        "--deployment-type",
        default="GlobalStandard",
        help="how the models are deployed; the logs do not say (default: GlobalStandard)",
    )
    report.set_defaults(func=cmd_chargeback)

    # M4
    breakeven = subparsers.add_parser(
        "breakeven", help="PTU vs pay-as-you-go break-even calculator (M4)"
    )
    breakeven.add_argument("--model", required=True, help="model name, e.g. gpt-5.4-mini")
    breakeven.add_argument("--rpm", type=int, required=True, help="peak requests per minute")
    breakeven.add_argument(
        "--average-rpm",
        type=int,
        default=None,
        help="average requests per minute over the month (default: the peak, all month)",
    )
    breakeven.add_argument("--prompt-tokens", type=int, required=True, help="avg prompt size")
    breakeven.add_argument("--response-tokens", type=int, required=True, help="avg response size")
    breakeven.add_argument(
        "--cache-rate", type=_decimal, default=Decimal(0), help="0.0-1.0 (default: 0)"
    )
    breakeven.add_argument(
        "--ptu-hourly-rate",
        type=_decimal,
        required=True,
        help="your $/PTU/hour hypothesis; `token-ledger prices show` prints public list rates",
    )
    breakeven.add_argument(
        "--deployment",
        choices=sorted(DEPLOYMENT_TYPES),
        default="global",
        help="provisioned deployment type (default: global)",
    )
    breakeven.add_argument("--table", default=None, help="path to a price table YAML")
    breakeven.set_defaults(func=cmd_breakeven)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (PriceTableError, BreakevenError, ChargebackError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
