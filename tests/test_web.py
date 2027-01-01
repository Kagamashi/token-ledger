"""The web calculator must agree with the command line, and its data with prices/*.yaml."""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from token_ledger.breakeven import BreakevenError, calculate, load_ptu_table, render
from token_ledger.cli import build_parser
from token_ledger.prices import PriceTableError, default_table_path, load

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"

#: Microsoft's worked example: 105.88 PTU, deployed as 110.
VENDOR_EXAMPLE = {
    "model": "gpt-5.2",
    "rpm": "1000",
    "prompt-tokens": "200",
    "response-tokens": "20",
    "ptu-hourly-rate": "1.00",
    "deployment": "data-zone",
}

#: Each entry changes the example above. They cover every refusal and every kind of verdict.
VARIATIONS = [
    {},
    {"cache-rate": "0.5"},  # the vendor's second figure: 76.47, deployed as 80
    {"cache-rate": "1", "response-tokens": "0"},  # no PTU work at all
    {"cache-rate": "0.125"},  # prints a rounded half
    {"average-rpm": "250"},
    {"average-rpm": "1000"},
    {"rpm": "10", "ptu-hourly-rate": "0.10"},  # crossover above the peak
    {"ptu-hourly-rate": "0.01"},  # PTU cheaper
    {"ptu-hourly-rate": ".25"},
    {"ptu-hourly-rate": "0.0000001"},
    {"ptu-hourly-rate": "007.50"},
    {"average-rpm": "110", "ptu-hourly-rate": "0.04158"},  # a dead heat
    # The crossover is exactly where the PTUs are full: 60 x 0.75 / 1M x 7,900.
    {"model": "gpt-5.4-mini", "deployment": "global", "ptu-hourly-rate": "0.3555"},
    {"cache-rate": "-0"},
    # Crossovers that round to the average or to the peak.
    {
        "model": "gpt-4.1",
        "deployment": "global",
        "rpm": "100",
        "average-rpm": "86",
        "prompt-tokens": "1000",
        "response-tokens": "1000",
        "ptu-hourly-rate": "0.3027",
    },
    {
        "model": "gpt-4.1",
        "rpm": "10",
        "average-rpm": "5",
        "prompt-tokens": "4000",
        "response-tokens": "1000",
        "ptu-hourly-rate": "0.3630",
    },
    {"model": "gpt-4.1", "deployment": "regional", "rpm": "10"},
    {"model": "gpt-4.1", "deployment": "global", "prompt-tokens": "128000"},
    {"model": "gpt-4.1", "prompt-tokens": "128001"},
    {"model": "gpt-6-sol"},
    {"model": "gpt-6.3-astra"},
    {"model": "gpt-7"},
    {"model": "gpt-10"},
    {"model": "made-up-model"},
    {"model": "gpt-5"},  # sized, but not priced
    {"model": "gpt-4o", "cache-rate": "0.5"},
    {"deployment": "regional"},  # gpt-5.2 has no Regional Standard price
    {"rpm": "0"},
    {"rpm": "-5"},
    {"average-rpm": "0"},
    {"average-rpm": "1001"},
    {"prompt-tokens": "0"},
    {"response-tokens": "-1"},
    {"cache-rate": "1.1"},
    {"cache-rate": "-0.1"},
    {"ptu-hourly-rate": "0"},
    {"ptu-hourly-rate": "-1"},
]


def _random_inputs(count: int) -> list[dict[str, str]]:
    """Reproducible workloads across every model and deployment type, most of them priced."""
    rng = random.Random(20270101)
    models = ["gpt-5.4-mini", "gpt-5.2", "gpt-4.1", "gpt-4.1-mini"]
    inputs = []
    for _ in range(count):
        rpm = rng.choice([rng.randint(1, 50), rng.randint(1, 5_000), rng.randint(1, 900_000)])
        inputs.append(
            {
                "model": rng.choice(models) if rng.random() < 0.95 else "gpt-5-mini",
                "rpm": str(rpm),
                "average-rpm": str(rng.randint(1, rpm)),
                "prompt-tokens": str(rng.choice([rng.randint(1, 500), rng.randint(1, 128_000)])),
                "response-tokens": str(rng.choice([0, rng.randint(1, 300), rng.randint(1, 9_000)])),
                "cache-rate": str(rng.choice([0, 1, round(rng.random(), rng.randint(1, 6))])),
                "ptu-hourly-rate": f"{rng.choice([0.05, 0.4, 3]) * rng.random() + 0.0001:.4f}",
                "deployment": rng.choice(["global", "data-zone", "regional"]),
            }
        )
    return inputs


def _run_python(inputs: dict[str, str], tables) -> dict:
    """What the command line says, going through its own argument parser."""
    args = build_parser().parse_args(["breakeven", *(f"--{k}={v}" for k, v in inputs.items())])
    try:
        result = calculate(
            **tables,
            model=args.model,
            rpm=args.rpm,
            average_rpm=args.average_rpm,
            prompt_tokens=args.prompt_tokens,
            response_tokens=args.response_tokens,
            cache_rate=args.cache_rate,
            ptu_hourly_rate=args.ptu_hourly_rate,
            deployment=args.deployment,
        )
    except (BreakevenError, PriceTableError) as exc:
        return {"refused": str(exc)}

    def exact(value):
        return None if value is None else "/".join(map(str, value.as_integer_ratio()))

    return {
        "report": render(result),
        "normalized_tpm": exact(result.normalized_tpm),
        "raw_ptu": exact(result.raw_ptu),
        "crossover_requests": exact(result.crossover_requests),
        "capacity_rpm": exact(result.capacity_rpm),
    }


def test_javascript_matches_the_command_line(tmp_path):
    """Same workloads through both: full report text, exact fractions and refusals."""
    node = shutil.which("node")
    if node is None:
        assert not os.environ.get("CI"), "CI must have Node, or parity goes unchecked"
        pytest.skip("Node is not installed")
    tables = {"ptu_table": load_ptu_table(), "price_table": load(default_table_path())}
    inputs = [VENDOR_EXAMPLE | change for change in VARIATIONS] + _random_inputs(3000)
    cases = [{"input": i, "expected": _run_python(i, tables)} for i in inputs]

    vendor = cases[0]["expected"]["report"]
    assert "105.88 PTU" in vendor
    assert "110 PTU (set by the workload)" in vendor
    reports = [c["expected"]["report"] for c in cases if "report" in c["expected"]]
    outcomes = ("PTU is", "Pay-as-you-go is", "Never reached", "Above your", "cost the same")
    for outcome in outcomes:
        assert any(outcome in text for text in reports), outcome
    assert len(reports) > 2000

    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases))
    scripts = ("parity.mjs", "page.mjs")  # the formula, then the page around it
    runs = [
        subprocess.Popen(
            [node, ROOT / "tests/web" / script, path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for script in scripts
    ]
    for script, run in zip(scripts, runs, strict=True):
        output, _ = run.communicate(timeout=120)
        assert run.returncode == 0, f"{script}:\n{output[-4000:]}"
        assert f"{len(cases)} cases, 0 failures" in output


def test_web_data_matches_the_price_tables():
    """If this fails: uv run python scripts/build_web_data.py, and commit the result."""
    check = [sys.executable, ROOT / "scripts/build_web_data.py", "--check"]
    run = subprocess.run(check, capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr


def test_page_loads_nothing_from_other_hosts():
    """Links a reader can click are fine. Anything the browser fetches by itself is not."""
    html = (WEB / "index.html").read_text()
    policy = re.search(r'http-equiv="Content-Security-Policy"\s+content="([^"]+)"', html)
    assert policy, "the page needs a Content-Security-Policy"
    directives = dict(part.split(maxsplit=1) for part in policy[1].split(";"))
    assert directives["default-src"] == "'none'"
    assert "connect-src" not in directives
    assert set(directives.values()) <= {"'none'", "'self'"}
    fetched = re.findall(r'<(?:script|img|link|iframe)\b[^>]*?(?:src|href)="([^"]+)"', html)
    assert fetched
    assert all((WEB / name).is_file() for name in fetched), fetched
    assert "url(" not in (WEB / "style.css").read_text()
    assert "@import" not in (WEB / "style.css").read_text()


def test_page_uses_the_project_icon():
    assert (WEB / "icon.svg").read_bytes() == (ROOT / ".github/assets/icon.svg").read_bytes()
