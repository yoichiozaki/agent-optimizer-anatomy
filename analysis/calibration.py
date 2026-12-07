"""Where the baseline's answers went wrong in local evaluations, field by field.

Each wrong reimbursable amount is put in one class:
- missing: no amount could be parsed from the answer
- off_by_1_to_3_yen: within 3 yen of the answer key (rounding of a converted or per-person amount)
- follows_own_violations: equals the sum of the lines the agent did not reject itself, so the
  amount is consistent with its own (wrong) judgment of the lines
- arithmetic: none of the above; the lines it kept do not add up to the amount it gave

Usage:
  uv run python -m analysis.calibration --tags calib3-baseline-train-r2 calib3-baseline-val-r3 \
      --out data/derived/local-eval/calib3-errors.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_EVAL = ROOT / "data" / "derived" / "local-eval"
FIELDS = ("decision", "violations", "reimbursable_jpy", "approver")


def classify(result: dict, answer: dict) -> str:
    got = (result.get("parsed") or {}).get("reimbursable_jpy")
    expected = answer["expected"]["reimbursable_jpy"]
    if got is None:
        return "missing"
    if abs(got - expected) <= 3:
        return "off_by_1_to_3_yen"
    rejected = set((result.get("parsed") or {}).get("violations") or [])
    own = sum(line["amount_jpy"] for line in answer["lines"] if line["line_id"] not in rejected)
    if got == own:
        return "follows_own_violations"
    return "arithmetic"


def summarize(results: list[dict], answers: dict) -> dict:
    ok = [r for r in results if "fields" in r]
    wrong_amounts = [r for r in ok if not r["fields"]["reimbursable_jpy"]]
    return {
        "runs": len(ok),
        "exact": sum(1 for r in ok if r["exact"]),
        "wrong_by_field": {field: sum(1 for r in ok if not r["fields"][field]) for field in FIELDS},
        "reimbursable_errors": dict(Counter(classify(r, answers[r["row"]]) for r in wrong_amounts)),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tags", nargs="+", required=True, help="result tags under data/derived/local-eval")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    answers = json.loads((ROOT / "datasets" / "answers.json").read_text(encoding="utf-8"))
    results = [json.loads(line) for tag in args.tags
               for line in (LOCAL_EVAL / f"{tag}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    report = {"tags": args.tags, **summarize(results, answers)}
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
