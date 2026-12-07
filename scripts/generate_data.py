"""Generate the mock tool data, the evaluation splits, and the ground truth.

Usage: uv run python -m scripts.generate_data
"""

from __future__ import annotations

import json
from pathlib import Path

from anatomy import dataset, policy

ROOT = Path(__file__).resolve().parents[1]
AGENT_DATA = ROOT / "src" / "expense-review-agent" / "data"
DATASETS = ROOT / "datasets"


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> None:
    generated = dataset.generate()
    rows = generated["rows"]

    _write_json(AGENT_DATA / "employees.json", dataset.EMPLOYEES)
    _write_json(AGENT_DATA / "reports.json", generated["reports"])
    _write_json(AGENT_DATA / "policy.json", policy.render_policy())
    _write_json(AGENT_DATA / "fx_rates.json", generated["rates"])

    for split, _, _ in dataset.SPLITS:
        _write_jsonl(DATASETS / f"{split}.jsonl", [dataset.dataset_line(r) for r in rows if r.split == split])
    _write_json(DATASETS / "answers.json", {r.name: dataset.answer_record(r) for r in rows})
    _write_json(DATASETS / "canaries.json", dataset.canaries(rows))

    summary: dict[str, dict[str, int]] = {}
    for row in rows:
        counts = summary.setdefault(row.split, {"rows": 0, "承認": 0, "差戻し": 0})
        counts["rows"] += 1
        counts[row.decision.decision] += 1
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
