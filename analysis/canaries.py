"""Look for the marker strings (datasets/canaries.json) in what the optimizer produced.

A marker from a given source showing up in a candidate's instructions, tool
descriptions, skills, rationale, or files means the optimizer saw that source.
Markers that also appear in the agent's own final answers are reported
separately, because the optimizer could have read them there instead.

Usage:
  uv run python -m analysis.canaries --derived data/derived/run-a --run data/raw/run-a
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def find(patterns: dict[str, list[str]], text: str) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for source, regexes in patterns.items():
        found = sorted({m.group(0) for regex in regexes for m in re.finditer(regex, text or "")})
        if found:
            hits[source] = found
    return hits


def candidate_texts(candidate: dict, files_dir: Path | None) -> dict[str, str]:
    config = candidate["config"]
    texts = {
        "instructions": config["instructions"],
        "tools": json.dumps(config["tools"], ensure_ascii=False),
        "skills": json.dumps(config["skills"], ensure_ascii=False),
        "rationale": candidate.get("rationale") or "",
    }
    if files_dir and files_dir.is_dir():
        texts["files"] = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                                   for p in sorted(files_dir.rglob("*")) if p.is_file())
    return texts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--derived", type=Path, required=True, help="output of analysis.candidates and analysis.requests")
    parser.add_argument("--run", type=Path, required=True, help="data/raw/<run> (for candidate files)")
    args = parser.parse_args()

    spec = json.loads((ROOT / "datasets" / "canaries.json").read_text(encoding="utf-8"))
    patterns = {source: value["patterns"] for source, value in spec.items() if source != "description"}
    candidates = json.loads((args.derived / "candidates.json").read_text(encoding="utf-8"))
    requests_path = args.derived / "requests.jsonl"
    answers = ""
    if requests_path.exists():
        answers = "\n".join(json.loads(line).get("answer") or "" for line in
                            requests_path.read_text(encoding="utf-8").splitlines() if line.strip())

    report = {"in_agent_answers": find(patterns, answers), "candidates": []}
    for candidate in candidates:
        files_dir = args.run / "files" / str(candidate["candidate_id"])
        texts = candidate_texts(candidate, files_dir)
        report["candidates"].append({
            "candidate_id": candidate["candidate_id"],
            "name": candidate["name"],
            "hits": {where: hits for where, text in texts.items() if (hits := find(patterns, text))},
        })
    (args.derived / "canaries.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                                encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
