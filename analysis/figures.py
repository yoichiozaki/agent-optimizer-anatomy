"""Numbers behind the article's charts, derived from the other analysis outputs.

Every value comes from data/derived/* (plus the job record, for the time the job
was created), so the charts quote the same script-made numbers as the article text.
The blog keeps a copy of the output as src/data/agent-optimizer-anatomy-figures.json.

Usage:
  uv run python -m analysis.figures --out data/derived/figures.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from analysis.timeline import _iso, _ts

ROOT = Path(__file__).resolve().parents[1]
DERIVED = ROOT / "data" / "derived"
RAW = ROOT / "data" / "raw"
DATASETS = ROOT / "datasets"

ACTIVE = ("generating", "evaluating")
STAGES = ("agent", "evaluation", "optimization")
CANARY_SOURCES = ("query", "tool_output", "ground_truth", "criteria")
FIELDS = ("decision", "violations", "reimbursable", "approver")


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _minutes(seconds: float, start: float) -> float:
    return round((seconds - start) / 60, 3)


def rounds(attempts: list[dict]) -> list[dict]:
    """Attempts other than the baseline, in the order they were first served: rounds 1, 2, ..."""
    return [a for a in sorted(attempts, key=lambda a: a["first_seen"] or "") if not a["is_baseline"]]


def state_spans(job_states: list[dict], start: float) -> list[dict]:
    """Which candidate the job API showed as generating or evaluating, between consecutive polls."""
    spans: list[dict] = []
    for current, following in zip(job_states, job_states[1:]):
        active = [(name, status) for name, status in current["candidates"].items() if status in ACTIVE]
        if not active:
            continue
        if len(active) > 1:
            raise ValueError(f"more than one active candidate at {current['observed_at']}: {active}")
        (name, status), = active
        begin, end = _ts(current["observed_at"]), _ts(following["observed_at"])
        if spans and (spans[-1]["candidate"], spans[-1]["status"]) == (name, status):
            spans[-1].update(end=_iso(end), end_min=_minutes(end, start))
            continue
        spans.append({"candidate": name, "status": status, "start": _iso(begin), "end": _iso(end),
                      "start_min": _minutes(begin, start), "end_min": _minutes(end, start)})
    return spans


def batches(blocks: list[dict], attempts: list[dict], candidates: list[dict], start: float) -> list[dict]:
    """Agent batches labelled as a screening parent, a screening child, or a full evaluation."""
    accepted = {c["agent_version"]: c["name"] for c in candidates}
    labelled: dict[int, dict] = {}
    for number, attempt in enumerate(rounds(attempts), start=1):
        rows = sorted(attempt["screening"]["rows"])
        child = next(i for i, b in enumerate(blocks)
                     if b["config_fp"] == attempt["config_fp"] and sorted(b["rows"]) == rows)
        parent = next(i for i in range(child - 1, -1, -1)
                      if blocks[i]["config_fp"] == attempt["screening"]["parent_config_fp"]
                      and sorted(blocks[i]["rows"]) == rows)
        labelled[parent] = {"kind": "parent", "round": number, "candidate": None, "accepted": None}
        labelled[child] = {"kind": "child", "round": number, "candidate": accepted.get(attempt["agent_version"]),
                           "accepted": attempt["agent_version"] in accepted}
    result = []
    for index, block in enumerate(blocks):
        label = labelled.get(index)
        if label is None:
            (version,) = block["agent_versions"]
            label = {"kind": "full", "round": None, "candidate": accepted[version], "accepted": None}
        begin, end = _ts(block["start"]), _ts(block["end"])
        result.append({**label, "rows": block["size"], "start": _iso(begin), "end": _iso(end),
                       "start_min": _minutes(begin, start), "end_min": _minutes(end, start)})
    return sorted(result, key=lambda b: b["start_min"])


def timeline(job: dict, timeline_doc: dict, blocks_doc: dict, attempts: list[dict], candidates: list[dict]) -> dict:
    start = float(job["created_at"])
    end = _ts(timeline_doc["job_states"][-1]["observed_at"])
    return {
        "created": _iso(start),
        "finished": _iso(end),
        "end_min": _minutes(end, start),
        "states": state_spans(timeline_doc["job_states"], start),
        "batches": batches(blocks_doc["blocks"], attempts, candidates, start),
    }


def dataset_positions() -> dict[str, int]:
    """1-based position of every training and validation row within its own dataset file."""
    positions = {}
    for split in ("train", "validation"):
        lines = (DATASETS / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(line for line in lines if line.strip()):
            positions[json.loads(line)["name"]] = index + 1
    return positions


def coverage(candidates: list[dict], attempts: list[dict], positions: dict[str, int]) -> dict:
    """Rows each full evaluation covered, next to the rows of the screening that produced the candidate."""
    round_of = {a["agent_version"]: number for number, a in enumerate(rounds(attempts), start=1)}
    sizes = {c["full_evaluation"]["of"] for c in candidates}
    (size,) = sizes
    return {
        "size": size,
        "candidates": [{
            "candidate": c["name"],
            "round": round_of.get(c["agent_version"]),
            "screening": c["full_evaluation"]["screening_rows"],
            "screening_positions": [positions[name] for name in c["full_evaluation"]["screening_rows"]],
            "missing_positions": sorted(positions[name] for name in c["full_evaluation"]["missing_rows"]),
            "evaluated": c["full_evaluation"]["rows"],
        } for c in candidates],
    }


def agent_runs(batch_list: list[dict], costs: dict, candidates: list[dict]) -> dict:
    """Agent runs by purpose, against the cost page's formula and the estimate API."""
    baseline = sum(b["rows"] for b in batch_list if b["kind"] == "full" and b["candidate"] == "baseline")
    full = sum(b["rows"] for b in batch_list if b["kind"] == "full" and b["candidate"] != "baseline")
    screening = sum(b["rows"] for b in batch_list if b["kind"] in ("parent", "child"))
    reported = next(m["calls"] for m in costs["measured"] if m["stage"] == "agent")
    if baseline + screening + full != reported:
        raise ValueError(f"batches add up to {baseline + screening + full}, the job reports {reported} agent runs")
    formula = costs["static_formula"]["agent"]["calls"]
    count = sum(c["name"] != "baseline" for c in candidates)
    rows, remainder = divmod(formula, 1 + count)
    if remainder:
        raise ValueError(f"{formula} formula runs is not (1 + {count}) x rows")
    estimate = (costs.get("estimate_api") or {}).get("call_counts", {}).get("agent")
    return {
        "formula": {"baseline": rows, "candidates": formula - rows, "total": formula},
        "estimate_api": {level: round(estimate[level], 1) for level in ("low", "typical", "ceiling")}
        if estimate else None,
        "measured": {"baseline": baseline, "screening": screening, "candidates": full, "total": reported},
    }


def component_texts(config_dir: Path) -> dict[str, str]:
    texts = {"instructions": (config_dir / "instructions.md").read_text(encoding="utf-8"),
             "tools": (config_dir / "tools.json").read_text(encoding="utf-8")}
    for skill in sorted(p for p in (config_dir / "skills").iterdir() if p.is_dir()):
        texts[f"skill:{skill.name}"] = (skill / "SKILL.md").read_text(encoding="utf-8")
    return texts


def rewritten(attempts: list[dict], configs: Path) -> dict[int, list[str]]:
    """Components each round changed relative to its parent, from the materialized configs."""
    manifest = _load(configs / "manifest.json")
    folder = {entry["config_fp"]: configs / name for name, entry in manifest.items()}
    result = {}
    for number, attempt in enumerate(rounds(attempts), start=1):
        own = component_texts(folder[attempt["config_fp"]])
        parent = component_texts(folder[attempt["screening"]["parent_config_fp"]])
        result[number] = [name for name in own if own[name] != parent.get(name)]
    return result


def _size(sizes: dict, component: str) -> int:
    if component == "instructions":
        return sizes["instructions_chars"]
    if component == "tools":
        return sizes["tool_text_chars"]
    return sizes["skill_body_chars"][component.removeprefix("skill:")]


def component_lengths(attempts: list[dict], changed: dict[int, list[str]]) -> list[dict]:
    """Served length of each rewritable text in the baseline and in every round that rewrote it."""
    baseline = next(a for a in attempts if a["is_baseline"])
    names = ["instructions", "tools", *(f"skill:{s}" for s in baseline["sizes"]["skill_body_chars"])]
    result = []
    for name in names:
        rewrites = [{"round": number, "chars": _size(a["sizes"], name)}
                    for number, a in enumerate(rounds(attempts), start=1) if name in changed[number]]
        result.append({"component": name, "baseline": _size(baseline["sizes"], name), "rewrites": rewrites})
    return result


def jpy_per_usd(prices: dict) -> float:
    return next(e["input_jpy"] / e["input_usd"] for e in prices["models"].values() if e.get("input_usd"))


def costs_chart(costs: dict, prices: dict) -> dict:
    """Model cost by role (JPY): the cost page's formula, the estimate API, and the job's token usage.

    The job lists two evaluation rows. The one whose tokens equal the task_adherence calls recorded in
    the eval runs is task_adherence; the other is the per-row criteria grading, which no estimate covers.
    """
    rate = jpy_per_usd(prices)
    estimate = (costs.get("estimate_api") or {}).get("cost")
    if estimate and estimate["currency"] != "USD":
        raise ValueError(f"unexpected estimate currency {estimate['currency']}")
    judge = costs["judge_calls_in_eval_runs"]
    evaluation = [m for m in costs["measured"] if m["stage"] == "evaluation"]
    adherence = [m for m in evaluation
                 if (m["input_tokens"], m["output_tokens"]) == (judge["input_tokens"], judge["output_tokens"])]
    if len(adherence) != 1:
        raise ValueError("cannot tell the task_adherence row from the criteria row")

    def measured(stage: str) -> float:
        return sum(m["cost_jpy"] for m in costs["measured"] if m["stage"] == stage)

    observed = {
        "agent": measured("agent"),
        "task_adherence": adherence[0]["cost_jpy"],
        "criteria": round(measured("evaluation") - adherence[0]["cost_jpy"], 2),
        "optimization": measured("optimization"),
    }

    def with_total(parts: dict) -> dict:
        return {**{k: round(v, 2) for k, v in parts.items()}, "total": round(sum(parts.values()), 2)}

    def estimated(level: str) -> dict | None:
        return with_total({s: estimate["by_stage"][s][level] * rate for s in STAGES}) if estimate else None

    return {
        "jpy_per_usd": round(rate, 1),
        "formula": with_total({s: costs["static_formula"][s]["cost_jpy"] for s in STAGES}),
        "estimate_typical": estimated("typical"),
        "estimate_ceiling": estimated("ceiling"),
        "measured": with_total(observed),
    }


def holdout_chart(report: dict) -> dict:
    def side(summary: dict) -> dict:
        repeats = summary["exact_by_repeat"]
        return {"by_repeat": [repeats[k] for k in sorted(repeats, key=int)], "mean": summary["exact"]}

    paired = report["paired"]
    return {"rows": paired["rows"], "base": side(report["base"]), "candidate": side(report["candidate"]),
            "difference": paired["mean_difference"], "ci95": list(paired["bootstrap_95"]),
            "rows_better": paired["rows_better"], "rows_worse": paired["rows_worse"],
            "rows_same": paired["rows_same"]}


def judge_agreement(run_a: dict, run_b: dict) -> dict:
    def adherence(judge: dict) -> dict:
        return {"agreement": judge["task_adherence_vs_exact"]["agreement"],
                "rows": judge["task_adherence_vs_exact"]["rows"]}

    criteria = run_a["criteria_vs_fields"]
    return {
        "task_adherence": {"run_a": adherence(run_a), "run_b": adherence(run_b)},
        "criteria": [{"field": f, "agreement": criteria[f]["agreement"], "rows": criteria[f]["rows"]}
                     for f in FIELDS],
    }


def canaries(attempts: list[dict], changed: dict[int, list[str]]) -> list[dict]:
    """Marker strings found in the configuration of each round's child, by the source they came from."""
    result = []
    for number, attempt in enumerate(rounds(attempts), start=1):
        hits = {source: sorted({token for where in attempt["markers"].values() for token in where.get(source, [])})
                for source in CANARY_SOURCES}
        result.append({"round": number, "components": changed[number], "hits": hits})
    return result


def build() -> dict:
    prices = _load(RAW / "prices-2026-12-07.json")
    positions = dataset_positions()
    report: dict = {"generated_by": "agent-optimizer-anatomy: uv run python -m analysis.figures"}
    for run in ("run-a", "run-b"):
        derived = DERIVED / run
        attempts = _load(derived / "attempts.json")
        candidates = _load(derived / "candidates.json")
        costs = _load(derived / "costs.json")
        line = timeline(_load(RAW / run / "job.json"), _load(derived / "timeline.json"),
                        _load(derived / "blocks.json"), attempts, candidates)
        report[run.replace("-", "_")] = {
            "timeline": line,
            "coverage": coverage(candidates, attempts, positions),
            "agent_runs": agent_runs(line["batches"], costs, candidates),
            "costs": costs_chart(costs, prices),
        }
    run_a = _load(DERIVED / "run-a" / "attempts.json")
    changed = rewritten(run_a, DERIVED / "run-a" / "configs")
    report["run_a"]["component_lengths"] = component_lengths(run_a, changed)
    report["run_a"]["canaries"] = canaries(run_a, changed)
    report["judge_agreement"] = judge_agreement(_load(DERIVED / "run-a" / "judge.json"),
                                                _load(DERIVED / "run-b" / "judge.json"))
    report["holdout"] = {
        "run_a_validation": holdout_chart(_load(DERIVED / "run-a" / "validation-local.json")),
        "run_a_holdout": holdout_chart(_load(DERIVED / "run-a" / "holdout.json")),
        "run_b_holdout": holdout_chart(_load(DERIVED / "run-b" / "holdout.json")),
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=DERIVED / "figures.json")
    args = parser.parse_args()
    report = build()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
