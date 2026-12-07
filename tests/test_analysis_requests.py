from analysis.requests import blocks, build_requests

ANSWERS = {
    "train-01": {"name": "train-01", "split": "train", "scenario": "s1", "report_id": "EXP-1",
                 "expected": {"decision": "承認", "violations": [], "reimbursable_jpy": 100, "approver": "課長"}},
    "val-01": {"name": "val-01", "split": "validation", "scenario": "s2", "report_id": "EXP-2",
               "expected": {"decision": "差戻し", "violations": ["L1"], "reimbursable_jpy": 0, "approver": "なし"}},
}
RIGHT_1 = "判定: 承認\n違反明細: なし\n精算可能額: 100円\n承認者: 課長"
WRONG_2 = "判定: 承認\n違反明細: なし\n精算可能額: 0円\n承認者: 課長"


def request_events(response_id, ts, fp, report_id, answer, process_id="p1"):
    return [
        {"event": "request_start", "response_id": response_id, "ts": ts, "config_fp": fp, "report_id": report_id,
         "process_id": process_id, "agent_version": "3"},
        {"event": "tool_call", "response_id": response_id, "ts": ts, "tool": "get_expense_report",
         "arguments": {"report_id": report_id}, "error": False},
        {"event": "request_end", "response_id": response_id, "ts": ts, "payload_answer": answer, "rounds": 2,
         "usage_input_tokens": 10, "usage_output_tokens": 2},
    ]


def test_maps_requests_to_rows_and_groups_blocks():
    events = (request_events("r1", "t1", "fpA", "EXP-1", RIGHT_1)
              + request_events("r2", "t2", "fpA", "EXP-2", WRONG_2)
              + request_events("r3", "t3", "fpB", "EXP-1", RIGHT_1)
              + request_events("r4", "t4", "fpB", "EXP-2", WRONG_2, process_id="p2"))
    requests = build_requests(events, ANSWERS)
    assert [(r["row"], r["exact"]) for r in requests] == [
        ("train-01", True), ("val-01", False), ("train-01", True), ("val-01", False)]
    grouped = blocks(requests)
    # The same configuration in a new process is a new batch (screening, then full evaluation).
    assert [(b["config_fp"], b["size"], b["splits"]) for b in grouped] == [
        ("fpA", 2, {"train": 1, "validation": 1}), ("fpB", 1, {"train": 1}), ("fpB", 1, {"validation": 1})]
    assert grouped[0]["exact_rate"] == 0.5
