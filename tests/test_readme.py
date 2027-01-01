"""The README shows real output. These tests fail when it stops being real."""

from __future__ import annotations

import re
import shlex
from decimal import Decimal

from token_ledger import rates
from token_ledger.breakeven import calculate, load_ptu_table
from token_ledger.cli import main
from token_ledger.prices import default_table_path, load

README = (default_table_path().parents[1] / "README.md").read_text()
EXAMPLE = re.search(
    r"```bash\nuv sync\nuv run token-ledger (breakeven .*?)```\n\n```text\n(.*?)```",
    README,
    re.DOTALL,
)


def test_example_output_is_what_the_command_prints(capsys):
    command, shown = EXAMPLE.groups()
    assert main(shlex.split(command.replace("\\\n", " "))) == 0
    assert capsys.readouterr().out == shown


ROWS = {
    "hourly": "Hourly, no commitment",
    "1-month": "One-month reservation",
    "1-year": "One-year reservation",
}


def _shown(rate):
    return str(rate.hourly).removesuffix("00")  # 1.0000 -> 1.00


def test_explanation_of_the_rate_matches_the_price_table():
    table = {r.term: r for r in rates.load().rates if r.deployment == "global"}
    text = " ".join(README.split())
    month = table["1-month"]
    assert f"**{month.hourly} is the one-month reservation rate:** {month.price:,} USD" in text
    assert f"the hourly list price is {_shown(table['hourly'])}, almost three times" in text
    assert 2.5 < table["hourly"].hourly / month.hourly < 3


def test_rate_table_matches_the_calculator():
    table = rates.load()
    for rate in table.rates:
        if rate.deployment != "global":
            continue
        result = calculate(
            ptu_table=load_ptu_table(),
            price_table=load(default_table_path()),
            model="gpt-5.4-mini",
            rpm=1000,
            average_rpm=700,
            prompt_tokens=2000,
            response_tokens=200,
            cache_rate=Decimal("0.5"),
            ptu_hourly_rate=rate.hourly,
        )
        pays_off = (
            f"{float(result.crossover_rpm / result.peak_rpm):.0%} of peak"
            if result.crossover_reachable
            else "never"
        )
        row = (
            f"| {ROWS[rate.term]} | {_shown(rate)} | {result.ptu_monthly_cost:,.2f} "
            f"| {result.payg_monthly_cost:,.2f} | {pays_off} |"
        )
        assert row in README, rate.term
    assert f"on {table.source.fetched_at}. They are" in README
