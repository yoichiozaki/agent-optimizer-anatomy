"""Write every configuration the agent received during a run into the local .agent_configs layout.

The resolver payloads in the observation log are the exact configurations the
optimizer served, including candidates that screening rejected. Writing them as
<out>/<attempt>/{metadata.yaml, instructions.md, tools.json, skills/*/SKILL.md}
lets scripts.run_local_eval run any of them, for example on the holdout split.

Usage:
  uv run python -m scripts.materialize_configs --events data/raw/run-a/agent_events.jsonl \
      --out data/derived/run-a/configs
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import yaml

from analysis.attempts import served_configs
from analysis.requests import load_jsonl


def folder_name(candidate_id: str) -> str:
    """Short folder name (Windows paths stay short): attempt-0017 for cand_..._0017_mini_<hash>."""
    match = re.search(r"_(\d{4})_", candidate_id)
    return f"attempt-{match.group(1)}" if match else candidate_id[-12:]


def write_config(config: dict, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    metadata = {"instruction_file": "instructions.md", "skill_dir": "skills", "tool_file": "tools.json"}
    if config.get("model"):
        metadata = {"model": config["model"], **metadata}
    (target / "metadata.yaml").write_text(yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False),
                                          encoding="utf-8", newline="\n")
    (target / "instructions.md").write_text((config.get("instructions") or "") + "\n", encoding="utf-8", newline="\n")
    (target / "tools.json").write_text(json.dumps(config.get("tools") or [], ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8", newline="\n")
    for skill in config.get("skills") or []:
        front = yaml.safe_dump({"name": skill["name"], "description": skill.get("description", "")},
                               allow_unicode=True, sort_keys=False, width=10_000)
        path = target / "skills" / skill["name"] / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\n{front}---\n\n{skill.get('body', '')}\n", encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest = {}
    for version, entry in served_configs(load_jsonl(args.events)).items():
        name = folder_name(entry["candidate_id"])
        write_config(entry["config"], args.out / name)
        manifest[name] = {"candidate_id": entry["candidate_id"], "agent_version": version,
                          "config_fp": entry["config_fp"]}
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
    print(f"{len(manifest)} configurations -> {args.out}")


if __name__ == "__main__":
    main()
