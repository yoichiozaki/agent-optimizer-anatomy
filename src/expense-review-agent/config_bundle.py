"""Loads the agent configuration through load_config() and records how it was resolved."""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from azure.ai.agentserver.optimization import OptimizationConfig, load_config, load_skills_from_dir
from azure.ai.agentserver.optimization import _resolver

from observe import Observer, canonical_json, sha256

DEFAULT_MODEL = "gpt-4.1-mini"
FALLBACK_INSTRUCTIONS = "あなたは経費精算の一次審査を担当するアシスタントです。"

# Harness plumbing, not part of the optimizable configuration: lets the model read
# a skill body on demand (progressive disclosure). compose_instructions() only lists
# skill names and descriptions.
SKILL_TOOL = {
    "type": "function",
    "name": "load_skill",
    "description": "スキル（手順書）の本文を読み込む。システムプロンプトの「Available Skills」に載っているスキルを使うときに呼ぶ。",
    "parameters": {
        "type": "object",
        "properties": {"skill_name": {"type": "string", "description": "スキル名"}},
        "required": ["skill_name"],
    },
    "strict": False,
}
SKILL_USAGE_NOTE = "\n\nスキルの手順に従うときは、先に load_skill ツールでその本文を読み込んでください。"

# Values are recorded only for these variables; every other variable is recorded by name.
VALUE_ENV = (
    "OPTIMIZATION_CANDIDATE_ID",
    "OPTIMIZATION_RESOLVE_ENDPOINT",
    "OPTIMIZATION_LOCAL_DIR",
    "FOUNDRY_AGENT_NAME",
    "FOUNDRY_AGENT_VERSION",
    "FOUNDRY_AGENT_SESSION_ID",
    "FOUNDRY_PROJECT_ENDPOINT",
    "AZURE_AI_MODEL_DEPLOYMENT_NAME",
    "OBS_RUN_TAG",
    "PORT",
)


@dataclass
class Bundle:
    source: str
    candidate_id: str | None
    model: str
    temperature: float | None
    instructions: str
    composed_instructions: str
    tool_definitions: list[dict]
    responses_tools: list[dict]
    skills: dict[str, Any]
    skills_origin: str
    fingerprints: dict[str, Any] = field(default_factory=dict)


def strip_descriptions(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: strip_descriptions(v) for k, v in value.items() if k != "description"}
    if isinstance(value, list):
        return [strip_descriptions(v) for v in value]
    return value


def skills_payload(skills: dict[str, Any]) -> list[dict]:
    return [
        {"name": s.name, "description": s.description, "body": s.body or ""}
        for s in sorted(skills.values(), key=lambda s: s.name)
    ]


def fingerprints(instructions: str, tools: list[dict], skills: dict[str, Any], model: str,
                 temperature: float | None) -> dict:
    """Component hashes that can be recomputed from candidate configs fetched from the API."""
    normalized = (instructions or "").strip()
    skill_list = skills_payload(skills)
    full = {"instructions": normalized, "tools": tools, "skills": skill_list, "model": model,
            "temperature": temperature}
    return {
        "config": sha256(canonical_json(full))[:12],
        "instructions": sha256(normalized)[:12],
        "tools": sha256(canonical_json(tools))[:12],
        "tools_schema": sha256(canonical_json(strip_descriptions(tools)))[:12],
        "skills": sha256(canonical_json(skill_list))[:12],
        "model": model,
        "temperature": temperature,
    }


def to_responses_tool(tool: dict) -> dict:
    function = tool.get("function", tool)
    return {
        "type": "function",
        "name": function["name"],
        "description": function.get("description", ""),
        "parameters": function.get("parameters") or {"type": "object", "properties": {}},
        "strict": False,
    }


def _local_dir() -> Path:
    configured = os.environ.get("OPTIMIZATION_LOCAL_DIR", "").strip() or ".agent_configs"
    path = Path(configured)
    if not path.is_absolute():
        main_file = getattr(sys.modules.get("__main__"), "__file__", None)
        if main_file:
            path = Path(main_file).resolve().parent / path
    return path


def _list_local_dir() -> list[dict]:
    root = _local_dir()
    if not root.is_dir():
        return []
    files = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        data = path.read_bytes()
        files.append({"path": path.relative_to(root).as_posix(), "bytes": len(data),
                      "sha": sha256(data.decode("utf-8", "replace"))[:12]})
    return files


def record_environment(observer: Observer) -> None:
    raw_config = os.environ.get("OPTIMIZATION_CONFIG", "")
    payload = {"optimization_config": raw_config} if raw_config else None
    observer.emit(
        "process_start",
        payload=payload,
        env_names=sorted(os.environ),
        env_values={name: os.environ[name] for name in VALUE_ENV if name in os.environ},
        optimization_config_chars=len(raw_config),
        optimization_config_sha=sha256(raw_config)[:12] if raw_config else "",
        observer_settings_origin=observer.settings_origin,
        python=sys.version.split()[0],
        cwd=os.getcwd(),
        local_dir=str(_local_dir()),
        local_files_before=_list_local_dir(),
    )


def patch_resolver(observer: Observer) -> None:
    """Record every HTTP call load_config() makes to the candidate resolver API."""

    def wrap(func, kind: str):
        def inner(client, path, params=None):
            url = f"{client._base_url.rstrip('/')}{path}"
            started = time.perf_counter()
            try:
                result = func(client, path, params)
            except Exception as exc:
                observer.emit("resolver_http", kind=kind, url=url, params=params, ok=False, error=repr(exc)[:1000],
                              elapsed_ms=round((time.perf_counter() - started) * 1000, 1))
                raise
            body = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            observer.emit("resolver_http", kind=kind, url=url, params=params, ok=True, body_chars=len(body),
                          elapsed_ms=round((time.perf_counter() - started) * 1000, 1), payload={"body": body})
            return result

        return inner

    if not getattr(_resolver, "_anatomy_patched", False):
        _resolver._api_get_json = wrap(_resolver._api_get_json, "json")
        _resolver._api_get_text = wrap(_resolver._api_get_text, "text")
        _resolver._anatomy_patched = True


def load_bundle(observer: Observer) -> Bundle:
    record_environment(observer)
    patch_resolver(observer)

    started = time.perf_counter()
    try:
        config = load_config()
    except Exception as exc:
        observer.emit("config_error", error=repr(exc)[:2000])
        observer.flush(background=False)
        raise
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

    if config is None:
        config = OptimizationConfig(instructions=FALLBACK_INSTRUCTIONS, source="fallback")

    skills_list = list(config.skills)
    skills_origin = "config" if skills_list else "none"
    if not skills_list and config.skills_dir:
        skills_list = load_skills_from_dir(Path(config.skills_dir))
        skills_origin = "skills_dir"
    config.skills = skills_list
    skills = {skill.name: skill for skill in skills_list}

    model = config.model or os.environ.get("AZURE_AI_MODEL_DEPLOYMENT_NAME") or DEFAULT_MODEL
    composed = config.compose_instructions()
    if skills:
        composed += SKILL_USAGE_NOTE
    tool_definitions = [t for t in (config.tool_definitions or []) if isinstance(t, dict)]
    responses_tools = [to_responses_tool(t) for t in tool_definitions]
    if skills:
        responses_tools.append(SKILL_TOOL)

    bundle = Bundle(
        source=config.source,
        candidate_id=config.candidate_id,
        model=model,
        temperature=config.temperature,
        instructions=config.instructions or "",
        composed_instructions=composed,
        tool_definitions=tool_definitions,
        responses_tools=responses_tools,
        skills=skills,
        skills_origin=skills_origin,
        fingerprints=fingerprints(config.instructions or "", tool_definitions, skills, model, config.temperature),
    )
    observer.config_fp = bundle.fingerprints["config"]
    observer.emit(
        "config_loaded",
        payload={
            "instructions": bundle.instructions,
            "composed_instructions": bundle.composed_instructions,
            "tool_definitions": bundle.tool_definitions,
            "skills": skills_payload(skills),
        },
        source=bundle.source,
        candidate_id=bundle.candidate_id,
        model=bundle.model,
        model_from_config=bool(config.model),
        temperature=bundle.temperature,
        skills_origin=skills_origin,
        skill_names=sorted(skills),
        tool_names=[t["name"] for t in responses_tools],
        instructions_chars=len(bundle.instructions),
        composed_chars=len(composed),
        fingerprints=bundle.fingerprints,
        load_ms=elapsed_ms,
        local_files_after=_list_local_dir(),
    )
    return bundle
