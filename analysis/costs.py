"""Model calls, tokens, and cost per stage, against the static formula and the estimate API.

Usage:
  uv run python -m analysis.costs --run data/raw/run-a --prices data/raw/prices-2026-12-07.json \
      --rows 12 --candidates 3 --evaluators 1 --out data/derived/run-a
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from analysis.requests import load_jsonl

# Static per-call token assumptions from the Learn cost page.
STATIC_TOKENS = {"agent": (2_000, 400), "evaluation": (3_000, 120), "optimization": (6_000, 2_000)}
# The cost page gives no reflection count ("determined by the optimization algorithm"); its worked
# example has 12 reflection calls for 2 candidates, so the static estimate assumes 6 per candidate.
REFLECTIONS_PER_CANDIDATE = 6
# Hosted agent container compute, from https://azure.microsoft.com/pricing/details/foundry-agent-service/
# (checked 2026-12-07), and the container size and idle timeout in azure.yaml.
HOSTED_USD_PER_VCPU_HOUR = 0.0994
HOSTED_USD_PER_GIB_HOUR = 0.0118
CONTAINER_VCPU, CONTAINER_GIB, IDLE_TIMEOUT_S = 0.5, 1.0, 120


def price_of(prices: dict, model: str | None) -> dict | None:
    """Price entry for a deployment name or a versioned model name such as gpt-5.4-mini-2026-03-17."""
    if not model:
        return None
    for name, entry in prices["models"].items():
        if model == name or re.fullmatch(re.escape(name) + r"-\d{4}-\d{2}-\d{2}", model):
            return entry
    return None


def cost_jpy(entry: dict | None, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float | None:
    if entry is None:
        return None
    uncached = max(input_tokens - cached_tokens, 0)
    cached_price = entry.get("cached_input_jpy", entry["input_jpy"])
    return round((uncached * entry["input_jpy"] + cached_tokens * cached_price
                  + output_tokens * entry["output_jpy"]) / 1_000_000, 2)


def static_formula(rows: int, candidates: int, evaluators: int, models: dict[str, str], prices: dict) -> dict:
    calls = {
        "agent": (1 + candidates) * rows,
        "evaluation": (1 + candidates) * rows * evaluators,
        "optimization": REFLECTIONS_PER_CANDIDATE * candidates,
    }
    result = {}
    for stage, count in calls.items():
        prompt, completion = STATIC_TOKENS[stage]
        entry = price_of(prices, models.get(stage))
        result[stage] = {"calls": count, "input_tokens": count * prompt, "output_tokens": count * completion,
                         "cost_jpy": cost_jpy(entry, count * prompt, count * completion)}
    return result


def measured(job: dict, prices: dict, models: dict[str, str]) -> list[dict]:
    """Token usage the job reports per stage and model, priced. The agent stage carries no model name."""
    result = (job.get("result") or {})
    calls = {(m.get("stage"), m.get("model")): m.get("call_count") for m in result.get("latency_metrics") or []}
    rows = []
    for usage in result.get("token_usage") or []:
        key = (usage.get("stage"), usage.get("model"))
        input_tokens = usage.get("input_tokens") or 0
        output_tokens = usage.get("output_tokens") or 0
        cached = usage.get("cached_tokens") or 0
        priced_as = key[1] or models.get(key[0])
        rows.append({
            "stage": key[0], "model": key[1], "priced_as": priced_as, "calls": calls.get(key),
            "input_tokens": input_tokens, "output_tokens": output_tokens, "cached_tokens": cached,
            "reasoning_tokens": usage.get("reasoning_tokens") or 0,
            "cost_jpy": cost_jpy(price_of(prices, priced_as), input_tokens, output_tokens, cached),
        })
    return rows


def judge_calls(run: Path) -> dict:
    """task_adherence calls seen in the job's eval runs: one per output item, with the judge's own tokens."""
    items = [item for path in sorted((run / "eval_runs").glob("*.json"))
             for item in json.loads(path.read_text(encoding="utf-8"))["output_items"]]
    usage = [((result.get("properties") or {}).get("prompt_tokens") or 0,
              (result.get("properties") or {}).get("completion_tokens") or 0)
             for item in items for result in item.get("results") or []]
    return {"eval_runs": len(list((run / "eval_runs").glob("*.json"))), "calls": len(usage),
            "input_tokens": sum(u[0] for u in usage), "output_tokens": sum(u[1] for u in usage)}


def hosted_compute(events: list[dict], prices: dict) -> dict:
    """Container time per session, from process start to its last response plus the idle timeout.

    An estimate from observed times, not a bill: the job result reports no compute.
    """
    from analysis.timeline import _ts, processes

    sessions = [p for p in processes(events, {}) if p["last_request_end"]]
    seconds = sum(_ts(p["last_request_end"]) - _ts(p["process_start"]) + IDLE_TIMEOUT_S for p in sessions)
    usd = seconds / 3600 * (CONTAINER_VCPU * HOSTED_USD_PER_VCPU_HOUR + CONTAINER_GIB * HOSTED_USD_PER_GIB_HOUR)
    jpy_per_usd = next(e["input_jpy"] / e["input_usd"] for e in prices["models"].values() if e.get("input_usd"))
    return {"sessions": len(sessions), "seconds": round(seconds), "vcpu": CONTAINER_VCPU, "gib": CONTAINER_GIB,
            "cost_usd": round(usd, 4), "cost_jpy": round(usd * jpy_per_usd, 1)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--prices", type=Path, required=True)
    parser.add_argument("--rows", type=int, required=True, help="rows in the full-evaluation set")
    parser.add_argument("--candidates", type=int, required=True)
    parser.add_argument("--evaluators", type=int, default=1)
    parser.add_argument("--agent-model", default="gpt-4.1-mini")
    parser.add_argument("--eval-model", default="gpt-5.4-mini")
    parser.add_argument("--optimize-model", default="gpt-5.4")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    prices = json.loads(args.prices.read_text(encoding="utf-8"))
    job = json.loads((args.run / "job.json").read_text(encoding="utf-8"))
    estimate_path = args.run / "estimate.json"
    models = {"agent": args.agent_model, "evaluation": args.eval_model, "optimization": args.optimize_model}
    report = {
        "static_formula": static_formula(args.rows, args.candidates, args.evaluators, models, prices),
        "estimate_api": json.loads(estimate_path.read_text(encoding="utf-8")) if estimate_path.exists() else None,
        "measured": measured(job, prices, models),
        "judge_calls_in_eval_runs": judge_calls(args.run) if (args.run / "eval_runs").is_dir() else None,
        "hosted_compute_estimate": hosted_compute(load_jsonl(args.run / "agent_events.jsonl"), prices)
        if (args.run / "agent_events.jsonl").exists() else None,
        "prices": {"date": prices["date"], "region": prices["region"]},
    }
    report["measured_total_jpy"] = round(sum(r["cost_jpy"] or 0 for r in report["measured"]), 2)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "costs.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8", newline="\n")
    print(json.dumps({k: report[k] for k in ("static_formula", "measured", "judge_calls_in_eval_runs",
                                              "hosted_compute_estimate", "measured_total_jpy")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
