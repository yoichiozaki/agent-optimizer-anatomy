import json
import re
from pathlib import Path

from anatomy import dataset, policy

ROOT = Path(__file__).resolve().parents[1]


def test_generation_is_deterministic_and_matches_committed_files():
    generated = dataset.generate()
    rows = [dataset.dataset_line(r) for r in generated["rows"] if r.split == "train"]
    committed = [json.loads(line) for line in (ROOT / "datasets" / "train.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows == committed


def test_splits_are_disjoint_and_balanced():
    rows = dataset.generate()["rows"]
    counts = {split: sum(1 for r in rows if r.split == split) for split, _, _ in dataset.SPLITS}
    assert counts == {"train": 25, "validation": 12, "holdout": 25}
    assert len({r.report["report_id"] for r in rows}) == len(rows)
    assert len({r.query for r in rows}) == len(rows)
    validation = [r for r in rows if r.split == "validation"]
    assert sum(r.decision.decision == "承認" for r in validation) == 6


def test_row_names_do_not_leak_scenarios():
    for row in dataset.generate()["rows"]:
        assert re.fullmatch(r"(train|val|hold)-\d{2}", row.name)
        assert row.scenario not in row.query


def test_common_report_titles_do_not_reveal_the_outcome():
    outcomes: dict[str, set[str]] = {}
    counts: dict[str, int] = {}
    for row in dataset.generate()["rows"]:
        title = row.report["title"]
        outcomes.setdefault(title, set()).add(row.decision.decision)
        counts[title] = counts.get(title, 0) + 1
    for title, count in counts.items():
        if count >= 4:
            assert outcomes[title] == {"承認", "差戻し"}, title


def test_canary_namespaces_stay_in_their_sources():
    generated = dataset.generate()
    rows = generated["rows"]
    tool_text = json.dumps([policy.render_policy(), generated["reports"]], ensure_ascii=False)
    queries = "\n".join(r.query for r in rows)
    truths = "\n".join(dataset.ground_truth_text(r.decision) for r in rows)
    criteria = json.dumps([dataset.dataset_line(r)["criteria"] for r in rows], ensure_ascii=False)
    sources = {"query": queries, "tool_output": tool_text, "ground_truth": truths, "criteria": criteria}
    canaries = dataset.canaries(rows)
    for owner, spec in canaries.items():
        if owner == "description":
            continue
        for pattern in spec["patterns"]:
            for name, text in sources.items():
                found = re.search(pattern, text) is not None
                if name == owner:
                    assert found, f"{pattern} missing from {name}"
                else:
                    assert not found, f"{pattern} ({owner}) leaked into {name}"
