"""Offline tests for the PTU break-even calculator.

The sizing figures come from the worked example in Microsoft's documentation, so a
failure here means the engine has drifted from the published method.
https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-throughput-sizing
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import pytest
import yaml

from token_ledger.breakeven import (
    DEPLOYMENT_TYPES,
    BreakevenError,
    DeploymentLimits,
    calculate,
    load_ptu_table,
    render,
)
from token_ledger.cli import main
from token_ledger.prices import PriceTableError, default_table_path, load


@pytest.fixture(scope="module")
def tables():
    return {"ptu_table": load_ptu_table(), "price_table": load(default_table_path())}


def _run(tables, **overrides):
    workload = {
        "model": "gpt-5.2",
        "rpm": 1000,
        "prompt_tokens": 200,
        "response_tokens": 20,
        "ptu_hourly_rate": Decimal("1.00"),
    }
    return calculate(**tables, **(workload | overrides))


# --- Microsoft's worked example -----------------------------------------------


@pytest.mark.parametrize(
    ("cache_rate", "normalized_tpm", "raw", "deployable"),
    [("0", 360_000, "105.88", 110), ("0.5", 260_000, "76.47", 80)],
)
def test_reproduces_the_vendor_example(tables, cache_rate, normalized_tpm, raw, deployable):
    result = _run(tables, cache_rate=Decimal(cache_rate), deployment="data-zone")
    assert result.normalized_tpm == normalized_tpm
    assert f"{float(result.raw_ptu):.2f}" == raw
    assert result.deployable_ptu == deployable
    assert not result.minimum_applies


# --- rounding -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0.1", 15), ("15", 15), ("15.01", 20), ("20", 20), ("20.0001", 25)],
)
def test_rounds_up_to_an_increment_but_never_below_the_minimum(raw, expected):
    assert DeploymentLimits(15, 5).round_up(Fraction(raw)) == expected


def test_exact_boundary_is_not_pushed_up_by_rounding_error(tables):
    """0.9 cached leaves exactly 20 PTU of work; float arithmetic could land above it."""
    result = _run(tables, rpm=680, prompt_tokens=1000, response_tokens=0, cache_rate=Decimal("0.9"))
    assert result.raw_ptu == 20
    assert result.deployable_ptu == 20


def test_minimum_deployment_is_reported_apart_from_the_calculation(tables):
    small = {"model": "gpt-4.1", "rpm": 10}
    on_global = _run(tables, **small)
    on_regional = _run(tables, **small, deployment="regional")
    assert on_global.raw_ptu == on_regional.raw_ptu < 1
    assert (on_global.deployable_ptu, on_regional.deployable_ptu) == (15, 50)
    assert on_global.minimum_applies
    assert on_regional.minimum_applies
    text = render(on_regional)
    assert "50 PTU (set by the minimum deployment)" in text
    assert "global 15, data-zone 15, regional 50" in text


# --- cost ---------------------------------------------------------------------


def test_monthly_costs_match_a_hand_calculation(tables):
    """110 PTU x $1 x 730 h, against 43.8M requests at $0.00035 input + $0.00028 output."""
    result = _run(tables)
    assert result.ptu_monthly_cost == Decimal("80300")
    assert result.payg_monthly_cost == Decimal("27594")
    assert float(result.crossover_requests) == pytest.approx(80300 / 0.00063)


def test_cached_tokens_are_free_on_ptu_but_discounted_on_payg(tables):
    """Half of 200 tokens at $1.75/M, half at $0.175/M, plus 20 output tokens at $14/M."""
    result = _run(tables, cache_rate=Decimal("0.5"))
    assert result.payg_monthly_cost == Decimal("43800000") * Decimal("0.0004725")


def test_average_load_changes_payg_but_not_the_ptu_size(tables):
    peak = _run(tables)
    typical = _run(tables, average_rpm=250)
    assert typical.deployable_ptu == peak.deployable_ptu
    assert typical.ptu_monthly_cost == peak.ptu_monthly_cost
    assert typical.payg_monthly_cost == peak.payg_monthly_cost / 4
    assert typical.crossover_requests == peak.crossover_requests


def test_costs_are_equal_at_the_crossover(tables):
    """Choose the rate that makes 500 average RPM the crossover, then check both sides."""
    even_rate = Decimal("27594") / 2 / 730 / 110
    at = _run(tables, average_rpm=500, ptu_hourly_rate=even_rate)
    assert float(at.crossover_rpm) == pytest.approx(500)
    assert float(at.ptu_monthly_cost) == pytest.approx(float(at.payg_monthly_cost))
    assert "pays off once average load passes 50% of your peak" in render(at)

    above = _run(tables, average_rpm=501, ptu_hourly_rate=even_rate)
    below = _run(tables, average_rpm=499, ptu_hourly_rate=even_rate)
    assert "PTU is cheaper" in render(above)
    assert "Pay-as-you-go is cheaper" in render(below)


def test_breakeven_rate_makes_both_options_equal(tables):
    rate = _run(tables, average_rpm=400).breakeven_hourly_rate
    result = _run(tables, average_rpm=400, ptu_hourly_rate=rate)
    assert float(result.ptu_monthly_cost) == pytest.approx(float(result.payg_monthly_cost))


def test_says_when_ptu_can_never_pay_off(tables):
    """At $1/hour the deployment is full long before it beats pay-as-you-go."""
    result = _run(tables)
    assert not result.crossover_reachable
    assert "Never reached" in render(result)


def test_crossover_above_the_peak_but_within_capacity(tables):
    """A 15 PTU minimum leaves headroom, so the crossover can sit above a small peak."""
    result = _run(tables, rpm=10, ptu_hourly_rate=Decimal("0.10"))
    assert result.crossover_reachable
    assert "Above your peak of 10 RPM" in render(result)


def test_compares_like_with_like(tables):
    for name, (_, payg_sku) in DEPLOYMENT_TYPES.items():
        assert _run(tables, model="gpt-4.1", deployment=name).payg_deployment_type == payg_sku


def test_output_labels_the_rate_and_the_load_assumption(tables):
    text = render(_run(tables))
    assert "1.00 USD/PTU/hour, supplied by you" in text
    assert "assumes the peak is sustained 24/7" in text
    assert "cannot be paused" in text
    assert "does not reserve capacity" in text
    assert "25% of peak" in render(_run(tables, average_rpm=250))


# --- refusals -----------------------------------------------------------------


@pytest.mark.parametrize("model", ["gpt-6-sol", "gpt-6.3-astra", "gpt-7"])
def test_refuses_models_with_normalized_token_accounting(tables, model):
    with pytest.raises(BreakevenError, match="normalized-token accounting"):
        _run(tables, model=model)


def test_refuses_unknown_models(tables):
    with pytest.raises(BreakevenError, match="no PTU sizing constants"):
        _run(tables, model="made-up-model")


def test_refuses_when_the_matching_payg_price_is_missing(tables):
    with pytest.raises(PriceTableError, match=r"gpt-5\.2.*Standard"):
        _run(tables, deployment="regional")


def test_refuses_prompts_longer_than_provisioned_accepts(tables):
    _run(tables, model="gpt-4.1", prompt_tokens=128_000)
    with pytest.raises(BreakevenError, match="does not accept prompts over 128,000"):
        _run(tables, model="gpt-4.1", prompt_tokens=128_001)


@pytest.mark.parametrize(
    "bad",
    [
        {"rpm": 0},
        {"average_rpm": 0},
        {"average_rpm": 1001},
        {"prompt_tokens": 0},
        {"response_tokens": -1},
        {"cache_rate": Decimal("1.1")},
        {"cache_rate": Decimal("-0.1")},
        {"cache_rate": Decimal("NaN")},
        {"ptu_hourly_rate": Decimal(0)},
        {"ptu_hourly_rate": Decimal("Infinity")},
    ],
)
def test_refuses_impossible_workloads(tables, bad):
    with pytest.raises(BreakevenError, match="--"):
        _run(tables, **bad)


def test_fully_cached_prompt_with_no_output_needs_only_the_minimum(tables):
    result = _run(tables, cache_rate=Decimal(1), response_tokens=0)
    assert result.raw_ptu == 0
    assert result.deployable_ptu == 15
    assert render(result)


# --- the committed constants --------------------------------------------------


def test_sizing_ratio_matches_the_price_ratio(tables):
    """Microsoft derives the ratio from Global Standard prices, so the tables must agree."""
    prices = tables["price_table"]
    checked = 0
    for name, constants in tables["ptu_table"].models.items():
        if name not in prices.models():
            continue
        per_million = [
            prices.lookup(name, "GlobalStandard", kind).cost_for(1_000_000)
            for kind in ("output", "input")
        ]
        assert per_million[0] / per_million[1] == constants.output_to_input_ratio, name
        checked += 1
    assert checked >= 4


@pytest.mark.parametrize(
    "change",
    [
        {"input_tpm_per_ptu": 0},
        {"output_to_input_ratio": "8"},
        {"deployment_types": {}},
    ],
)
def test_rejects_a_malformed_constants_table(tmp_path, change):
    data = yaml.safe_load(default_table_path("ptu-models.yaml").read_text())
    data["models"][0].update(change)
    path = tmp_path / "ptu.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(BreakevenError):
        load_ptu_table(path)


# --- CLI ----------------------------------------------------------------------

ARGS = ["breakeven", "--rpm", "1000", "--prompt-tokens", "200", "--response-tokens", "20"]


def test_cli_prints_a_report(capsys):
    assert main([*ARGS, "--model", "gpt-5.2", "--ptu-hourly-rate", "1.00"]) == 0
    assert "110 PTU (set by the workload)" in capsys.readouterr().out


def test_cli_refuses_cleanly(capsys):
    assert main([*ARGS, "--model", "gpt-6-sol", "--ptu-hourly-rate", "1.00"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ")


def test_cli_requires_a_rate(capsys):
    with pytest.raises(SystemExit):
        main([*ARGS, "--model", "gpt-5.2"])
    assert "--ptu-hourly-rate" in capsys.readouterr().err


def test_cli_rejects_a_rate_that_is_not_a_number(capsys):
    with pytest.raises(SystemExit):
        main([*ARGS, "--model", "gpt-5.2", "--ptu-hourly-rate", "cheap"])
    assert "not a number" in capsys.readouterr().err
