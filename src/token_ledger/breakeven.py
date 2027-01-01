"""M4 — PTU vs pay-as-you-go break-even calculator.

The sizing engine is the method Microsoft publishes, not anything invented here:

    Input TPM       = peak RPM x average prompt size
    Output TPM      = peak RPM x average response size
    Normalized TPM  = (input TPM x (1 - cache rate)) + (output-to-input ratio x output TPM)
    PTUs required   = normalized TPM / Input TPM per PTU

The raw PTU figure is then rounded up to the model's scale increment, or to its
minimum deployment size, whichever is larger. Constants live in
`prices/ptu-models.yaml` with their source and access date.

Two different request rates matter and must not be confused. PTUs are sized for the
*peak*, because that is the load the deployment has to absorb. Pay-as-you-go bills
the *volume*, which follows the average. Assuming the peak is sustained all month
makes PTU look as good as it possibly can.

GPT-6 and newer models use normalized-token accounting with per-category weights.
The formula above is wrong for them, so they are refused rather than estimated.

Source: https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-throughput-sizing
Accessed: 2027-01-01. See docs/DECISIONS.md (ADR-0006, ADR-0012).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any

import yaml

from .prices import PriceTable, default_table_path

SCHEMA_VERSION = 1
PTU_TABLE_NAME = "ptu-models.yaml"

#: Hours in an average month (8760 / 12).
HOURS_PER_MONTH = 730
MINUTES_PER_MONTH = HOURS_PER_MONTH * 60

#: CLI name -> (provisioned SKU, the pay-as-you-go SKU with the same data residency).
#: Comparing across residency boundaries would compare two different products.
DEPLOYMENT_TYPES = {
    "global": ("GlobalProvisionedManaged", "GlobalStandard"),
    "data-zone": ("DataZoneProvisionedManaged", "DataZoneStandard"),
    "regional": ("ProvisionedManaged", "Standard"),
}


class BreakevenError(Exception):
    """Raised when a workload cannot be sized correctly with the constants we have."""


@dataclass(frozen=True)
class DeploymentLimits:
    """Smallest deployment and step size for one provisioned deployment type."""

    minimum_ptu: int
    scale_increment: int

    def round_up(self, raw: Fraction) -> int:
        steps = math.ceil(raw / self.scale_increment)
        return max(self.minimum_ptu, steps * self.scale_increment)


@dataclass(frozen=True)
class PtuModel:
    """Published sizing constants for one model."""

    model: str
    version: str
    input_tpm_per_ptu: int
    output_to_input_ratio: int
    deployment_types: dict[str, DeploymentLimits]
    max_prompt_tokens: int | None = None


@dataclass(frozen=True)
class PtuTable:
    accessed_at: str
    models: dict[str, PtuModel]

    def lookup(self, model: str) -> PtuModel:
        """Find a model's constants, refusing any model we have none for."""
        if model in self.models:
            return self.models[model]
        known = ", ".join(sorted(self.models))
        generation = re.match(r"gpt-(\d+)", model)
        if generation and int(generation.group(1)) >= 6:
            raise BreakevenError(
                f"{model!r} uses normalized-token accounting, with separate weights for cached "
                "input, cache writes and long context. This calculator implements the older "
                f"formula, which gives a wrong answer for it. Supported models: {known}."
            )
        raise BreakevenError(
            f"no PTU sizing constants for {model!r}. Supported models: {known}. "
            f"Add constants to prices/{PTU_TABLE_NAME} from Microsoft's sizing page; do not guess."
        )


@dataclass(frozen=True)
class Breakeven:
    """Everything the report needs. Money is unrounded; PTU and volume ratios are exact."""

    model: PtuModel
    deployment: str
    payg_deployment_type: str
    peak_rpm: int
    average_rpm: int
    prompt_tokens: int
    response_tokens: int
    cache_rate: Decimal
    ptu_hourly_rate: Decimal
    normalized_tpm: Fraction
    raw_ptu: Fraction
    limits: DeploymentLimits
    deployable_ptu: int
    ptu_monthly_cost: Decimal
    payg_monthly_cost: Decimal
    #: Requests per month at which both options cost the same.
    crossover_requests: Fraction
    #: Requests per minute the deployable PTU count can absorb with this request shape.
    capacity_rpm: Fraction | None
    currency: str
    prices_fetched_at: str
    constants_accessed_at: str

    @property
    def minimum_applies(self) -> bool:
        """True when the minimum deployment, not the workload, sets the PTU count."""
        return self.raw_ptu < self.limits.minimum_ptu

    @property
    def breakeven_hourly_rate(self) -> Decimal:
        """The $/PTU/hour at which this deployment costs the same as pay-as-you-go."""
        return self.payg_monthly_cost / (self.deployable_ptu * HOURS_PER_MONTH)

    @property
    def crossover_rpm(self) -> Fraction:
        return self.crossover_requests / MINUTES_PER_MONTH

    @property
    def crossover_reachable(self) -> bool:
        """False when the deployment would be full before it became the cheaper option."""
        return self.capacity_rpm is None or self.crossover_rpm <= self.capacity_rpm


def _positive_int(raw: dict[str, Any], key: str, context: str) -> int:
    value = raw.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise BreakevenError(f"{context}: {key} must be a positive whole number, got {value!r}")
    return value


def load_ptu_table(path: str | Path | None = None) -> PtuTable:
    """Load and validate the committed PTU sizing constants."""
    path = Path(path) if path else default_table_path(PTU_TABLE_NAME)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BreakevenError(f"PTU table not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise BreakevenError(f"PTU table {path} is not valid YAML: {exc}") from exc

    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise BreakevenError(f"{path}: expected a mapping with schema_version {SCHEMA_VERSION}")
    accessed_at = (data.get("source") or {}).get("accessed_at")
    if not accessed_at:
        raise BreakevenError(f"{path}: source.accessed_at is required")

    provisioned_skus = {provisioned for provisioned, _ in DEPLOYMENT_TYPES.values()}
    models: dict[str, PtuModel] = {}
    for index, raw in enumerate(data.get("models") or []):
        name = raw.get("model")
        context = f"{path}: models[{index}] ({name})"
        if not name or name in models:
            raise BreakevenError(f"{context}: model name is missing or duplicated")
        limits = {
            sku: DeploymentLimits(
                minimum_ptu=_positive_int(entry, "minimum_ptu", f"{context} {sku}"),
                scale_increment=_positive_int(entry, "scale_increment", f"{context} {sku}"),
            )
            for sku, entry in (raw.get("deployment_types") or {}).items()
        }
        if set(limits) != provisioned_skus:
            raise BreakevenError(f"{context}: deployment_types must be {sorted(provisioned_skus)}")
        models[name] = PtuModel(
            model=name,
            version=str(raw.get("version", "")),
            input_tpm_per_ptu=_positive_int(raw, "input_tpm_per_ptu", context),
            output_to_input_ratio=_positive_int(raw, "output_to_input_ratio", context),
            deployment_types=limits,
            max_prompt_tokens=(
                _positive_int(raw, "max_prompt_tokens", context)
                if "max_prompt_tokens" in raw
                else None
            ),
        )
    return PtuTable(accessed_at=str(accessed_at), models=models)


def _check_workload(
    rpm: int,
    average_rpm: int,
    prompt_tokens: int,
    response_tokens: int,
    cache_rate: Decimal,
    ptu_hourly_rate: Decimal,
) -> None:
    if rpm <= 0:
        raise BreakevenError(f"--rpm must be greater than 0, got {rpm}")
    if not 0 < average_rpm <= rpm:
        raise BreakevenError(f"--average-rpm must be from 1 to the peak ({rpm}), got {average_rpm}")
    if prompt_tokens <= 0:
        raise BreakevenError(f"--prompt-tokens must be greater than 0, got {prompt_tokens}")
    if response_tokens < 0:
        raise BreakevenError(f"--response-tokens must not be negative, got {response_tokens}")
    if not (cache_rate.is_finite() and 0 <= cache_rate <= 1):
        raise BreakevenError(f"--cache-rate must be from 0 to 1, got {cache_rate}")
    if not (ptu_hourly_rate.is_finite() and ptu_hourly_rate > 0):
        raise BreakevenError(f"--ptu-hourly-rate must be greater than 0, got {ptu_hourly_rate}")


def _to_decimal(value: Fraction) -> Decimal:
    """Far more digits than any report shows, so printing rounds the true value, once."""
    with localcontext(prec=60):
        return Decimal(value.numerator) / Decimal(value.denominator)


def calculate(
    *,
    ptu_table: PtuTable,
    price_table: PriceTable,
    model: str,
    rpm: int,
    prompt_tokens: int,
    response_tokens: int,
    ptu_hourly_rate: Decimal,
    cache_rate: Decimal = Decimal(0),
    average_rpm: int | None = None,
    deployment: str = "global",
) -> Breakeven:
    """Size a provisioned deployment for a workload and compare it with pay-as-you-go."""
    average_rpm = rpm if average_rpm is None else average_rpm
    _check_workload(rpm, average_rpm, prompt_tokens, response_tokens, cache_rate, ptu_hourly_rate)
    constants = ptu_table.lookup(model)
    if constants.max_prompt_tokens and prompt_tokens > constants.max_prompt_tokens:
        raise BreakevenError(
            f"provisioned {model} does not accept prompts over "
            f"{constants.max_prompt_tokens:,} tokens, got {prompt_tokens:,}"
        )
    provisioned_sku, payg_sku = DEPLOYMENT_TYPES[deployment]
    limits = constants.deployment_types[provisioned_sku]

    # Fractions, so a workload that lands exactly on a PTU boundary is not pushed
    # over it by rounding error and charged for another increment.
    uncached_share = 1 - Fraction(cache_rate)
    normalized_per_request = (
        prompt_tokens * uncached_share + constants.output_to_input_ratio * response_tokens
    )
    normalized_tpm = rpm * normalized_per_request
    raw_ptu = normalized_tpm / constants.input_tpm_per_ptu
    deployable = limits.round_up(raw_ptu)

    def price(token_type: str) -> Fraction:
        return Fraction(price_table.lookup(model, payg_sku, token_type).cost_for(1_000_000))

    input_per_million = uncached_share * price("input")
    if cache_rate:
        input_per_million += Fraction(cache_rate) * price("cached_input")
    cost_per_request = (
        prompt_tokens * input_per_million + response_tokens * price("output")
    ) / 1_000_000
    if cost_per_request <= 0:
        raise BreakevenError(f"{model} is priced at zero on {payg_sku}; no break-even exists")

    ptu_monthly = deployable * Fraction(ptu_hourly_rate) * HOURS_PER_MONTH
    return Breakeven(
        model=constants,
        deployment=deployment,
        payg_deployment_type=payg_sku,
        peak_rpm=rpm,
        average_rpm=average_rpm,
        prompt_tokens=prompt_tokens,
        response_tokens=response_tokens,
        cache_rate=cache_rate,
        ptu_hourly_rate=ptu_hourly_rate,
        normalized_tpm=normalized_tpm,
        raw_ptu=raw_ptu,
        limits=limits,
        deployable_ptu=deployable,
        ptu_monthly_cost=_to_decimal(ptu_monthly),
        payg_monthly_cost=_to_decimal(average_rpm * MINUTES_PER_MONTH * cost_per_request),
        crossover_requests=ptu_monthly / cost_per_request,
        capacity_rpm=(
            deployable * constants.input_tpm_per_ptu / normalized_per_request
            if normalized_per_request
            else None
        ),
        currency=price_table.source.currency,
        prices_fetched_at=price_table.source.fetched_at,
        constants_accessed_at=ptu_table.accessed_at,
    )


def _verdict(r: Breakeven) -> str:
    with localcontext(prec=60):
        gap = abs(r.ptu_monthly_cost - r.payg_monthly_cost)
    if r.ptu_monthly_cost < r.payg_monthly_cost:
        return f"PTU is cheaper by {gap:,.2f} {r.currency} a month at this volume."
    if r.ptu_monthly_cost == r.payg_monthly_cost:
        return "Both options cost the same at this volume."
    return f"Pay-as-you-go is cheaper by {gap:,.2f} {r.currency} a month at this volume."


def _crossover_note(r: Breakeven) -> str:
    if not r.crossover_reachable:
        return (
            f"Never reached: {r.deployable_ptu} PTU are full at "
            f"{_to_decimal(r.capacity_rpm):,.0f} RPM, "
            "so at this rate PTU cannot pay off for this request shape."
        )
    if r.crossover_rpm > r.peak_rpm:
        return f"Above your peak of {r.peak_rpm:,} RPM, so this workload does not reach it."
    share = _to_decimal(r.crossover_rpm / r.peak_rpm)
    return f"PTU pays off once average load passes {share:.0%} of your peak."


def render(r: Breakeven) -> str:
    """Format a result for the terminal.

    web/breakeven.js prints the same text; tests/test_web.py compares them.
    """
    sized_by = "the minimum deployment" if r.minimum_applies else "the workload"
    load_note = (
        "assumes the peak is sustained 24/7; see --average-rpm"
        if r.average_rpm == r.peak_rpm
        else f"{_to_decimal(Fraction(r.average_rpm, r.peak_rpm)):.0%} of peak"
    )
    minimums = ", ".join(
        f"{name} {r.model.deployment_types[sku].minimum_ptu}"
        for name, (sku, _) in DEPLOYMENT_TYPES.items()
    )
    lines = [
        f"{r.model.model} ({r.model.version}), {r.deployment} deployment",
        "",
        "Workload",
        f"  peak load            {r.peak_rpm:,} RPM",
        f"  average load         {r.average_rpm:,} RPM ({load_note})",
        f"  prompt tokens        {r.prompt_tokens:,} per request",
        f"  response tokens      {r.response_tokens:,} per request",
        f"  cache rate           {abs(r.cache_rate):.0%}",
        "",
        "PTU sizing",
        f"  normalized TPM       {_to_decimal(r.normalized_tpm):,.0f}",
        f"  calculated           {_to_decimal(r.raw_ptu):,.2f} PTU",
        f"  minimum deployment   {r.limits.minimum_ptu} PTU",
        f"  scale increment      {r.limits.scale_increment} PTU",
        f"  deployable           {r.deployable_ptu:,} PTU (set by {sized_by})",
        f"  minimum by type      {minimums}",
        "",
        f"Monthly cost ({HOURS_PER_MONTH} hours, {r.currency})",
        f"  PTU                  {r.ptu_monthly_cost:,.2f}",
        f"  pay-as-you-go        {r.payg_monthly_cost:,.2f} ({r.payg_deployment_type})",
        "",
        "Crossover",
        f"  volume               {_to_decimal(r.crossover_requests):,.0f} requests a month",
        f"  as average load      {_to_decimal(r.crossover_rpm):,.1f} RPM",
        f"  break-even PTU rate  {r.breakeven_hourly_rate:,.4f} {r.currency}/PTU/hour, your volume",
        f"  {_crossover_note(r)}",
        "",
        _verdict(r),
        "",
        "Hypotheses, not quotes",
        f"  PTU rate             {r.ptu_hourly_rate:f} {r.currency}/PTU/hour, supplied by you",
        f"  token prices         public list prices fetched {r.prices_fetched_at}",
        f"  sizing constants     Microsoft Learn, accessed {r.constants_accessed_at}",
        "",
        "A provisioned deployment cannot be paused: it bills from creation to deletion.",
        "A reservation lowers the rate but does not reserve capacity. Deploy first, then buy.",
    ]
    return "\n".join(lines)
