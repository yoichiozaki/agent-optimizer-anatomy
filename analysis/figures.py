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
import re
import statistics
from pathlib import Path

from analysis.costs import STATIC_TOKENS, static_formula
from analysis.requests import load_jsonl
from analysis.timeline import _iso, _ts

ROOT = Path(__file__).resolve().parents[1]
DERIVED = ROOT / "data" / "derived"
RAW = ROOT / "data" / "raw"
DATASETS = ROOT / "datasets"
LOCAL_EVAL = DERIVED / "local-eval"

ACTIVE = ("generating", "evaluating")
STAGES = ("agent", "evaluation", "optimization")
CANARY_SOURCES = ("query", "tool_output", "ground_truth", "criteria")
FIELDS = ("decision", "violations", "reimbursable", "approver")
SCORES = ("task_adherence", *FIELDS)
REPORT_ID = re.compile(r"EXP-\d{4}-\d{4}")
# The cost page's worked example: two candidates, 20 rows, two evaluators.
COST_EXAMPLE = {"rows": 20, "candidates": 2, "evaluators": 2}
# Baseline accuracy on the first version of the data, and on the final one (two and three repeats).
CALIBRATION_TAGS = {"first": ("calib1-baseline-train", "calib1-baseline-val"),
                    "final": ("calib3-baseline-train-r2", "calib3-baseline-val-r3")}
# Round zoomed into in the session chart: the first round whose child was accepted.
ZOOM_ROUND = 4
# Request drawn as a sequence: the baseline's run of val-03 in the full evaluation (no tool errors).
TRACE_ROW = "val-03"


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


def cost_formula_example() -> dict:
    """Calls and per-call tokens of the cost page's worked example, from the formula used for the runs."""
    formula = static_formula(**COST_EXAMPLE, models={}, prices={"models": {}})
    return {**COST_EXAMPLE,
            "stages": {stage: {"calls": formula[stage]["calls"], "input_per_call": STATIC_TOKENS[stage][0],
                               "output_per_call": STATIC_TOKENS[stage][1]} for stage in STAGES}}


def dataset_sizes() -> dict[str, int]:
    return {split: sum(1 for line in (DATASETS / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()
                       if line.strip())
            for split in ("train", "validation", "holdout")}


def baseline_errors() -> dict:
    """Baseline exact-match rate before and after the boundary lines were added, and why amounts went wrong."""
    def exact(tag: str) -> dict:
        summary = _load(LOCAL_EVAL / f"{tag}.summary.json")
        return {"exact": summary["exact"], "runs": summary["runs"]}

    errors = _load(LOCAL_EVAL / "calib3-errors.json")
    if errors["tags"] != list(CALIBRATION_TAGS["final"]):
        raise ValueError(f"calib3-errors.json covers {errors['tags']}, not {CALIBRATION_TAGS['final']}")
    return {
        "sizes": dataset_sizes(),
        "accuracy": {version: {"train": exact(train), "validation": exact(validation)}
                     for version, (train, validation) in CALIBRATION_TAGS.items()},
        "runs": errors["runs"],
        "exact": errors["exact"],
        "wrong_by_field": errors["wrong_by_field"],
        "reimbursable_errors": errors["reimbursable_errors"],
    }


def startup(processes: list[dict]) -> dict:
    """How long processes took to start and to finish their batch, as the agent logged them."""
    seen, new_versions = set(), []
    for process in sorted(processes, key=lambda p: p["process_start"]):
        if process["agent_version"] not in seen:
            seen.add(process["agent_version"])
            new_versions.append(process["version_to_process_s"])
    first_request = [p["process_to_first_request_s"] for p in processes]
    by_size: dict[int, list[float]] = {}
    for process in processes:
        by_size.setdefault(process["requests"], []).append(process["batch_s"])
    return {"processes": len(processes), "new_versions": len(new_versions),
            "new_version_to_process_s": [min(new_versions), max(new_versions)],
            "process_to_first_request_s": [min(first_request), max(first_request)],
            "batch_s": {str(size): {"batches": len(values), "mean": round(statistics.mean(values), 1)}
                        for size, values in sorted(by_size.items())}}


def round_sessions(processes: list[dict], batch_list: list[dict], number: int) -> dict:
    """The processes behind one screening round and the full evaluation it led to, in seconds from the parent's start."""
    ordered = sorted(processes, key=lambda p: p["process_start"])
    first_of_version = {}
    for process in ordered:
        first_of_version.setdefault(process["agent_version"], process["process_id"])

    def process_of(batch: dict) -> dict:
        (match,) = [p for p in ordered if abs(_ts(p["first_request"]) - _ts(batch["start"])) < 1]
        return match

    parent = next(b for b in batch_list if b["kind"] == "parent" and b["round"] == number)
    child = next(b for b in batch_list if b["kind"] == "child" and b["round"] == number)
    steps = [("parent", parent), ("child", child)]
    if child["accepted"]:
        steps.append(("full", next(b for b in batch_list if b["kind"] == "full" and b["candidate"] == child["candidate"])))
    origin = _ts(process_of(parent)["process_start"])

    def since(value: str) -> float:
        return round(_ts(value) - origin, 1)

    sessions = []
    for kind, batch in steps:
        process = process_of(batch)
        sessions.append({"kind": kind, "agent_version": process["agent_version"], "requests": process["requests"],
                         "new_version": first_of_version[process["agent_version"]] == process["process_id"],
                         "version_created": since(process["version_created_at"]),
                         "process_start": since(process["process_start"]),
                         "first_request": since(process["first_request"]), "end": since(process["last_request_end"])})
    return {"round": number, "candidate": child["candidate"], "sessions": sessions}


def draft_versions(timelines: dict[str, dict], version_info: dict[str, dict], listing: list[dict]) -> dict:
    """Agent versions by creation time (minutes from run A's job), and the listing taken after both runs."""
    origin = _ts(timelines["run_a"]["created"])
    versions = sorted(({"version": name, "draft": bool(info["draft"]),
                        "created_min": _minutes(_ts(info["created_at"]), origin)}
                       for name, info in version_info.items()), key=lambda v: v["created_min"])
    return {
        "runs": {run: {"start_min": _minutes(_ts(t["created"]), origin), "end_min": t["end_min"]
                       + _minutes(_ts(t["created"]), origin)} for run, t in timelines.items()},
        "versions": versions,
        "listing": {"versions": len(listing), "drafts": sum(bool(v.get("draft")) for v in listing),
                    "active": sum(v.get("status") == "active" for v in listing)},
    }


def row_scores(run: Path, name: str = "baseline") -> dict:
    """Scores of each row in one candidate's full evaluation (results.json): task_adherence, the criteria, the mean."""
    for path in sorted((run / "files").glob("*/results.json")):
        doc = _load(path)
        if doc["name"] != name:
            continue
        rows = [{"row": task["taskName"], "scores": {s: task["scores"][s] for s in SCORES},
                 "composite": task["compositeScore"]} for task in doc["taskScores"]]
        for row in rows:
            if abs(statistics.mean(row["scores"].values()) - row["composite"]) > 1e-9:
                raise ValueError(f"{row['row']}: compositeScore is not the mean of its five scores")
        return {"candidate": name, "avg_score": round(doc["avgScore"], 3), "rows": rows}
    raise ValueError(f"no results.json for {name} in {run}")


def row_names() -> dict[str, str]:
    """Dataset row name by report ID (unique per row)."""
    return {entry["report_id"]: name for name, entry in _load(DATASETS / "answers.json").items()}


def _row_of(query: str, names: dict[str, str]) -> str:
    (report,) = set(REPORT_ID.findall(query))
    return names[report]


def screening_verdicts(run: Path, attempts: list[dict], candidates: list[dict]) -> list[dict]:
    """Each round's parent and child on the same rows: task_adherence passes against exact matches, and the verdict."""
    names = row_names()
    runs = []
    for path in sorted((run / "eval_runs").glob("*_minibatch_*.json")):
        doc = _load(path)
        items = doc["output_items"]
        runs.append({"version": doc["run"]["data_source"]["target"]["version"],
                     "rows": sorted(_row_of(item["datasource_item"]["query"], names) for item in items),
                     "passes": sum(any(r.get("name") == "task_adherence" and r.get("passed")
                                       for r in item.get("results") or []) for item in items)})
    accepted = {c["agent_version"] for c in candidates}
    result = []
    for number, attempt in enumerate(rounds(attempts), start=1):
        rows = sorted(attempt["screening"]["rows"])
        same = [r for r in runs if r["rows"] == rows]
        (child,) = [r for r in same if r["version"] == attempt["agent_version"]]
        (parent,) = [r for r in same if r["version"] != attempt["agent_version"]]
        size = len(rows)
        result.append({"round": number, "rows": attempt["screening"]["rows"],
                       "task_adherence": {"parent": parent["passes"], "child": child["passes"]},
                       "exact": {"parent": round(attempt["screening"]["parent_exact"] * size),
                                 "child": round(attempt["screening"]["exact"] * size)},
                       "accepted": attempt["agent_version"] in accepted})
    return result


def _config_folder(configs: Path, config_fp: str) -> Path:
    manifest = _load(configs / "manifest.json")
    (name,) = [name for name, entry in manifest.items() if entry["config_fp"] == config_fp]
    return configs / name


def instruction_sections(attempts: list[dict], candidates: list[dict], configs: Path, name: str = "candidate_3") -> dict:
    """Length of each 【…】 section of a candidate's instructions; the text before the first heading is the preamble."""
    version = next(c["agent_version"] for c in candidates if c["name"] == name)
    attempt = next(a for a in attempts if a["agent_version"] == version)
    text = (_config_folder(configs, attempt["config_fp"]) / "instructions.md").read_text(encoding="utf-8")
    text = text.removesuffix("\n")  # materialize_configs adds one newline to the served text
    if len(text) != attempt["sizes"]["instructions_chars"]:
        raise ValueError(f"{name}: {len(text)} characters on disk, {attempt['sizes']['instructions_chars']} served")
    starts = [m.start() for m in re.finditer(r"(?m)^【[^】\n]+】", text)]
    sections = [{"heading": None, "chars": starts[0]}]
    for begin, end in zip(starts, [*starts[1:], len(text)]):
        sections.append({"heading": text[begin + 1:text.index("】", begin)], "chars": end - begin})
    baseline = next(a for a in attempts if a["is_baseline"])
    return {"candidate": name, "chars": len(text), "baseline_chars": baseline["sizes"]["instructions_chars"],
            "sections": sections}


def _tool_lengths(folder: Path) -> dict[str, dict]:
    lengths = {}
    for tool in _load(folder / "tools.json"):
        function = tool.get("function") or tool
        properties = (function.get("parameters") or {}).get("properties") or {}
        lengths[function["name"]] = {"function": len(function.get("description") or ""),
                                     "parameters": sum(len(p.get("description") or "") for p in properties.values())}
    return lengths


def tool_descriptions(attempts: list[dict], changed: dict[int, list[str]], configs: Path) -> dict:
    """Function and parameter description lengths of each tool, as served, in the baseline and every tool round."""
    baseline = next(a for a in attempts if a["is_baseline"])
    before = _tool_lengths(_config_folder(configs, baseline["config_fp"]))
    tool_rounds = {number: attempt for number, attempt in enumerate(rounds(attempts), start=1)
                   if "tools" in changed[number]}
    after = {number: _tool_lengths(_config_folder(configs, attempt["config_fp"]))
             for number, attempt in tool_rounds.items()}
    schema_changed = any("schema" in parts for attempt in attempts
                         for parts in ((attempt["changes"].get("tools") or {}).values()))
    return {"tools": [{"tool": name, "baseline": lengths,
                       "rewrites": [{"round": number, **after[number][name]} for number in after]}
                      for name, lengths in before.items()],
            "schema_changed": schema_changed}


def tokens_per_call(costs: dict, requests: list[dict], round_count: int) -> dict:
    """Tokens per call by role, against the cost page's assumptions.

    The job reports calls only for the agent. task_adherence calls are counted in the eval runs; the criteria are
    taken as four calls per evaluated row, and reflection as one call per round. Both are assumptions.
    """
    def stage(name: str) -> list[dict]:
        return [m for m in costs["measured"] if m["stage"] == name]

    (agent,) = stage("agent")
    judge = costs["judge_calls_in_eval_runs"]
    evaluation_in = sum(m["input_tokens"] for m in stage("evaluation"))
    evaluation_out = sum(m["output_tokens"] for m in stage("evaluation"))
    optimization_in = sum(m["input_tokens"] for m in stage("optimization"))
    optimization_out = sum(m["output_tokens"] for m in stage("optimization"))

    def per_call(calls: int, input_tokens: int, output_tokens: int, assumed_calls: bool) -> dict:
        return {"calls": calls, "calls_assumed": assumed_calls,
                "input": round(input_tokens / calls), "output": round(output_tokens / calls)}

    calls = [r["model_calls"] for r in requests]
    return {
        "assumed": {name: {"input": tokens[0], "output": tokens[1]} for name, tokens in STATIC_TOKENS.items()},
        "measured": {
            "agent": {**per_call(agent["calls"], agent["input_tokens"], agent["output_tokens"], False),
                      "cached_share": round(agent["cached_tokens"] / agent["input_tokens"], 3)},
            "task_adherence": per_call(judge["calls"], judge["input_tokens"], judge["output_tokens"], False),
            "criteria": per_call(judge["calls"] * len(FIELDS), evaluation_in - judge["input_tokens"],
                                 evaluation_out - judge["output_tokens"], True),
            "optimization": per_call(round_count, optimization_in, optimization_out, True),
        },
        "model_calls_per_run": {"mean": round(statistics.mean(calls), 2), "min": min(calls), "max": max(calls)},
    }


def sample_trace(events: list[dict], requests: list[dict], version: str, row: str = TRACE_ROW) -> dict:
    """One request as the agent logged it: each model call with the tool calls it asked for."""
    (request,) = [r for r in requests if r["row"] == row and r["agent_version"] == version]
    mine = [e for e in events if (e.get("response_id") or e.get("request_id")) == request["key"]]
    calls = [{"round": e["round"], "input_tokens": e["input_tokens"], "output_tokens": e["output_tokens"], "tools": []}
             for e in mine if e.get("event") == "model_call"]
    by_round = {c["round"]: c for c in calls}
    for event in mine:
        if event.get("event") == "tool_call":
            by_round[event["round"]]["tools"].append({"tool": event["tool"], "arguments": event.get("arguments") or {},
                                                      "result_chars": event.get("result_chars")})
    return {"row": row, "agent_version": version, "exact": request["exact"],
            "seconds": round(_ts(request["end"]) - _ts(request["start"]), 1), "model_calls": calls,
            "answer_lines": [line for line in (request["answer"] or "").splitlines()
                             if line.split(":")[0].strip() in ("判定", "違反明細", "精算可能額", "承認者")][-4:]}


def build() -> dict:
    prices = _load(RAW / "prices-2026-12-07.json")
    positions = dataset_positions()
    report: dict = {"generated_by": "agent-optimizer-anatomy: uv run python -m analysis.figures"}
    timelines = {}
    for run in ("run-a", "run-b"):
        derived = DERIVED / run
        attempts = _load(derived / "attempts.json")
        candidates = _load(derived / "candidates.json")
        costs = _load(derived / "costs.json")
        line = timeline(_load(RAW / run / "job.json"), _load(derived / "timeline.json"),
                        _load(derived / "blocks.json"), attempts, candidates)
        timelines[run.replace("-", "_")] = line
        report[run.replace("-", "_")] = {
            "timeline": line,
            "coverage": coverage(candidates, attempts, positions),
            "agent_runs": agent_runs(line["batches"], costs, candidates),
            "costs": costs_chart(costs, prices),
        }
    run_a = _load(DERIVED / "run-a" / "attempts.json")
    candidates_a = _load(DERIVED / "run-a" / "candidates.json")
    configs_a = DERIVED / "run-a" / "configs"
    timeline_a = _load(DERIVED / "run-a" / "timeline.json")
    requests_a = load_jsonl(DERIVED / "run-a" / "requests.jsonl")
    changed = rewritten(run_a, configs_a)
    report["run_a"]["component_lengths"] = component_lengths(run_a, changed)
    report["run_a"]["canaries"] = canaries(run_a, changed)
    report["run_a"]["startup"] = startup(timeline_a["processes"])
    report["run_a"]["round_sessions"] = round_sessions(timeline_a["processes"], timelines["run_a"]["batches"],
                                                       ZOOM_ROUND)
    report["run_a"]["row_scores"] = row_scores(RAW / "run-a")
    report["run_a"]["screening_verdicts"] = screening_verdicts(RAW / "run-a", run_a, candidates_a)
    report["run_a"]["instruction_sections"] = instruction_sections(run_a, candidates_a, configs_a)
    report["run_a"]["tool_descriptions"] = tool_descriptions(run_a, changed, configs_a)
    report["run_a"]["tokens_per_call"] = tokens_per_call(_load(DERIVED / "run-a" / "costs.json"), requests_a,
                                                         len(rounds(run_a)))
    baseline_version = next(c["agent_version"] for c in candidates_a if c["name"] == "baseline")
    report["run_a"]["sample_trace"] = sample_trace(load_jsonl(RAW / "run-a" / "agent_events.jsonl"), requests_a,
                                                   baseline_version)
    report["cost_formula_example"] = cost_formula_example()
    report["baseline_errors"] = baseline_errors()
    report["draft_versions"] = draft_versions(timelines, _load(DERIVED / "run-b" / "timeline.json")["versions"],
                                              _load(RAW / "run-b" / "agent_versions.json"))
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
