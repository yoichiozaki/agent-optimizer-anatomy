from analysis.candidates import apply_mutations, config_fingerprints, describe
from analysis.canaries import find
from analysis.costs import static_formula

TOOL = {"type": "function", "function": {"name": "get_x", "description": "old",
                                         "parameters": {"type": "object", "properties": {"id": {"type": "string",
                                                                                                "description": "ID"}}}}}
BASELINE = {
    "instructions": "base", "model": "gpt-4.1-mini", "temperature": 0, "tools": [TOOL],
    "skills": {"s1": {"name": "s1", "description": "d", "body": "b"}},
}


def test_mutations_replace_by_name_and_keep_the_rest():
    new_tool = {"type": "function", "function": {**TOOL["function"], "description": "new"}}
    config = apply_mutations(BASELINE, [
        {"type": "instructions", "value": "better"},
        {"type": "tools", "value": [new_tool]},
        {"type": "skills", "value": [{"name": "s2", "description": "d2", "body": "b2"}]},
    ])
    assert config["instructions"] == "better"
    assert config["tools"] == [new_tool]
    assert sorted(config["skills"]) == ["s1", "s2"]
    changes = describe(BASELINE, config)
    assert changes["tool_changes"][0]["schema_changed"] is False
    assert [c["skill"] for c in changes["skill_changes"]] == ["s2"] and changes["skill_changes"][0]["added"]


def test_schema_change_is_detected():
    widened = {"type": "function", "function": {**TOOL["function"], "parameters": {
        "type": "object", "properties": {"id": {"type": "string", "enum": ["A", "B"]}}, "required": ["id"]}}}
    changes = describe(BASELINE, apply_mutations(BASELINE, [{"type": "tools", "value": [widened]}]))
    assert changes["tool_changes"][0]["schema_changed"] is True


def test_unchanged_candidate_has_baseline_fingerprints():
    assert config_fingerprints(apply_mutations(BASELINE, [])) == config_fingerprints(BASELINE)


def test_canary_matching_by_source():
    patterns = {"tool_output": [r"KX-0412"], "ground_truth": [r"第\d+条"], "criteria": [r"CK-0\d"]}
    assert find(patterns, "交際費は 1 人あたり 10,000 円まで（通達 KX-0412、第12条）") == {
        "tool_output": ["KX-0412"], "ground_truth": ["第12条"]}


def test_static_formula_reproduces_the_learn_worked_example():
    prices = {"models": {"gpt-4.1": {"input_jpy": 1, "output_jpy": 1}}}
    calls = {stage: v["calls"] for stage, v in static_formula(
        rows=20, candidates=2, evaluators=2, models={"agent": "gpt-4.1"}, prices=prices).items()}
    assert calls == {"agent": 60, "evaluation": 120, "optimization": 12}
