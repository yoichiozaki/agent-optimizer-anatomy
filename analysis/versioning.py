"""Which code and which baseline each run scored, for the article's chapter on version control.

A version records its code only as the SHA-256 of the zip azd uploaded (content_hash).
This matches each version's zip (data/raw/agent-code.json, from scripts.agent_code) to the
commits that touched the agent folder, attributes the draft versions to their jobs, and
compares the baseline each run actually loaded: Run A's drafts got it from the Resolver,
Run B's version 4 read the files in its own container. It also records metadata.yaml as
written and as azd rewrote it on the first submission (commit 014b09d).

Usage:
  uv run python -m analysis.versioning --out data/derived/versioning.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis.baseline_files import AS_WRITTEN
from analysis.requests import load_jsonl

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
DERIVED = ROOT / "data" / "derived"
AGENT = "src/expense-review-agent"
METADATA = f"{AGENT}/.agent_configs/baseline/metadata.yaml"
# The commit that recorded azd's rewrite of metadata.yaml on the first submission.
REWRITTEN = "014b09d"
RUNS = ("run-a", "run-b")
JST = timezone(timedelta(hours=9))


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def git_bytes(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def jst(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, JST).isoformat(timespec="seconds")


def short_sha(text: str) -> str:
    """The agent's fingerprint of a file: SHA-256 of its text, 12 hex digits (observe.sha256)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def agent_commits() -> list[dict]:
    lines = git("log", "--reverse", "--format=%H%x09%cI%x09%s", "--", AGENT).splitlines()
    commits = []
    for line in lines:
        sha, committed, subject = line.split("\t", 2)
        files = {}
        for path in git("ls-tree", "-r", "--name-only", sha, "--", AGENT).split():
            files[path[len(AGENT) + 1:]] = hashlib.sha256(git_bytes("show", f"{sha}:{path}")).hexdigest()
        commits.append({"sha": sha[:7], "committed_at": committed, "subject": subject, "files": files})
    return commits


def match_code(entries: list[dict], commits: list[dict]) -> dict:
    """The commits whose tracked files have the same content as the zip, and what differs besides."""
    shipped = {e["path"]: e["sha256"] for e in entries}
    matches, extra = [], {}
    for commit in commits:
        tracked = commit["files"]
        if all(shipped[path] == digest for path, digest in tracked.items() if path in shipped):
            matches.append(commit["sha"])
            extra = {"not_tracked": sorted(set(shipped) - set(tracked)),
                     "tracked_not_shipped": sorted(set(tracked) - set(shipped))}
    return {"same_tracked_content_as": matches, **extra}


def versions(code: dict, commits: list[dict]) -> list[dict]:
    defined = {}
    for run in RUNS:
        for item in json.loads((RAW / run / "agent_versions.json").read_text(encoding="utf-8")):
            defined[str(item["version"])] = item
    shipped = {v["version"]: v for v in code["versions"]}
    rows = []
    for name in sorted((v for v in defined if not v.startswith("draft-")), key=int):
        item = defined[name]
        content_hash = item["definition"]["code_configuration"]["content_hash"]
        zip_record = shipped[name]
        rows.append({
            "version": name,
            "created_at": jst(item["created_at"]),
            "content_hash": content_hash[:12],
            "zip_sha256_is_content_hash": zip_record["zip_sha256"] == content_hash,
            "zip_entry_times": zip_record["entry_times"],
            "obs_local_json": next(e["sha256"][:12] for e in zip_record["entries"] if e["path"] == "obs.local.json"),
            "run_tag": item["definition"]["environment_variables"].get("OBS_RUN_TAG"),
            **match_code(zip_record["entries"], commits),
        })
    return rows


def jobs_and_drafts() -> dict:
    out = {}
    for run in RUNS:
        job = json.loads((RAW / run / "job.json").read_text(encoding="utf-8"))
        evaluation = job["optimization_configuration"]["evaluation_configuration"]
        target = job["target_configuration"]["version"]
        listed = json.loads((RAW / run / "agent_versions.json").read_text(encoding="utf-8"))
        hashes = {str(v["version"]): v["definition"]["code_configuration"]["content_hash"] for v in listed}
        drafts = [v for v in listed if str(v["version"]).startswith("draft-")
                  and v["definition"]["environment_variables"].get("OPTIMIZATION_RESOLVE_ENDPOINT", "")
                  .endswith(f"/agent_optimization_jobs/{job['id']}")]
        draft_hashes = sorted({v["definition"]["code_configuration"]["content_hash"][:12] for v in drafts})
        datasets = {key: f"{evaluation[key]['source']['name']}:{evaluation[key]['source']['version']}"
                    for key in ("training_set", "validation_set") if key in evaluation}
        out[run] = {
            "job_created_at": jst(job["created_at"]),
            "job_updated_at": jst(job["updated_at"]),
            "minutes": round(job["run_duration_ms"] / 60000, 1),
            "target_version": target,
            "datasets": datasets,
            "evaluators": [e["name"] for e in evaluation["evaluators"]],
            "baseline_keys": sorted(job["optimization_configuration"]["baseline_agent_configuration"]),
            "drafts": len(drafts),
            "first_draft_at": jst(min(v["created_at"] for v in drafts)) if drafts else None,
            "draft_content_hashes": draft_hashes,
            "drafts_run_target_code": draft_hashes == [hashes[target][:12]],
        }
    return out


def metadata_revisions() -> dict:
    revisions = {}
    for label, revision in (("as_written", AS_WRITTEN), ("rewritten", REWRITTEN)):
        text = git("show", f"{revision}:{METADATA}")
        revisions[label] = {"commit": git("rev-parse", "--short=7", revision).strip(), "text": text,
                            "bytes": len(text.encode("utf-8")), "sha": short_sha(text)}
    hunk = git("diff", "--no-color", AS_WRITTEN, REWRITTEN, "--", METADATA).split("@@")
    revisions["diff"] = hunk[-1].split("\n", 1)[1] if len(hunk) > 2 else ""
    return revisions


def baseline_loads(revisions: dict) -> dict:
    by_sha = {revisions[label]["sha"]: label for label in ("as_written", "rewritten")}
    loads = {}
    for run in RUNS:
        attempts = json.loads((DERIVED / run / "attempts.json").read_text(encoding="utf-8"))
        baseline = next(a for a in attempts if a["is_baseline"])
        event = next(e for e in load_jsonl(RAW / run / "agent_events.jsonl")
                     if e.get("event") == "config_loaded" and e.get("agent_version") == baseline["agent_version"]
                     and e.get("config_fp") == baseline["config_fp"])
        metadata = next(f for f in event["local_files_after"] if f["path"] == "baseline/metadata.yaml")
        loads[run] = {
            "agent_version": baseline["agent_version"],
            "source": "resolver" if event["source"].startswith("api:") else "local",
            "config_fp": baseline["config_fp"],
            "fingerprints": event["fingerprints"],
            "tool_text_chars": baseline["sizes"]["tool_text_chars"],
            "container_metadata_yaml": {"bytes": metadata["bytes"], "sha": metadata["sha"],
                                        "matches": by_sha.get(metadata["sha"])},
        }
    a, b = (loads[run]["fingerprints"] for run in RUNS)
    loads["differing_fingerprints"] = sorted(k for k in a if a[k] != b.get(k))
    return loads


def build() -> dict:
    commits = agent_commits()
    code = json.loads((RAW / "agent-code.json").read_text(encoding="utf-8"))
    revisions = metadata_revisions()
    return {
        "generated_by": "agent-optimizer-anatomy: uv run python -m analysis.versioning",
        "agent_commits": [{k: c[k] for k in ("sha", "committed_at", "subject")} for c in commits],
        "versions": versions(code, commits),
        "jobs": jobs_and_drafts(),
        "metadata_yaml": revisions,
        "baseline_loads": baseline_loads(revisions),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = build()
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    for commit in report["agent_commits"]:
        print(f"commit {commit['sha']} {commit['committed_at']} {commit['subject']}")
    for row in report["versions"]:
        print(f"version {row['version']} {row['created_at']} {row['content_hash']} tag={row['run_tag']} "
              f"same as {row['same_tracked_content_as']} +{row['not_tracked']} -{row['tracked_not_shipped']}")
    for run, job in report["jobs"].items():
        print(f"{run}: job {job['job_created_at']} -> {job['job_updated_at']} ({job['minutes']} min), "
              f"target v{job['target_version']}, drafts {job['drafts']} on {job['draft_content_hashes']}")
    for run in RUNS:
        load = report["baseline_loads"][run]
        print(f"{run}: baseline {load['source']} {load['config_fp']} metadata.yaml "
              f"{load['container_metadata_yaml']['bytes']}B = {load['container_metadata_yaml']['matches']}")
    print("baselines differ in", report["baseline_loads"]["differing_fingerprints"])


if __name__ == "__main__":
    main()
