"""Generate web/data.js from the YAML files in prices/, the only place prices are written down.

uv run python scripts/build_web_data.py            # write it
uv run python scripts/build_web_data.py --check    # fail if it is out of date
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

from token_ledger import rates
from token_ledger.breakeven import DEPLOYMENT_TYPES, HOURS_PER_MONTH, load_ptu_table
from token_ledger.prices import default_table_path, load, tokens_per_unit

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "web" / "data.js"


def build() -> str:
    """Validate the tables with the command line's own loaders, then export them."""
    prices = load(default_table_path())
    rate_table = rates.load()
    load_ptu_table()
    constants = yaml.safe_load(default_table_path("ptu-models.yaml").read_text(encoding="utf-8"))

    def source(table):
        s = table.source
        region = re.search(r"armRegionName eq '([^']+)'", s.filter)
        return {
            "docs": s.docs,
            "region": region[1],
            "fetched_at": s.fetched_at,
            "currency": s.currency,
        }

    data = {
        "hours_per_month": HOURS_PER_MONTH,
        "deployment_types": DEPLOYMENT_TYPES,
        "token_prices": {
            "source": source(prices),
            "meters": [
                {
                    "model": m.model,
                    "deployment_type": m.deployment_type,
                    "token_type": m.token_type,
                    "unit_price": format(m.unit_price, "f"),
                    "tokens_per_unit": tokens_per_unit(m.unit_of_measure),
                }
                for m in prices.meters
            ],
        },
        "ptu_rates": {
            "source": source(rate_table),
            "rates": [
                {
                    "deployment": r.deployment,
                    "term": r.term,
                    "price": format(r.price, "f"),
                    "hourly": str(r.hourly).removesuffix("00"),  # 1.0000 -> 1.00
                }
                for r in rate_table.rates
            ],
        },
        "ptu_models": {"source": constants["source"], "models": constants["models"]},
    }
    return (
        "// Generated from prices/*.yaml by scripts/build_web_data.py. Do not edit.\n"
        "// Every price here is a hypothesis, not a quote.\n"
        f"export default {json.dumps(data, indent=2)};\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if web/data.js is out of date")
    args = parser.parse_args()
    fresh = build()
    if not args.check:
        OUTPUT.write_text(fresh, encoding="utf-8")
        print(f"wrote {OUTPUT.relative_to(ROOT)}")
        return 0
    if not OUTPUT.is_file() or OUTPUT.read_text(encoding="utf-8") != fresh:
        print(
            "web/data.js does not match prices/*.yaml. "
            "Run `uv run python scripts/build_web_data.py` and commit the result.",
            file=sys.stderr,
        )
        return 1
    print("web/data.js is up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
