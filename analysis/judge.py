"""How the judge's verdicts line up with the deterministic answer key.

- task_adherence (one call per row, in the job's eval runs) against the exact match
  of all four fields;
- each task-level criterion (scored separately; in the candidates' results.json)
  against the field it checks.

Usage:
  uv run python -m analysis.judge --run data/raw/run-a --derived data/derived/run-a
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

CRITERIA_FIELDS = {"decision": "decision", "violations": "violations", "reimbursable": "reimbursable_jpy",
                   "approver": "approver"}
NO_EVIDENCE = re.compile(r"no tool|tool use|not verifiable|unverifiable|without (any )?(supporting|tool)", re.I)


def table(pairs: list[tuple[bool, bool]]) -> dict:
    counts = Counter(pairs)
    return {"judge_pass_correct": counts[(True, True)], "judge_pass_wrong": counts[(True, False)],
            "judge_fail_correct": counts[(False, True)], "judge_fail_wrong": counts[(False, False)],
            "agreement": round(sum(j == c for j, c in pairs) / max(len(pairs), 1), 4), "rows": len(pairs)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--derived", type=Path, required=True)
    args = parser.parse_args()
    requests = {r["key"]: r for r in (json.loads(line) for line in
                (args.derived / "requests.jsonl").read_text(encoding="utf-8").splitlines() if line)}

    adherence, reasons = [], Counter()
    for path in sorted((args.run / "eval_runs").glob("*.json")):
        for item in json.loads(path.read_text(encoding="utf-8"))["output_items"]:
            request = requests.get(item["datasource_item"].get("response_id"))
            for result in item.get("results") or []:
                if request and "exact" in request:
                    adherence.append((bool(result.get("passed")), bool(request["exact"])))
                cites = "no_evidence" if NO_EVIDENCE.search(result.get("reason") or "") else "other"
                reasons[(result.get("label") or ("pass" if result.get("passed") else "fail"), cites)] += 1

    criteria: dict[str, list[tuple[bool, bool]]] = {name: [] for name in CRITERIA_FIELDS}
    for path in sorted((args.run / "files").glob("*/results.json")):
        for task in json.loads(path.read_text(encoding="utf-8")).get("taskScores") or []:
            request = requests.get(task.get("runId"))
            if not request or "fields" not in request:
                continue
            for name, field in CRITERIA_FIELDS.items():
                if name in (task.get("passedMetrics") or {}):
                    criteria[name].append((bool(task["passedMetrics"][name]), bool(request["fields"][field])))

    report = {
        "task_adherence_vs_exact": table(adherence),
        # Reasons that mention missing tool evidence, split by verdict: a pass can mention it without penalizing.
        "task_adherence_reasons": {label: {cites: reasons[(label, cites)] for cites in ("no_evidence", "other")}
                                   for label in sorted({label for label, _ in reasons})},
        "criteria_vs_fields": {name: table(pairs) for name, pairs in criteria.items()},
    }
    (args.derived / "judge.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
