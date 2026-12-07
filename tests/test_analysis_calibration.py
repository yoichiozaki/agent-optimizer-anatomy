from analysis.calibration import classify

ANSWER = {"expected": {"reimbursable_jpy": 3000},
          "lines": [{"line_id": "L1", "amount_jpy": 1000}, {"line_id": "L2", "amount_jpy": 2000},
                    {"line_id": "L3", "amount_jpy": 500}]}


def result(amount, violations):
    return {"parsed": {"reimbursable_jpy": amount, "violations": violations}}


def test_each_wrong_amount_gets_one_class():
    assert classify(result(None, ["L3"]), ANSWER) == "missing"
    assert classify(result(3002, ["L3"]), ANSWER) == "off_by_1_to_3_yen"
    # Rejecting L2 instead of L3 and adding the rest correctly: 1000 + 500.
    assert classify(result(1500, ["L2"]), ANSWER) == "follows_own_violations"
    # The right lines kept, but they do not add up to the amount given.
    assert classify(result(2900, ["L3"]), ANSWER) == "arithmetic"
