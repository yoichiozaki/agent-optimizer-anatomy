"""Snapshot Azure retail prices for the models used in the experiment (USD and JPY).

Usage: uv run python -m scripts.prices [--region eastus2]
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
API = "https://prices.azure.com/api/retail/prices"
# Deployment name -> (SKU in azure.yaml, meterName prefixes for input / output / cached input per 1M tokens)
METERS = {
    "gpt-5.4": ("GlobalStandard", ("5.4 inp Gl", "5.4 opt Gl", "5.4 cd inp Gl")),
    "gpt-5.4-mini": ("DataZoneStandard", ("5.4 mini Inp Dz", "5.4 mini Opt Dz", "5.4 mini cd Inp Dz")),
    "gpt-4.1-mini": ("GlobalStandard", ("gpt 4.1 mini Inp glbl", "gpt 4.1 mini Outp glbl", "gpt 4.1 mini cached Inp glbl")),
}


def fetch(region: str, currency: str) -> list[dict]:
    names = [name for _, triple in METERS.values() for name in triple]
    clauses = " or ".join(f"meterName eq '{name} Tokens'" for name in names) + " or " + " or ".join(
        f"meterName eq '{name} 1M Tokens'" for name in names)
    params = {"api-version": "2023-01-01-preview", "currencyCode": f"'{currency}'",
              "$filter": f"serviceFamily eq 'AI + Machine Learning' and armRegionName eq '{region}' and ({clauses})"}
    response = requests.get(API, params=params, timeout=60)
    response.raise_for_status()
    return response.json()["Items"]


def per_million(item: dict) -> float:
    unit = item["unitOfMeasure"]
    factor = {"1M": 1, "1K": 1_000}.get(unit.split()[0], None)
    if factor is None:
        raise ValueError(f"unexpected unit {unit}")
    return item["retailPrice"] * factor


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", default="eastus2")
    args = parser.parse_args()
    snapshot = {"date": date.today().isoformat(), "region": args.region, "unit": "per 1M tokens", "models": {}}
    for currency in ("USD", "JPY"):
        items = {item["meterName"]: item for item in fetch(args.region, currency)}
        for model, (sku, (inp, out, cached)) in METERS.items():
            entry = snapshot["models"].setdefault(model, {"sku": sku})
            for kind, meter in (("input", inp), ("output", out), ("cached_input", cached)):
                item = items.get(f"{meter} 1M Tokens") or items.get(f"{meter} Tokens")
                if item:
                    entry[f"{kind}_{currency.lower()}"] = round(per_million(item), 4)
    path = ROOT / "data" / "raw" / f"prices-{snapshot['date']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(snapshot, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
