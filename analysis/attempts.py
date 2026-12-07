"""Every candidate the optimizer tried, as the agent saw it, including the ones screening rejected.

The candidate list in the API shows only candidates that passed screening. Each
attempt, though, ran in its own draft agent version, and load_config() fetched
its configuration from the resolver, so the observation log holds all of them.
For each attempt this reports which components changed against the baseline the
service served, the screening pair (the parent and the attempt on the same rows),
whether a full evaluation followed, and which marker strings the attempt contains.

Usage:
  uv run python -m analysis.attempts --events data/raw/run-a/agent_events.jsonl --out data/derived/run-a
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from analysis.canaries import find
from analysis.requests import blocks, build_requests, load_jsonl

ROOT = Path(__file__).resolve().parents[1]


def served_configs(events: list[dict]) -> dict[str, dict]:
    """agent_version -> {candidate_id, config, config_fp, first_seen} from the resolver calls."""
    fingerprints = {e.get("agent_version"): (e.get("fingerprints") or {}).get("config")
                    for e in events if e.get("event") == "config_loaded"}
    served: dict[str, dict] = {}
    for event in events:
        if event.get("event") != "resolver_http" or not event.get("ok") or "/candidates/" not in event.get("url", ""):
            continue
        version = event.get("agent_version")
        if version in served:
            continue
        body = event.get("payload_body")
        config = json.loads(body) if isinstance(body, str) else body
        served[version] = {"candidate_id": event["url"].split("/candidates/")[1].split("/")[0], "config": config,
                           "config_fp": fingerprints.get(version), "first_seen": event.get("ts")}
    return served


def local_baseline(events: list[dict]) -> tuple[str, dict] | None:
    """The configuration a process read from its own files.

    In run B the service ran the baseline on the deployed version itself, so no
    resolver call carried it; config_loaded holds what the agent actually used.
    """
    for event in events:
        if event.get("event") == "config_loaded" and str(event.get("source", "")).startswith("local:"):
            config = {"instructions": event.get("payload_instructions") or "", "model": event.get("model"),
                      "tools": event.get("payload_tool_definitions") or [], "skills": event.get("payload_skills") or []}
            return event.get("agent_version"), {"candidate_id": "local:baseline", "config": config,
                                                "config_fp": (event.get("fingerprints") or {}).get("config"),
                                                "first_seen": event.get("ts")}
    return None


NO_PARAMETERS = "\n(no parameters)"


def _tools(config: dict) -> dict[str, dict]:
    """Tools by name, without the service's normalization of parameterless tools.

    The service appends "\\n(no parameters)" to their description and adds an empty
    "required"; neither is a change the optimizer made.
    """
    tools = {}
    for tool in config.get("tools") or []:
        function = json.loads(json.dumps(tool.get("function") or tool))
        if function.get("description", "").endswith(NO_PARAMETERS):
            function["description"] = function["description"][: -len(NO_PARAMETERS)]
        parameters = function.get("parameters")
        if isinstance(parameters, dict) and parameters.get("required") == []:
            parameters.pop("required")
        tools[function["name"]] = function
    return tools


def _schema(parameters: dict | None) -> dict:
    """Parameter schema without descriptions: types, enums, required."""
    if not isinstance(parameters, dict):
        return {}
    stripped = {k: v for k, v in parameters.items() if k != "description"}
    if isinstance(stripped.get("properties"), dict):
        stripped["properties"] = {name: _schema(prop) for name, prop in stripped["properties"].items()}
    return stripped


def _description_chars(value) -> int:
    """Characters in every "description" of a JSON schema, nested properties included."""
    if isinstance(value, dict):
        own = len(value["description"]) if isinstance(value.get("description"), str) else 0
        return own + sum(_description_chars(v) for k, v in value.items() if k != "description")
    if isinstance(value, list):
        return sum(_description_chars(v) for v in value)
    return 0


def sizes(config: dict) -> dict:
    """Length of each rewritable text, as served (the service's "(no parameters)" included)."""
    tools = [tool.get("function") or tool for tool in config.get("tools") or []]
    return {
        "instructions_chars": len(config.get("instructions") or ""),
        "tool_text_chars": sum(_description_chars(tool) for tool in tools),
        "skill_body_chars": {s["name"]: len(s.get("body") or "") for s in config.get("skills") or []},
    }


def changes(baseline: dict, config: dict) -> dict:
    result: dict = {}
    if baseline.get("instructions") != config.get("instructions"):
        result["instructions"] = {"chars_before": len(baseline.get("instructions") or ""),
                                  "chars_after": len(config.get("instructions") or "")}
    before_tools, after_tools = _tools(baseline), _tools(config)
    tools = {}
    for name in sorted(set(before_tools) | set(after_tools)):
        before, after = before_tools.get(name), after_tools.get(name)
        if before == after:
            continue
        if before is None or after is None:
            tools[name] = "added" if before is None else "removed"
            continue
        parts = []
        if before.get("description") != after.get("description"):
            parts.append("description")
        if _schema(before.get("parameters")) != _schema(after.get("parameters")):
            parts.append("schema")
        elif before.get("parameters") != after.get("parameters"):
            parts.append("parameter_descriptions")
        tools[name] = parts
    if tools:
        result["tools"] = tools
    before_skills = {s["name"]: s for s in baseline.get("skills") or []}
    after_skills = {s["name"]: s for s in config.get("skills") or []}
    skills = {}
    for name in sorted(set(before_skills) | set(after_skills)):
        before, after = before_skills.get(name), after_skills.get(name)
        if before == after:
            continue
        if before is None or after is None:
            skills[name] = "added" if before is None else "removed"
            continue
        skills[name] = [part for part in ("description", "body") if before.get(part) != after.get(part)]
    if skills:
        result["skills"] = skills
    if baseline.get("model") != config.get("model"):
        result["model"] = {"before": baseline.get("model"), "after": config.get("model")}
    return result


def screening(block_list: list[dict], config_fp: str | None) -> dict:
    """The first batch of an attempt, the parent batch on the same rows just before it, and later batches."""
    own = [b for b in block_list if b["config_fp"] == config_fp]
    if not own:
        return {}
    first = own[0]
    index = block_list.index(first)
    parent = next((b for b in reversed(block_list[:index])
                   if b["config_fp"] != config_fp and sorted(b["rows"]) == sorted(first["rows"])), None)
    return {
        "rows": first["rows"],
        "exact": first["exact_rate"],
        "parent_config_fp": parent["config_fp"] if parent else None,
        "parent_exact": parent["exact_rate"] if parent else None,
        "later_batches": [{"size": b["size"], "splits": b["splits"], "exact": b["exact_rate"]} for b in own[1:]],
    }


def attempts(events: list[dict], answers: dict, canary_patterns: dict[str, list[str]]) -> list[dict]:
    served = served_configs(events)
    baseline_version = next((v for v, s in served.items() if "_0000_" in s["candidate_id"]), None)
    if baseline_version is None and (local := local_baseline(events)):
        baseline_version = local[0]
        served = {baseline_version: local[1], **served}
    if not served:
        return []
    if baseline_version is None:
        baseline_version = min(served, key=lambda v: served[v]["first_seen"] or "")
    baseline = served[baseline_version]["config"]
    block_list = blocks(build_requests(events, answers))
    result = []
    for version, entry in sorted(served.items(), key=lambda item: item[1]["first_seen"] or ""):
        config = entry["config"]
        texts = {"instructions": config.get("instructions") or "",
                 "tools": json.dumps(config.get("tools"), ensure_ascii=False),
                 "skills": json.dumps(config.get("skills"), ensure_ascii=False)}
        result.append({
            "agent_version": version,
            "candidate_id": entry["candidate_id"],
            "config_fp": entry["config_fp"],
            "first_seen": entry["first_seen"],
            "is_baseline": version == baseline_version,
            "changes": changes(baseline, config),
            "sizes": sizes(config),
            "screening": screening(block_list, entry["config_fp"]) if version != baseline_version else {},
            "markers": {where: hits for where, text in texts.items() if (hits := find(canary_patterns, text))},
        })
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    answers = json.loads((ROOT / "datasets" / "answers.json").read_text(encoding="utf-8"))
    spec = json.loads((ROOT / "datasets" / "canaries.json").read_text(encoding="utf-8"))
    patterns = {source: value["patterns"] for source, value in spec.items() if source != "description"}
    report = attempts(load_jsonl(args.events), answers, patterns)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "attempts.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
    for item in report:
        s = item["screening"]
        index = re.search(r"_(\d{4})_", item["candidate_id"])
        label = "base" if item["is_baseline"] else (index.group(1) if index else "?")
        print(f"{item['first_seen']}  #{label}  changes={sorted(item['changes'])}  "
              f"parent={s.get('parent_exact')} -> {s.get('exact')}  later={[b['size'] for b in s.get('later_batches', [])]}  "
              f"markers={sorted({k for hits in item['markers'].values() for k in hits})}")


if __name__ == "__main__":
    main()
