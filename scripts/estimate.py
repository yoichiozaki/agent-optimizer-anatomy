"""Ask the service for its pre-run estimate of an optimization request (no job, no model calls).

Usage:
  uv run python -m scripts.estimate runs/run-a.yaml --run run-a --agent expense-review-agent [--version 1]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml
from azure.ai.agentserver.optimization import load_config, load_skills_from_dir

from scripts.foundry import Foundry

ROOT = Path(__file__).resolve().parents[1]
BASELINE_DIR = ROOT / "src" / "expense-review-agent" / ".agent_configs"


def baseline_configuration() -> dict:
    """Same baseline the CLI sends from .agent_configs/baseline inside the azd project."""
    config = load_config(config_dir=BASELINE_DIR)
    skills = config.skills or (load_skills_from_dir(Path(config.skills_dir)) if config.skills_dir else [])
    return {
        "system_prompt": config.instructions,
        "current_model": config.model,
        "skills": [{"name": s.name, "description": s.description, "body": s.body} for s in skills],
        "tools": config.tool_definitions,
    }


def build_inputs(run_file: Path, agent: str, version: str | None) -> dict:
    request = yaml.safe_load(run_file.read_text(encoding="utf-8"))
    request.pop("display_name", None)
    target = {"type": "foundry_agent", "name": agent}
    if version:
        target["version"] = version
    request["target_configuration"] = target
    request["optimization_configuration"]["baseline_agent_configuration"] = baseline_configuration()
    return request


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_file", type=Path)
    parser.add_argument("--run", required=True)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--version")
    args = parser.parse_args()

    inputs = build_inputs(args.run_file, args.agent, args.version)
    result = Foundry().post_json("/agent_optimization_jobs:estimate", inputs)
    out = ROOT / "data" / "raw" / args.run
    out.mkdir(parents=True, exist_ok=True)
    (out / "estimate.request.json").write_text(json.dumps(inputs, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    (out / "estimate.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    print(json.dumps(result.get("call_counts"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
