"""Turn agent-side observation events into per-request and per-configuration tables.

Each request is mapped to its dataset row through the report ID (unique per row),
scored deterministically, and grouped into consecutive blocks that ran the same
configuration. A block's size and split composition is what distinguishes a
screening batch from a full evaluation.

Usage:
  uv run python -m analysis.requests --events data/raw/run-a/agent_events.jsonl --out data/derived/run-a
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from anatomy.scoring import score

ROOT = Path(__file__).resolve().parents[1]
REQUEST_EVENTS = {"request_start", "model_call", "tool_call", "skill_load", "request_end", "request_error"}


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _request_key(event: dict) -> str | None:
    return event.get("response_id") or event.get("request_id")


def build_requests(events: list[dict], answers: dict) -> list[dict]:
    by_report = {record["report_id"]: record for record in answers.values()}
    processes = {e["process_id"]: e for e in events if e.get("event") == "process_start"}
    requests: dict[str, dict] = {}
    for event in events:
        key = _request_key(event)
        kind = event.get("event")
        if not key or kind not in REQUEST_EVENTS:
            continue
        entry = requests.setdefault(key, {"key": key, "tools": [], "skills": [], "model_calls": 0})
        if kind == "request_start":
            process = processes.get(event.get("process_id"), {})
            entry.update({
                "start": event["ts"],
                "process_id": event.get("process_id"),
                "agent_version": event.get("agent_version"),
                "config_fp": event.get("config_fp"),
                "report_id": event.get("report_id"),
                "session_header": event.get("session_header"),
                "process_env_values": process.get("env_values") or {},
            })
        elif kind == "model_call":
            entry["model_calls"] += 1
        elif kind == "tool_call":
            entry["tools"].append({"tool": event.get("tool"), "arguments": event.get("arguments"),
                                   "error": event.get("error")})
        elif kind == "skill_load":
            entry["skills"].append(event.get("skill"))
        elif kind == "request_end":
            entry.update({
                "end": event["ts"],
                "answer": event.get("answer") or event.get("payload_answer"),
                "rounds": event.get("rounds"),
                "input_tokens": event.get("usage_input_tokens"),
                "output_tokens": event.get("usage_output_tokens"),
            })
        else:
            entry["error"] = event.get("error")

    rows = []
    for entry in requests.values():
        record = by_report.get(entry.get("report_id"))
        if record:
            entry.update({"row": record["name"], "split": record["split"], "scenario": record["scenario"]})
            if entry.get("answer") is not None:
                graded = score(record["expected"], entry["answer"])
                entry.update({"exact": graded["exact"], "fields": graded["fields"]})
        rows.append(entry)
    return sorted(rows, key=lambda r: r.get("start") or "")


def _summarize(reqs: list[dict]) -> dict:
    scored = [r["exact"] for r in reqs if "exact" in r]
    return {
        "size": len(reqs),
        "distinct_rows": len({r.get("row") for r in reqs}),
        "splits": dict(Counter(r.get("split", "?") for r in reqs)),
        "agent_versions": sorted({str(r.get("agent_version")) for r in reqs}),
        "processes": len({r.get("process_id") for r in reqs}),
        "exact_rate": round(sum(scored) / len(scored), 3) if scored else None,
    }


def blocks(requests: list[dict]) -> list[dict]:
    """Group consecutive requests that ran the same configuration in the same process.

    Every batch the service sent (a screening minibatch or a full evaluation) arrived
    in its own session, which the platform serves from a fresh process.
    """
    grouped: list[tuple[tuple, list[dict]]] = []
    for request in requests:
        key = (request.get("config_fp"), request.get("process_id"))
        if grouped and grouped[-1][0] == key:
            grouped[-1][1].append(request)
        else:
            grouped.append((key, [request]))
    return [
        {"config_fp": key[0], "process_id": key[1], "start": reqs[0].get("start"),
         "end": reqs[-1].get("end") or reqs[-1].get("start"), "rows": [r.get("row") for r in reqs], **_summarize(reqs)}
        for key, reqs in grouped
    ]


def configs(requests: list[dict]) -> list[dict]:
    grouped: dict[str | None, list[dict]] = defaultdict(list)
    for request in requests:
        grouped[request.get("config_fp")].append(request)
    summary = [{"config_fp": fp, "first": min(r.get("start") or "" for r in reqs), **_summarize(reqs)}
               for fp, reqs in grouped.items()]
    return sorted(summary, key=lambda s: s["first"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    answers = json.loads((ROOT / "datasets" / "answers.json").read_text(encoding="utf-8"))
    requests = build_requests(load_jsonl(args.events), answers)
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "requests.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for request in requests:
            handle.write(json.dumps(request, ensure_ascii=False) + "\n")
    payload = {"blocks": blocks(requests), "configs": configs(requests)}
    (args.out / "blocks.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8", newline="\n")
    for block in payload["blocks"]:
        print(f"{block['start']}  fp={block['config_fp']}  n={block['size']:>3}  {block['splits']}  "
              f"exact={block['exact_rate']}")


if __name__ == "__main__":
    main()
