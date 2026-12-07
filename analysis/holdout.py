"""Compare two configurations from scripts.run_local_eval on the same split, paired by row.

Each row's exact-match rate is averaged over its repeats, the difference is taken
row by row, and a bootstrap over rows gives a 95% interval for the mean difference.

Usage:
  uv run python -m analysis.holdout --base runa-hold-base-r3 --candidate runa-hold-c3-r3 \
      --prices data/raw/prices-2026-12-07.json --out data/derived/run-a/holdout.json
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

from analysis.costs import cost_jpy, price_of

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "data" / "derived" / "local-eval"
FIELDS = ("decision", "violations", "reimbursable_jpy", "approver")


def load(tag: str) -> list[dict]:
    return [json.loads(line) for line in (LOCAL / f"{tag}.jsonl").read_text(encoding="utf-8").splitlines() if line]


def per_row(results: list[dict]) -> dict[str, float]:
    grouped: dict[str, list[bool]] = defaultdict(list)
    for result in results:
        grouped[result["row"]].append(bool(result.get("exact")))
    return {row: sum(values) / len(values) for row, values in grouped.items()}


def summary(results: list[dict], prices: dict, model: str) -> dict:
    ok = [r for r in results if "error" not in r]
    by_repeat: dict[int, list[bool]] = defaultdict(list)
    for r in ok:
        by_repeat[r["repeat"]].append(bool(r["exact"]))
    usage = [r["usage"] for r in ok]
    tokens = {key: sum(u.get(key) or 0 for u in usage) / max(len(usage), 1)
              for key in ("input_tokens", "output_tokens", "cached_tokens")}
    return {
        "runs": len(results), "errors": len(results) - len(ok),
        "exact": round(sum(r["exact"] for r in ok) / max(len(ok), 1), 4),
        "exact_by_repeat": {k: round(sum(v) / len(v), 4) for k, v in sorted(by_repeat.items())},
        "fields": {f: round(sum(r["fields"][f] for r in ok) / max(len(ok), 1), 4) for f in FIELDS},
        "mean_tokens": {k: round(v, 1) for k, v in tokens.items()},
        "cost_jpy_per_run": cost_jpy(price_of(prices, model), round(tokens["input_tokens"]),
                                     round(tokens["output_tokens"]), round(tokens["cached_tokens"])),
    }


def bootstrap(diffs: list[float], rounds: int = 10_000, seed: int = 20261207) -> tuple[float, float]:
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(rounds))
    return round(means[int(0.025 * rounds)], 4), round(means[int(0.975 * rounds) - 1], 4)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--prices", type=Path, required=True)
    parser.add_argument("--model", default="gpt-4.1-mini")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prices = json.loads(args.prices.read_text(encoding="utf-8"))
    base, candidate = load(args.base), load(args.candidate)
    base_rows, candidate_rows = per_row(base), per_row(candidate)
    rows = sorted(set(base_rows) & set(candidate_rows))
    diffs = [candidate_rows[row] - base_rows[row] for row in rows]
    report = {
        "base": {"tag": args.base, **summary(base, prices, args.model)},
        "candidate": {"tag": args.candidate, **summary(candidate, prices, args.model)},
        "paired": {
            "rows": len(rows),
            "mean_difference": round(sum(diffs) / len(diffs), 4),
            "bootstrap_95": bootstrap(diffs),
            "rows_better": sum(d > 0 for d in diffs), "rows_worse": sum(d < 0 for d in diffs),
            "rows_same": sum(d == 0 for d in diffs),
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
