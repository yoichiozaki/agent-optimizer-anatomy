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
