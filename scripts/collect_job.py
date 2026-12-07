"""Record an optimization job from the service side.

  poll     : snapshot the job and its candidates every few seconds until it ends
  versions : record agent versions (drafts included) as they appear until the job ends
  final    : save the job, every candidate (with mutations and files such as results.json),
             the agent versions, and every run of the job's eval (baseline, candidate_N,
             minibatch_N) with its per-row output

Usage:
  uv run python -m scripts.collect_job poll     <job_id> --run run-a
  uv run python -m scripts.collect_job versions <job_id> --run run-a --agent expense-review-agent
  uv run python -m scripts.collect_job final    <job_id> --run run-a --agent expense-review-agent
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from scripts.foundry import Foundry
from scripts.redact import redact

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"succeeded", "completed", "failed", "cancelled", "canceled", "skipped"}
MAX_POLL_ERRORS = 30


def _dump(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(redact(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def poll(api: Foundry, job_id: str, out: Path, interval: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    errors = 0
    with (out / "poll.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
        while True:
            observed = datetime.now(timezone.utc).isoformat(timespec="seconds")
            try:
                job = api.get_json(f"/agent_optimization_jobs/{job_id}")
                candidates = api.list_all(f"/agent_optimization_jobs/{job_id}/candidates", limit=100, order="asc")
            except Exception as exc:  # a transient failure must not end a long recording
                errors += 1
                handle.write(json.dumps({"observed_at": observed, "error": repr(exc)[:500]}) + "\n")
                handle.flush()
                print(f"{observed} poll error {errors}: {exc!r}"[:300], flush=True)
                if errors >= MAX_POLL_ERRORS:
                    raise
                time.sleep(interval)
                continue
            errors = 0
            handle.write(json.dumps(redact({"observed_at": observed, "job": job, "candidates": candidates}),
                                    ensure_ascii=False) + "\n")
            handle.flush()
            states = ",".join(f"{c.get('name')}={c.get('status')}" for c in candidates)
            print(f"{observed} {job.get('status')} {states}", flush=True)
            if job.get("status") in TERMINAL:
                return
            time.sleep(interval)


def poll_versions(api: Foundry, job_id: str, agent: str, out: Path, interval: float) -> None:
    """Record agent versions, drafts included, until the job ends. Each new version is saved in full once."""
    out.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    errors = 0
    with (out / "agent_versions.poll.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
        while True:
            observed = datetime.now(timezone.utc).isoformat(timespec="seconds")
            try:
                status = api.get_json(f"/agent_optimization_jobs/{job_id}").get("status")
                versions = api.list_all(f"/agents/{agent}/versions", limit=100, include_drafts="true")
                for version in versions:
                    name = version.get("version")
                    if name in seen:
                        continue
                    detail = api.get_json(f"/agents/{agent}/versions/{name}")
                    handle.write(json.dumps(redact({"observed_at": observed, "first_seen": name, "detail": detail}),
                                            ensure_ascii=False) + "\n")
                    seen.add(name)
                    print(f"{observed} new version {name} draft={detail.get('draft')}", flush=True)
                handle.write(json.dumps({"observed_at": observed, "job_status": status,
                                         "versions": [v.get("version") for v in versions]}) + "\n")
                handle.flush()
                errors = 0
            except Exception as exc:  # a transient failure must not end a long recording
                errors += 1
                print(f"{observed} versions poll error {errors}: {exc!r}"[:300], flush=True)
                if errors >= MAX_POLL_ERRORS:
                    raise
                time.sleep(interval)
                continue
            if status in TERMINAL:
                return
            time.sleep(interval)


def _eval_client():
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    client = AIProjectClient(endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=DefaultAzureCredential())
    return client.get_openai_client()


def save_eval_runs(eval_id: str, out: Path) -> int:
    """Every run of the job's eval (baseline, candidate_N, minibatch_N) with its per-row output items."""
    client = _eval_client()
    runs = sorted(client.evals.runs.list(eval_id=eval_id, limit=100), key=lambda r: r.created_at)
    for run in runs:
        items = [item.model_dump(mode="json") for item in
                 client.evals.runs.output_items.list(eval_id=eval_id, run_id=run.id)]
        _dump(out / "eval_runs" / f"{run.created_at}_{run.name}.json", {"run": run.model_dump(mode="json"),
                                                                       "output_items": items})
    return len(runs)


def final(api: Foundry, job_id: str, out: Path, agent: str | None) -> None:
    job = api.get_json(f"/agent_optimization_jobs/{job_id}")
    _dump(out / "job.json", job)
    listed = api.list_all(f"/agent_optimization_jobs/{job_id}/candidates", limit=100, order="asc", expand="mutations")
    _dump(out / "candidates.json", listed)
    eval_ids = set()
    for summary in listed:
        candidate_id = summary["candidate_id"]
        detail = api.get_json(f"/agent_optimization_jobs/{job_id}/candidates/{candidate_id}")
        _dump(out / "candidates" / f"{candidate_id}.json", detail)
        for entry in detail.get("files") or []:
            response = api.request("GET", f"/agent_optimization_jobs/{job_id}/files",
                                   params={"path": entry["path"], "candidate_id": candidate_id})
            target = out / "files" / candidate_id / entry["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                target.write_text(redact(response.content.decode("utf-8")), encoding="utf-8", newline="\n")
            except UnicodeDecodeError:
                target.write_bytes(response.content)
        if (detail.get("evaluation") or {}).get("eval_id"):
            eval_ids.add(detail["evaluation"]["eval_id"])
    if agent:
        versions = api.list_all(f"/agents/{agent}/versions", limit=100, include_drafts="true")
        _dump(out / "agent_versions.json", [api.get_json(f"/agents/{agent}/versions/{v['version']}") for v in versions])
    # One eval per job holds every batch the judge scored: baseline, candidate_N, and minibatch_N.
    for eval_id in sorted(eval_ids):
        print(f"saved {save_eval_runs(eval_id, out)} eval runs of {eval_id}")
    print(f"saved {len(listed)} candidates to {out}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("poll", "versions", "final"))
    parser.add_argument("job_id")
    parser.add_argument("--run", required=True, help="folder name under data/raw")
    parser.add_argument("--agent", help="deployed agent name, to save its versions")
    parser.add_argument("--interval", type=float, default=10.0)
    args = parser.parse_args()
    api = Foundry()
    out = ROOT / "data" / "raw" / args.run
    if args.mode == "poll":
        poll(api, args.job_id, out, args.interval)
    elif args.mode == "versions":
        if not args.agent:
            raise SystemExit("--agent is required for versions")
        poll_versions(api, args.job_id, args.agent, out, args.interval)
    else:
        final(api, args.job_id, out, args.agent)


if __name__ == "__main__":
    main()
