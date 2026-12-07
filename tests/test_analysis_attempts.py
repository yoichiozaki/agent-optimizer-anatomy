from analysis.attempts import changes, screening

BASE = {
    "instructions": "審査する。",
    "model": "gpt-4.1-mini",
    "tools": [{"type": "function", "function": {
        "name": "get_x", "description": "取得する。",
        "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "ID"}},
                       "required": ["id"]}}}],
    "skills": [{"name": "a", "description": "A", "body": "本文"}],
}


def test_changes_separate_descriptions_from_schema_and_new_skills():
    candidate = {
        **BASE,
        "tools": [{"type": "function", "function": {
            "name": "get_x", "description": "取得する。詳しく。",
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "申請 ID"}},
                           "required": ["id"]}}}],
        "skills": BASE["skills"] + [{"name": "b", "description": "B", "body": "新規"}],
    }
    assert changes(BASE, candidate) == {"tools": {"get_x": ["description", "parameter_descriptions"]},
                                        "skills": {"b": "added"}}
    widened = {**BASE, "tools": [{"type": "function", "function": {
        "name": "get_x", "description": "取得する。",
        "parameters": {"type": "object", "properties": {"id": {"type": "string", "enum": ["E-1"]}},
                       "required": ["id"]}}}]}
    assert changes(BASE, widened) == {"tools": {"get_x": ["schema"]}}


def test_service_normalization_of_parameterless_tools_is_not_a_change():
    local = {**BASE, "tools": [{"type": "function", "function": {
        "name": "get_rules", "description": "取得する。", "parameters": {"type": "object", "properties": {}}}}]}
    served = {**BASE, "tools": [{"type": "function", "function": {
        "name": "get_rules", "description": "取得する。\n(no parameters)",
        "parameters": {"type": "object", "properties": {}, "required": []}}}]}
    assert changes(local, served) == {}


def test_screening_pairs_an_attempt_with_the_parent_batch_on_the_same_rows():
    def block(fp, rows, exact):
        return {"config_fp": fp, "rows": rows, "exact_rate": exact, "size": len(rows), "splits": {}}

    block_list = [block("base", ["v1", "v2"], 0.5), block("base", ["t3", "t1"], 0.0),
                  block("cand", ["t1", "t3"], 0.5), block("cand", ["v1", "v2"], 1.0)]
    result = screening(block_list, "cand")
    assert (result["parent_config_fp"], result["parent_exact"], result["exact"]) == ("base", 0.0, 0.5)
    assert result["later_batches"] == [{"size": 2, "splits": {}, "exact": 1.0}]
