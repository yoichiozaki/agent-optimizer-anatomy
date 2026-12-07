import json
from pathlib import Path

import expense_tools

ROOT = Path(__file__).resolve().parents[1]


def _train_report_id():
    answers = json.loads((ROOT / "datasets" / "answers.json").read_text(encoding="utf-8"))
    return answers["train-01"]["report_id"]


def test_report_and_employee_lookup():
    report = expense_tools.get_expense_report(_train_report_id())
    assert report["lines"] and "error" not in report
    employee = expense_tools.get_employee(report["employee_id"])
    assert employee["grade"] in ("一般", "主任", "課長", "部長", "本部長")


def test_unknown_inputs_return_errors_instead_of_raising():
    assert "error" in expense_tools.get_expense_report("EXP-0000-0000")
    assert "error" in expense_tools.get_employee("E9999")
    unknown = expense_tools.get_expense_policy("接待費")
    assert "error" in unknown and "交際費" in unknown["categories"]


def test_exchange_rate_validation():
    assert expense_tools.get_exchange_rate("usd", "2026-11-02")["rate_jpy"] > 100
    assert "error" in expense_tools.get_exchange_rate("ドル", "2026-11-02")
    assert "error" in expense_tools.get_exchange_rate("USD", "2026/11/02")
