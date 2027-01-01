"""M3 — monthly per-team chargeback report.

Runs `queries/chargeback-monthly.kql` against Log Analytics, multiplies the token counts by
the committed price table, and writes one CSV per team plus a roll-up. Log Analytics is the
billing source of truth; custom metrics silently lose data past a cap (ADR-0003).

Two rules shape the code. Anything that would quietly understate a bill stops the run: an
unpriced model, a partial query result, an empty month. And money is never rounded until it
is shown, so the detail always adds up to the total.

The logs do not separate cached input, so all input is charged at the full rate and the
report is an upper bound (ADR-0013, ADR-0014).
"""

from __future__ import annotations

import csv
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from .prices import Meter, PriceTable, repository_file

QUERY_FILE = "queries/chargeback-monthly.kql"
STALE_AFTER_DAYS = 90
MILLION = 1_000_000
COST_BASIS = "upper bound: list prices, cached input charged at the full input rate"

DETAIL_COLUMNS = (
    "team",
    "app",
    "model",
    "deployment",
    "deployment_type",
    "calls",
    "calls_without_tokens",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "input_price_per_1m",
    "output_price_per_1m",
    "currency",
    "cost",
    "cost_basis",
    "price_fetched_at",
)
ROLLUP_COLUMNS = (
    "team",
    "calls",
    "calls_without_tokens",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "currency",
    "cost",
    "cost_basis",
    "price_fetched_at",
)


class ChargebackError(Exception):
    """Raised when a report would be wrong or incomplete."""


@dataclass(frozen=True)
class Month:
    """One billing month in UTC. ``end`` is exclusive."""

    start: date
    end: date

    @classmethod
    def parse(cls, text: str) -> Month:
        match = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", text)
        if not match or int(match.group(1)) < 2000:
            raise ChargebackError(f"--month must look like 2027-01, got {text!r}")
        year, month = int(match.group(1)), int(match.group(2))
        return cls(date(year, month, 1), date(year + month // 12, month % 12 + 1, 1))

    def __str__(self) -> str:
        return f"{self.start:%Y-%m}"


@dataclass(frozen=True)
class Usage:
    """One row of the chargeback query."""

    team: str
    app: str
    model: str
    deployment: str
    calls: int
    calls_without_tokens: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class Line:
    """Usage with its prices applied. ``cost`` is exact, never rounded."""

    usage: Usage
    input_meter: Meter | None
    output_meter: Meter | None
    cost: Decimal


@dataclass(frozen=True)
class Report:
    month: Month
    lines: tuple[Line, ...]
    deployment_type: str
    currency: str
    prices_fetched_at: str
    warnings: tuple[str, ...]

    @property
    def total(self) -> Decimal:
        return sum((line.cost for line in self.lines), Decimal(0))

    def by_team(self) -> dict[str, list[Line]]:
        teams: dict[str, list[Line]] = {}
        for line in self.lines:
            teams.setdefault(line.usage.team, []).append(line)
        return dict(sorted(teams.items()))


def build_query(month: Month) -> str:
    """The committed query file, unchanged, with the period defined in front of it."""
    text = repository_file(QUERY_FILE).read_text(encoding="utf-8")
    return f"let _from = datetime({month.start}); let _to = datetime({month.end});\n{text}"


_COLUMNS = {
    "Team": "team",
    "App": "app",
    "Model": "model",
    "Deployment": "deployment",
    "Calls": "calls",
    "CallsWithoutTokens": "calls_without_tokens",
    "PromptTokens": "prompt_tokens",
    "CompletionTokens": "completion_tokens",
    "TotalTokens": "total_tokens",
}


def parse_rows(rows: Iterable[Mapping[str, Any]]) -> list[Usage]:
    """Validate query rows. A missing column or count is an error, never a zero."""
    usage = []
    for index, row in enumerate(rows):
        values: dict[str, Any] = {}
        for column, field in _COLUMNS.items():
            value = row.get(column)
            if field in ("team", "app", "model", "deployment"):
                if not isinstance(value, str) or not value:
                    raise ChargebackError(f"query row {index}: {column} is missing")
            elif not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ChargebackError(f"query row {index}: {column} is not a count: {value!r}")
            values[field] = value
        usage.append(Usage(**values))
    return usage


def fetch_usage(workspace_id: str, query: str) -> list[Usage]:
    """Run the query against a Log Analytics workspace. Read-only."""
    try:
        from azure.core.exceptions import AzureError
        from azure.identity import DefaultAzureCredential
        from azure.monitor.query import LogsQueryClient, LogsQueryResult
    except ImportError as exc:
        raise ChargebackError(
            "the Azure packages are not installed; run `uv sync --all-extras`"
        ) from exc

    try:
        with DefaultAzureCredential() as credential, LogsQueryClient(credential) as client:
            # No timespan: the query filters on _from and _to itself, and reads gateway
            # rows from an hour either side.
            response = client.query_workspace(workspace_id, query, timespan=None)
    except AzureError as exc:
        reason = str(exc).strip().splitlines()
        raise ChargebackError(
            f"Log Analytics query failed: {reason[0] if reason else type(exc).__name__}"
        ) from exc

    if not isinstance(response, LogsQueryResult):
        raise ChargebackError(
            "Log Analytics returned only part of the result, so the bill would be too low: "
            f"{response.partial_error}"
        )
    if len(response.tables) != 1:
        raise ChargebackError(f"expected one result table, got {len(response.tables)}")
    table = response.tables[0]
    return parse_rows(dict(zip(table.columns, row, strict=True)) for row in table.rows)


def price_model_name(logged: str) -> str:
    """Drop a version date: the API may report `gpt-5.4-mini-2026-03-17`."""
    return re.sub(r"-\d{4}-\d{2}-\d{2}$", "", logged)


def build_report(
    usage: Iterable[Usage],
    *,
    month: Month,
    table: PriceTable,
    deployment_type: str = "GlobalStandard",
    today: date | None = None,
) -> Report:
    """Price the usage. Raises PriceTableError for any model the table does not price."""
    today = today or datetime.now(UTC).date()
    if month.start > today:
        raise ChargebackError(f"{month} has not started yet")
    usage = list(usage)
    if not usage:
        raise ChargebackError(
            f"no usage found for {month}. Check the workspace, and that the month is within "
            "its log retention."
        )

    lines = []
    for row in usage:
        if row.total_tokens == row.prompt_tokens == row.completion_tokens == 0:
            # Calls that logged no tokens have nothing to price, and may have no model name.
            lines.append(Line(row, None, None, Decimal(0)))
            continue
        model = price_model_name(row.model)
        input_meter = table.lookup(model, deployment_type, "input")
        output_meter = table.lookup(model, deployment_type, "output")
        cost = input_meter.cost_for(row.prompt_tokens) + output_meter.cost_for(
            row.completion_tokens
        )
        lines.append(Line(row, input_meter, output_meter, cost))

    return Report(
        month=month,
        lines=tuple(lines),
        deployment_type=deployment_type,
        currency=table.source.currency,
        prices_fetched_at=table.source.fetched_at,
        warnings=tuple(_warnings(lines, month, table, today)),
    )


def _warnings(lines: list[Line], month: Month, table: PriceTable, today: date) -> Iterable[str]:
    if month.end > today:
        yield f"{month} is not over yet, so this report is partial."
    age = table.source.age_in_days(today)
    if age > STALE_AFTER_DAYS:
        yield f"prices are {age} days old; run `token-ledger prices refresh`."
    meters = {m for line in lines for m in (line.input_meter, line.output_meter) if m}
    for meter in sorted(meters, key=lambda m: m.key):
        if meter.effective_start_date and date.fromisoformat(meter.effective_start_date) > (
            month.start
        ):
            yield (
                f"the {meter.model} {meter.token_type} price took effect on "
                f"{meter.effective_start_date}, after {month} began."
            )
    uncounted = sum(line.usage.calls_without_tokens for line in lines)
    if uncounted:
        yield f"{uncounted:,} calls logged no token counts, so their usage is not billed here."
    unattributed = sum(
        (line.cost for line in lines if line.usage.team == "unattributed"), Decimal(0)
    )
    if unattributed:
        yield f"{unattributed:,.4f} {table.source.currency} could not be matched to a team."
    if any(
        line.usage.total_tokens != line.usage.prompt_tokens + line.usage.completion_tokens
        for line in lines
    ):
        yield "some rows have a total that is not prompt + completion tokens; cost uses the two."


def _spreadsheet_safe(text: str) -> str:
    """Stop a spreadsheet from running a caller-supplied name, such as x-app-id, as a formula."""
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else text


def _plain(value: Decimal) -> str:
    """Exact decimal without an exponent or trailing zeros."""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _detail_row(line: Line, report: Report) -> dict[str, Any]:
    u = line.usage
    return {
        "team": _spreadsheet_safe(u.team),
        "app": _spreadsheet_safe(u.app),
        "model": _spreadsheet_safe(u.model),
        "deployment": _spreadsheet_safe(u.deployment),
        "deployment_type": report.deployment_type,
        "calls": u.calls,
        "calls_without_tokens": u.calls_without_tokens,
        "prompt_tokens": u.prompt_tokens,
        "completion_tokens": u.completion_tokens,
        "total_tokens": u.total_tokens,
        "input_price_per_1m": _plain(line.input_meter.cost_for(MILLION))
        if line.input_meter
        else "",
        "output_price_per_1m": _plain(line.output_meter.cost_for(MILLION))
        if line.output_meter
        else "",
        "currency": report.currency,
        "cost": _plain(line.cost),
        "cost_basis": COST_BASIS,
        "price_fetched_at": report.prices_fetched_at,
    }


def _rollup_row(team: str, lines: list[Line], report: Report) -> dict[str, Any]:
    counts = (
        "calls",
        "calls_without_tokens",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
    )
    return {
        "team": _spreadsheet_safe(team),
        **{name: sum(getattr(line.usage, name) for line in lines) for name in counts},
        "currency": report.currency,
        "cost": _plain(sum((line.cost for line in lines), Decimal(0))),
        "cost_basis": COST_BASIS,
        "price_fetched_at": report.prices_fetched_at,
    }


def write_csvs(report: Report, out: str | Path) -> list[Path]:
    """Write `chargeback-<month>.csv` and one detail file per team."""
    out = Path(out)
    teams = report.by_team()
    # Team names come from the logs, so they must not choose where a file is written.
    names = {team: re.sub(r"[^A-Za-z0-9_-]", "_", team) for team in teams}
    if len({name.lower() for name in names.values()}) != len(names):
        raise ChargebackError(f"two team names map to the same file name: {sorted(names)}")

    out.mkdir(parents=True, exist_ok=True)
    rollup = out / f"chargeback-{report.month}.csv"
    _write(rollup, ROLLUP_COLUMNS, [_rollup_row(t, lines, report) for t, lines in teams.items()])
    paths = [rollup]
    for team, lines in teams.items():
        path = out / f"chargeback-{report.month}-{names[team]}.csv"
        _write(path, DETAIL_COLUMNS, [_detail_row(line, report) for line in lines])
        paths.append(path)
    return paths


def _write(path: Path, columns: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def render(report: Report) -> str:
    """Terminal summary. Costs are rounded here and nowhere else."""
    teams = report.by_team()
    width = max(len("TOTAL"), *(len(team) for team in teams))
    lines = [f"Chargeback for {report.month} ({report.currency}, {report.deployment_type})", ""]
    for team, team_lines in teams.items():
        tokens = sum(line.usage.total_tokens for line in team_lines)
        cost = sum((line.cost for line in team_lines), Decimal(0))
        lines.append(f"  {team:<{width}}  {tokens:>15,} tokens  {cost:>14,.4f}")
    tokens = sum(line.usage.total_tokens for line in report.lines)
    lines.append(f"  {'TOTAL':<{width}}  {tokens:>15,} tokens  {report.total:>14,.4f}")
    if report.warnings:
        lines += ["", *(f"warning: {text}" for text in report.warnings)]
    lines += [
        "",
        "An allocation at public list prices, not an invoice. Limits of these numbers:",
        "  - Cached input is not logged separately, so it is charged at the full input rate.",
        "    Treat each cost as an upper bound for the tokens that were logged.",
        "  - Streamed responses may have estimated token counts, and a broken stream may log none.",
        "  - Compare the total with Azure Cost Management for the same month before using it.",
        f"  - Token prices were fetched on {report.prices_fetched_at}.",
    ]
    return "\n".join(lines)


def chargeback(
    *,
    month: str,
    out: str | Path,
    table: PriceTable,
    workspace_id: str,
    deployment_type: str = "GlobalStandard",
    fetch: Callable[[str, str], list[Usage]] = fetch_usage,
) -> tuple[Report, list[Path]]:
    """Query, price and write one month. Nothing is written unless every row is priced."""
    period = Month.parse(month)
    if period.start > datetime.now(UTC).date():
        raise ChargebackError(f"{period} has not started yet")
    usage = fetch(workspace_id, build_query(period))
    report = build_report(usage, month=period, table=table, deployment_type=deployment_type)
    return report, write_csvs(report, out)
