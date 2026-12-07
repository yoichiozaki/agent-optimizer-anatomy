"""Reconstruct each candidate's full configuration and describe what changed.

A candidate's mutations replace parts of the baseline: instructions and model
outright, tools and skills by name. The reconstructed configuration gets the same
component fingerprints the agent logs, so service-side candidates can be matched
to what the agent actually received.

Usage:
  uv run python -m analysis.candidates --run data/raw/run-a --out data/derived/run-a
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "expense-review-agent"))

from config_bundle import fingerprints, strip_descriptions  # noqa: E402


@dataclass
class Skill:
    name: str
    description: str
    body: str


def load_baseline(config_dir: Path) -> dict:
    from azure.ai.agentserver.optimization import load_config, load_skills_from_dir

    config = load_config(config_dir=config_dir)
    skills = config.skills or (load_skills_from_dir(Path(config.skills_dir)) if config.skills_dir else [])
    return {
        "instructions": config.instructions or "",
        "model": config.model,
        "temperature": config.temperature,
        "tools": list(config.tool_definitions or []),
        "skills": {s.name: {"name": s.name, "description": s.description, "body": s.body or ""} for s in skills},
    }


def _tool_name(tool: dict) -> str:
    return (tool.get("function") or tool).get("name", "")


def apply_mutations(baseline: dict, mutations: list[dict]) -> dict:
    config = {
        "instructions": baseline["instructions"],
        "model": baseline["model"],
        "temperature": baseline["temperature"],
        "tools": [dict(t) for t in baseline["tools"]],
        "skills": {k: dict(v) for k, v in baseline["skills"].items()},
    }
    for mutation in mutations or []:
        kind, value = mutation.get("type"), mutation.get("value")
        if value is None:
            continue
        if kind == "instructions":
            config["instructions"] = value
        elif kind == "model":
            config["model"] = value
        elif kind == "tools":
            changed = {_tool_name(t): t for t in value}
            config["tools"] = [changed.pop(_tool_name(t), t) for t in config["tools"]] + list(changed.values())
        elif kind == "skills":
            for skill in value:
                config["skills"][skill["name"]] = {"name": skill["name"], "description": skill.get("description", ""),
                                                   "body": skill.get("body") or ""}
    return config


def config_fingerprints(config: dict) -> dict:
    skills = {name: Skill(**skill) for name, skill in config["skills"].items()}
    return fingerprints(config["instructions"], config["tools"], skills, config["model"], config["temperature"])


def _diff(before: str, after: str, label: str) -> str:
    return "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                        fromfile=f"baseline/{label}", tofile=f"candidate/{label}"))


def describe(baseline: dict, candidate: dict) -> dict:
    tools_before = {_tool_name(t): t for t in baseline["tools"]}
    tool_changes = []
    for tool in candidate["tools"]:
        name = _tool_name(tool)
        old = tools_before.get(name)
        if old == tool:
            continue
        tool_changes.append({
            "tool": name,
            "added": old is None,
            "schema_changed": old is None or strip_descriptions(old) != strip_descriptions(tool),
            "description_before": (old or {}).get("function", old or {}).get("description"),
            "description_after": (tool.get("function") or tool).get("description"),
            "diff": _diff(json.dumps(old, ensure_ascii=False, indent=2) if old else "",
                          json.dumps(tool, ensure_ascii=False, indent=2), f"tools/{name}"),
        })
    skill_changes = []
    for name, skill in candidate["skills"].items():
        old = baseline["skills"].get(name)
        if old == skill:
            continue
        skill_changes.append({
            "skill": name,
            "added": old is None,
            "description_before": (old or {}).get("description"),
            "description_after": skill["description"],
            "body_chars_before": len((old or {}).get("body", "")),
            "body_chars_after": len(skill["body"]),
            "diff": _diff((old or {}).get("body", ""), skill["body"], f"skills/{name}"),
        })
    return {
        "instructions_chars": [len(baseline["instructions"]), len(candidate["instructions"])],
        "instructions_diff": _diff(baseline["instructions"], candidate["instructions"], "instructions.md"),
        "model": [baseline["model"], candidate["model"]],
        "tool_changes": tool_changes,
        "skill_changes": skill_changes,
        "removed_skills": sorted(set(baseline["skills"]) - set(candidate["skills"])),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True, help="data/raw/<run>")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, default=ROOT / "src" / "expense-review-agent" / ".agent_configs")
    args = parser.parse_args()

    baseline = load_baseline(args.baseline)
    report = []
    for path in sorted((args.run / "candidates").glob("*.json")):
        detail = json.loads(path.read_text(encoding="utf-8"))
        mutations = ((detail.get("output") or {}).get("mutations")) or []
        config = apply_mutations(baseline, mutations)
        report.append({
            "candidate_id": detail.get("candidate_id"),
            "name": detail.get("name"),
            "status": detail.get("status"),
            "agent_version": detail.get("agent_version"),
            "started_at": detail.get("started_at"),
            "score": (detail.get("evaluation") or {}).get("score"),
            "avg_tokens": (detail.get("evaluation") or {}).get("avg_tokens"),
            "mutation_types": [m.get("type") for m in mutations],
            "rationale": detail.get("rationale"),
            "files": detail.get("files"),
            "fingerprints": config_fingerprints(config),
            "changes": describe(baseline, config),
            "config": {**config, "skills": list(config["skills"].values())},
        })
    report.sort(key=lambda r: r.get("started_at") or 0)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "candidates.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8", newline="\n")
    for item in report:
        changes = item["changes"]
        print(f"{item['name']:<14} {item['candidate_id']}  v{item['agent_version']}  score={item['score']}  "
              f"types={item['mutation_types']}  instr={changes['instructions_chars']}  "
              f"tools={len(changes['tool_changes'])}  skills={len(changes['skill_changes'])}  "
              f"fp={item['fingerprints']['config']}")


if __name__ == "__main__":
    main()
