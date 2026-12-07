import json

from agent_loop import AgentLoop, ToolExecutor, is_reasoning_model
from azure.ai.agentserver.optimization import Skill
from observe import Observer


class ScriptedClient:
    """Returns queued responses and records the kwargs of every call."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(json.loads(json.dumps(kwargs)))
        return self.responses.pop(0)


def call(name, arguments, call_id):
    return {"type": "function_call", "name": name, "arguments": json.dumps(arguments), "call_id": call_id}


def usage(inp, out, cached=0, reasoning=0):
    return {"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out,
            "input_tokens_details": {"cached_tokens": cached},
            "output_tokens_details": {"reasoning_tokens": reasoning}}


def make_loop(client, tools, skills=None, model="gpt-4.1-mini", max_rounds=12):
    observer = Observer()
    executor = ToolExecutor(tools, skills or {}, observer)
    return AgentLoop(client=client, model=model, instructions="sys", tools=[], temperature=0,
                     executor=executor, observer=observer, max_rounds=max_rounds)


def test_runs_tools_until_final_text_and_sums_usage():
    client = ScriptedClient([
        {"id": "r1", "output": [call("lookup", {"key": "a"}, "c1")], "usage": usage(100, 10, cached=50)},
        {"id": "r2", "output": [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}],
         "usage": usage(200, 20, reasoning=5)},
    ])
    loop = make_loop(client, {"lookup": lambda key: {"value": key.upper()}})
    result = loop.run("hello")

    assert result.text == "done"
    assert (result.rounds, result.tool_calls, result.stop_reason) == (2, 1, "completed")
    assert vars(result.usage) == {"input_tokens": 300, "output_tokens": 30, "total_tokens": 330,
                                  "cached_tokens": 50, "reasoning_tokens": 5}
    second_input = client.calls[1]["input"]
    assert second_input[1] == {"type": "function_call", "call_id": "c1", "name": "lookup", "arguments": '{"key": "a"}'}
    assert json.loads(second_input[2]["output"]) == {"value": "A"}
    assert client.calls[0]["temperature"] == 0 and client.calls[0]["store"] is False


def test_bad_arguments_and_unknown_tools_become_error_outputs():
    client = ScriptedClient([
        {"output": [call("lookup", {"wrong": 1}, "c1"), call("missing", {}, "c2")], "usage": usage(1, 1)},
        {"output": [], "output_text": "ok", "usage": usage(1, 1)},
    ])
    loop = make_loop(client, {"lookup": lambda key: {"value": key}})
    loop.run("hi")
    outputs = [json.loads(i["output"]) for i in client.calls[1]["input"] if i.get("type") == "function_call_output"]
    assert "error" in outputs[0] and "error" in outputs[1]


def test_load_skill_returns_body():
    skill = Skill(name="per-person-check", description="d", body="divide by attendees")
    client = ScriptedClient([
        {"output": [call("load_skill", {"skill_name": "per-person-check"}, "c1")], "usage": usage(1, 1)},
        {"output": [], "output_text": "ok", "usage": usage(1, 1)},
    ])
    loop = make_loop(client, {}, {"per-person-check": skill})
    loop.run("hi")
    output = json.loads(client.calls[1]["input"][-1]["output"])
    assert output["body"] == "divide by attendees"


def test_stops_after_max_rounds():
    client = ScriptedClient([{"output": [call("lookup", {"key": "x"}, f"c{i}")], "usage": usage(1, 1)}
                             for i in range(3)])
    result = make_loop(client, {"lookup": lambda key: {}}, max_rounds=3).run("hi")
    assert result.stop_reason == "max_rounds" and result.rounds == 3


def test_reasoning_models_skip_temperature():
    assert is_reasoning_model("gpt-5.4-mini") and not is_reasoning_model("gpt-4.1-mini")
    client = ScriptedClient([{"output": [], "output_text": "ok", "usage": usage(1, 1)}])
    make_loop(client, {}, model="gpt-5.4-mini").run("hi")
    assert "temperature" not in client.calls[0]
    assert client.calls[0]["include"] == ["reasoning.encrypted_content"]
