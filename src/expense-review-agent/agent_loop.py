"""Tool-calling loop over the Responses API, with an observation event per step."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from observe import Observer, sha256

REASONING_PREFIXES = ("gpt-5", "o1", "o3", "o4")
MAX_ROUNDS_TEXT = "ツール呼び出しの回数が上限に達したため、審査を完了できませんでした。"


def _get(obj: Any, key: str, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def is_reasoning_model(model: str) -> bool:
    return model.lower().startswith(REASONING_PREFIXES)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0

    def add(self, usage: Any) -> dict:
        step = {
            "input_tokens": _get(usage, "input_tokens", 0) or 0,
            "output_tokens": _get(usage, "output_tokens", 0) or 0,
            "total_tokens": _get(usage, "total_tokens", 0) or 0,
            "cached_tokens": _get(_get(usage, "input_tokens_details"), "cached_tokens", 0) or 0,
            "reasoning_tokens": _get(_get(usage, "output_tokens_details"), "reasoning_tokens", 0) or 0,
        }
        for key, value in step.items():
            setattr(self, key, getattr(self, key) + value)
        return step


@dataclass
class RunResult:
    text: str
    usage: Usage
    rounds: int
    tool_calls: int
    stop_reason: str
    tools_used: list[str] = field(default_factory=list)


class ToolExecutor:
    def __init__(self, tools: dict[str, Callable[..., dict]], skills: dict[str, Any], observer: Observer) -> None:
        self.tools = tools
        self.skills = skills
        self.observer = observer

    def _load_skill(self, skill_name: str = "") -> dict:
        skill = self.skills.get(skill_name.strip())
        if skill is None:
            return {"error": f"スキル「{skill_name}」はありません。", "skills": sorted(self.skills)}
        body = skill.body or ""
        self.observer.emit("skill_load", skill=skill.name, body_sha=sha256(body)[:12], body_chars=len(body))
        return {"name": skill.name, "description": skill.description, "body": body}

    def execute(self, tool: str, arguments: str, call_id: str, round_no: int) -> str:
        started = time.perf_counter()
        args: Any = None
        try:
            args = json.loads(arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError("arguments must be a JSON object")
        except ValueError:
            result = {"error": "引数を JSON オブジェクトとして解釈できません。"}
        else:
            if tool == "load_skill":
                func = self._load_skill
            else:
                func = self.tools.get(tool)
            if func is None:
                result = {"error": f"ツール「{tool}」はありません。"}
            else:
                try:
                    result = func(**args)
                except TypeError as exc:
                    result = {"error": f"引数が不正です: {exc}"}
        output = json.dumps(result, ensure_ascii=False)
        self.observer.emit(
            "tool_call",
            tool=tool,
            tool_call_id=call_id,
            round=round_no,
            arguments=args if isinstance(args, dict) else arguments,
            error=isinstance(result, dict) and "error" in result,
            result_sha=sha256(output)[:12],
            result_chars=len(output),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
            payload={"result": output},
        )
        return output


def _as_input(item: Any) -> dict:
    if _get(item, "type") == "function_call":
        return {
            "type": "function_call",
            "call_id": _get(item, "call_id"),
            "name": _get(item, "name"),
            "arguments": _get(item, "arguments") or "{}",
        }
    if hasattr(item, "model_dump"):
        return item.model_dump(exclude_none=True, by_alias=True, mode="json")
    return dict(item)


def _output_text(response: Any) -> str:
    text = _get(response, "output_text")
    if text:
        return text
    parts: list[str] = []
    for item in _get(response, "output", []) or []:
        if _get(item, "type") == "message":
            for content in _get(item, "content", []) or []:
                if _get(content, "type") == "output_text":
                    parts.append(_get(content, "text", ""))
    return "".join(parts)


class AgentLoop:
    def __init__(self, *, client: Any, model: str, instructions: str, tools: list[dict],
                 temperature: float | None, executor: ToolExecutor, observer: Observer, max_rounds: int = 12) -> None:
        self.client = client
        self.model = model
        self.instructions = instructions
        self.tools = tools
        self.temperature = temperature
        self.executor = executor
        self.observer = observer
        self.max_rounds = max_rounds

    def run(self, user_text: str, history: list[dict] | None = None) -> RunResult:
        input_items: list[dict] = [*(history or []), {"role": "user", "content": user_text}]
        usage = Usage()
        tool_calls = 0
        tools_used: list[str] = []
        for round_no in range(1, self.max_rounds + 1):
            kwargs: dict[str, Any] = {
                "model": self.model,
                "instructions": self.instructions,
                "input": input_items,
                "tools": self.tools,
                "store": False,
            }
            if is_reasoning_model(self.model):
                kwargs["include"] = ["reasoning.encrypted_content"]
            elif self.temperature is not None:
                kwargs["temperature"] = self.temperature

            started = time.perf_counter()
            response = self.client.create(**kwargs)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            step = usage.add(_get(response, "usage"))
            output = list(_get(response, "output", []) or [])
            calls = [item for item in output if _get(item, "type") == "function_call"]
            self.observer.emit(
                "model_call",
                round=round_no,
                model=self.model,
                model_response_id=_get(response, "id"),
                elapsed_ms=elapsed_ms,
                output_types=[_get(item, "type") for item in output],
                function_calls=[_get(call, "name") for call in calls],
                **step,
            )
            if not calls:
                return RunResult(_output_text(response), usage, round_no, tool_calls, "completed", tools_used)

            input_items.extend(_as_input(item) for item in output)
            for call in calls:
                tool_calls += 1
                tools_used.append(_get(call, "name"))
                result = self.executor.execute(_get(call, "name"), _get(call, "arguments"), _get(call, "call_id"),
                                               round_no)
                input_items.append({"type": "function_call_output", "call_id": _get(call, "call_id"), "output": result})
        return RunResult(MAX_ROUNDS_TEXT, usage, self.max_rounds, tool_calls, "max_rounds", tools_used)
