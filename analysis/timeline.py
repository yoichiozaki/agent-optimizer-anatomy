"""Timeline of a run: job states, draft versions, processes, and batches.

Usage:
  uv run python -m analysis.timeline --run data/raw/run-a --out data/derived/run-a
"""

from __future__ import annotations

import argparse
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from analysis.requests import load_jsonl


def _ts(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


def _iso(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def job_states(poll: list[dict]) -> list[dict]:
    changes, previous = [], None
    for record in poll:
        if "job" not in record:
            continue
        state = {"job": record["job"].get("status"),
                 "candidates": {c.get("name"): c.get("status") for c in record.get("candidates") or []}}
        if state != previous:
            changes.append({"observed_at": record["observed_at"], **state})
            previous = state
    return changes


def versions(version_poll: list[dict]) -> dict[str, dict]:
    found = {}
    for record in version_poll:
        detail = record.get("detail")
        if not detail:
            continue
        env = (detail.get("definition") or {}).get("environment_variables") or {}
        found[detail["version"]] = {"created_at": _iso(_ts(detail.get("created_at"))), "draft": detail.get("draft"),
                                    "candidate_id": env.get("OPTIMIZATION_CANDIDATE_ID")}
    return found


def processes(events: list[dict], version_info: dict[str, dict]) -> list[dict]:
    starts = {e["process_id"]: e for e in events if e.get("event") == "process_start"}
    resolver_ms = {e["process_id"]: e.get("elapsed_ms") for e in events
                   if e.get("event") == "resolver_http" and e.get("process_id")}
    requests: dict[str, list[dict]] = {}
    for event in events:
        if event.get("event") in ("request_start", "request_end") and event.get("process_id"):
            requests.setdefault(event["process_id"], []).append(event)
    rows = []
    for process_id, start in sorted(starts.items(), key=lambda item: item[1]["ts"]):
        own = requests.get(process_id, [])
        begun = [e["ts"] for e in own if e["event"] == "request_start"]
        ended = [e["ts"] for e in own if e["event"] == "request_end"]
        created = (version_info.get(start.get("agent_version")) or {}).get("created_at")
        rows.append({
            "process_id": process_id,
            "agent_version": start.get("agent_version"),
            "session": (start.get("env_values") or {}).get("FOUNDRY_AGENT_SESSION_ID"),
            "version_created_at": created,
            "process_start": start["ts"],
            "resolver_ms": resolver_ms.get(process_id),
            "first_request": min(begun) if begun else None,
            "last_request_end": max(ended) if ended else None,
            "requests": len(begun),
            "version_to_process_s": round(_ts(start["ts"]) - _ts(created), 1) if created else None,
            "process_to_first_request_s": round(_ts(min(begun)) - _ts(start["ts"]), 1) if begun else None,
            "batch_s": round(_ts(max(ended)) - _ts(min(begun)), 1) if begun and ended else None,
        })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    version_poll = args.run / "agent_versions.poll.jsonl"
    version_info = versions(load_jsonl(version_poll)) if version_poll.exists() else {}
    process_rows = processes(load_jsonl(args.run / "agent_events.jsonl"), version_info)
    resolver = sorted(r["resolver_ms"] for r in process_rows if r["resolver_ms"] is not None)
    report = {
        "job_states": job_states(load_jsonl(args.run / "poll.jsonl")),
        "versions": version_info,
        "processes": process_rows,
        "resolver_ms": {"calls": len(resolver), "min": resolver[0], "median": statistics.median(resolver),
                        "max": resolver[-1]} if resolver else {},
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "timeline.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
    for state in report["job_states"]:
        print(state["observed_at"], state["job"], state["candidates"])
    for row in report["processes"]:
        print(f"{row['process_start']}  {row['agent_version']:<22}  n={row['requests']:>2}  "
              f"version->process={row['version_to_process_s']}s  process->request={row['process_to_first_request_s']}s  "
              f"batch={row['batch_s']}s")


if __name__ == "__main__":
    main()
