from analysis.candidates import apply_mutations, config_fingerprints, coverage, describe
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


def test_coverage_reports_missing_rows_and_what_the_score_implies_for_them():
    baseline = {"avg_score": 0.5, "rows": {"val-01": 0.2, "val-02": 0.4, "val-03": 0.9}}
    # The candidate ran two of three rows, but its score is a mean over three.
    candidate = {"avg_score": 0.6, "rows": {"val-01": 0.5, "val-03": 0.7}}
    report = coverage(candidate, baseline, ["train-02", "train-07", "train-11"])
    assert report["missing_rows"] == ["val-02"] and (report["rows"], report["of"]) == (2, 3)
    assert report["mean_of_rows"] == 0.6
    assert report["implied_sum_for_missing"] == 0.6  # 0.6 * 3 - (0.5 + 0.7)
    assert report["baseline_sum_for_missing"] == 0.4
    assert report["baseline_mean_on_same_rows"] == 0.55
