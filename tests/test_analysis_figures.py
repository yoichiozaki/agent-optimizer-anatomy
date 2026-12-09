import pytest

from analysis.figures import build, state_spans


def poll(observed_at, **candidates):
    return {"observed_at": observed_at, "job": "in_progress", "candidates": candidates}


def test_state_spans_merge_repeated_polls_and_skip_idle_gaps():
    states = [
        poll("2026-12-07T12:00:00+00:00", baseline="evaluating"),
        poll("2026-12-07T12:01:00+00:00", baseline="evaluating"),
        poll("2026-12-07T12:03:00+00:00", baseline="completed"),
        poll("2026-12-07T12:04:00+00:00", baseline="completed", candidate_1="generating"),
        poll("2026-12-07T12:10:00+00:00", baseline="completed", candidate_1="completed"),
    ]
    start = 1796644800.0  # 2026-12-07T12:00:00Z
    spans = state_spans(states, start)
    assert [(s["candidate"], s["status"], s["start_min"], s["end_min"]) for s in spans] == [
        ("baseline", "evaluating", 0.0, 3.0),
        ("candidate_1", "generating", 4.0, 10.0),
    ]


def test_state_spans_refuse_two_active_candidates():
    states = [poll("2026-12-07T12:00:00+00:00", candidate_1="evaluating", candidate_2="generating"),
              poll("2026-12-07T12:01:00+00:00")]
    with pytest.raises(ValueError):
        state_spans(states, 1796644800.0)


def test_figures_reproduce_the_numbers_quoted_in_the_article():
    report = build()
    run_a = report["run_a"]
    durations = [round(s["end_min"] - s["start_min"], 1) for s in run_a["timeline"]["states"]]
    assert durations == [4.7, 14.2, 3.0, 14.3, 3.0, 3.4, 3.6]
    children = [b for b in run_a["timeline"]["batches"] if b["kind"] == "child"]
    assert [b["round"] for b in children if b["accepted"]] == [4, 8, 9]
    assert run_a["agent_runs"]["measured"] == {"baseline": 12, "screening": 54, "candidates": 32, "total": 98}
    assert [c["missing_positions"] for c in run_a["coverage"]["candidates"]] == [[], [3, 5], [2, 9], []]
    assert report["run_b"]["coverage"]["candidates"][1]["missing_positions"] == [6, 7, 19]
    assert round(run_a["costs"]["measured"]["total"]) == 277
    assert round(run_a["costs"]["measured"]["criteria"] / run_a["costs"]["measured"]["total"], 2) == 0.41
    lengths = {c["component"]: [r["round"] for r in c["rewrites"]] for c in run_a["component_lengths"]}
    assert lengths == {"instructions": [1, 5, 9], "tools": [4, 8],
                       "skill:foreign-currency": [2, 6], "skill:per-person-check": [3, 7]}
    assert [c["round"] for c in run_a["canaries"] if c["hits"]["query"]] == [1, 2, 3, 4, 5, 7, 8, 9]
    assert not any(c["hits"][s] for c in run_a["canaries"] for s in ("tool_output", "ground_truth", "criteria"))
    assert report["holdout"]["run_a_holdout"]["ci95"] == [-0.0533, 0.2267]


def test_figures_for_the_section_charts_match_the_article():
    report = build()
    run_a = report["run_a"]
    assert run_a["startup"]["new_version_to_process_s"] == [50.7, 61.8]
    assert run_a["startup"]["process_to_first_request_s"] == [1.8, 2.9]
    assert run_a["startup"]["batch_s"]["3"]["mean"] == 38.3
    verdicts = {v["round"]: v for v in run_a["screening_verdicts"]}
    assert (verdicts[5]["task_adherence"], verdicts[5]["exact"], verdicts[5]["accepted"]) == (
        {"parent": 0, "child": 3}, {"parent": 3, "child": 0}, False)
    assert (verdicts[9]["task_adherence"], verdicts[9]["exact"], verdicts[9]["accepted"]) == (
        {"parent": 3, "child": 0}, {"parent": 2, "child": 3}, True)
    measured = run_a["tokens_per_call"]["measured"]
    assert [(measured[s]["input"], measured[s]["output"]) for s in ("agent", "task_adherence", "criteria",
                                                                  "optimization")] == [
        (13624, 714), (2017, 127), (1886, 57), (7666, 1869)]
    assert [c["input_tokens"] for c in run_a["sample_trace"]["model_calls"]] == [601, 1097, 2195]
    assert run_a["instruction_sections"]["chars"] == 3373
    assert not run_a["tool_descriptions"]["schema_changed"]
    assert [s["calls"] for s in report["cost_formula_example"]["stages"].values()] == [60, 120, 12]
    errors = report["baseline_errors"]
    assert errors["reimbursable_errors"] == {"arithmetic": 21, "off_by_1_to_3_yen": 7, "follows_own_violations": 6}
    assert errors["accuracy"]["first"]["train"]["exact"] == 0.84
    assert report["draft_versions"]["listing"] == {"versions": 16, "drafts": 12, "active": 16}
