"""Run the agent in-process on one dataset split and score the answers deterministically.

It uses the same code as the hosted agent (config_bundle, agent_loop, tools), so a
config folder can be checked without deploying it: the baseline for difficulty
calibration, or a candidate downloaded after a run for the held-out check.

Usage:
  uv run python -m scripts.run_local_eval --split validation --tag baseline-val
  uv run python -m scripts.run_local_eval --split holdout --tag cand-x --config-dir data/raw/run-a/configs --candidate cand_x
  add --fake to exercise the pipeline without calling any model
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from anatomy.scoring import score

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "src" / "expense-review-agent"
sys.path.insert(0, str(AGENT_DIR))


def _prepare_env(config_dir: Path, candidate: str | None) -> None:
    os.environ["OPTIMIZATION_LOCAL_DIR"] = str(config_dir.resolve())
    for name in ("OPTIMIZATION_CONFIG", "OPTIMIZATION_RESOLVE_ENDPOINT", "OPTIMIZATION_CANDIDATE_ID"):
        os.environ.pop(name, None)
    if candidate:
        os.environ["OPTIMIZATION_CANDIDATE_ID"] = candidate


def _client(fake: bool):
    if fake:
        from fake_model import FakeResponsesClient

        return FakeResponsesClient()
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    endpoint = os.environ.get("FOUNDRY_PROJECT_ENDPOINT")
    if not endpoint:
        raise SystemExit("Set FOUNDRY_PROJECT_ENDPOINT (see `azd env get-values`).")
    return AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential()).get_openai_client().responses


def summarize(results: list[dict]) -> dict:
    fields = ("decision", "violations", "reimbursable_jpy", "approver")
    ok = [r for r in results if "error" not in r]
    by_scenario: dict[str, list[bool]] = defaultdict(list)
    for r in ok:
        by_scenario[r["scenario"]].append(r["exact"])
    return {
        "runs": len(results),
        "errors": len(results) - len(ok),
        "exact": round(sum(r["exact"] for r in ok) / max(len(ok), 1), 4),
        "fields": {f: round(sum(r["fields"][f] for r in ok) / max(len(ok), 1), 4) for f in fields},
        "by_scenario": {k: round(sum(v) / len(v), 3) for k, v in sorted(by_scenario.items())},
        "mean_input_tokens": round(sum(r["usage"]["input_tokens"] for r in ok) / max(len(ok), 1), 1),
        "mean_output_tokens": round(sum(r["usage"]["output_tokens"] for r in ok) / max(len(ok), 1), 1),
        "mean_rounds": round(sum(r["rounds"] for r in ok) / max(len(ok), 1), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", required=True, choices=("train", "validation", "holdout"))
    parser.add_argument("--tag", required=True)
    parser.add_argument("--config-dir", type=Path, default=AGENT_DIR / ".agent_configs")
    parser.add_argument("--candidate")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--fake", action="store_true")
    args = parser.parse_args()

    _prepare_env(args.config_dir, args.candidate)
    import expense_tools
    from agent_loop import AgentLoop, ToolExecutor
    from config_bundle import load_bundle
    from observe import Observer

    events: list[dict] = []
    observer = Observer(stdout=False, capture=events, sink=False)
    bundle = load_bundle(observer)
    client = _client(args.fake)
    executor = ToolExecutor(expense_tools.TOOLS, bundle.skills, observer)
    rows = [json.loads(line) for line in (ROOT / "datasets" / f"{args.split}.jsonl").read_text(encoding="utf-8").splitlines()]
    answers = json.loads((ROOT / "datasets" / "answers.json").read_text(encoding="utf-8"))

    def run_one(row: dict, repeat: int) -> dict:
        token = observer.bind_request(row=row["name"], repeat=repeat)
        started = time.perf_counter()
        base = {"row": row["name"], "repeat": repeat, "scenario": answers[row["name"]]["scenario"]}
        try:
            loop = AgentLoop(client=client, model=bundle.model, instructions=bundle.composed_instructions,
                             tools=bundle.responses_tools, temperature=bundle.temperature, executor=executor,
                             observer=observer)
            result = loop.run(row["query"])
        except Exception as exc:
            return {**base, "error": repr(exc)[:500]}
        finally:
            observer.reset_request(token)
        graded = score(answers[row["name"]]["expected"], result.text)
        return {**base, "answer": result.text, **graded, "usage": vars(result.usage), "rounds": result.rounds,
                "tools_used": result.tools_used, "stop_reason": result.stop_reason,
                "elapsed_s": round(time.perf_counter() - started, 2)}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_one, row, r) for r in range(args.repeat) for row in rows]
        results = [future.result() for future in futures]

    out = ROOT / "data" / "derived" / "local-eval"
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"{args.tag}.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for result in results:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
    with (out / f"{args.tag}.events.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
    summary = {"tag": args.tag, "split": args.split, "source": bundle.source, "candidate": args.candidate,
               "fingerprints": bundle.fingerprints, "fake": args.fake, **summarize(results)}
    (out / f"{args.tag}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                                  encoding="utf-8", newline="\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
