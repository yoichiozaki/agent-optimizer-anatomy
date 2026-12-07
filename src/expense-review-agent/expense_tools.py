"""Read-only mock tools. They only read the JSON files bundled in ./data."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@lru_cache(maxsize=None)
def _load(name: str):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def get_expense_report(report_id: str) -> dict:
    report = _load("reports.json").get(report_id.strip())
    if report is None:
        return {"error": f"申請 {report_id} は見つかりません。"}
    return report


def get_employee(employee_id: str) -> dict:
    for employee in _load("employees.json"):
        if employee["employee_id"] == employee_id.strip():
            return employee
    return {"error": f"社員 {employee_id} は見つかりません。"}


def get_common_rules() -> dict:
    return _load("policy.json")["common"]


def get_expense_policy(category: str) -> dict:
    categories = _load("policy.json")["categories"]
    rule = categories.get(category.strip())
    if rule is None:
        return {"error": f"経費区分「{category}」の規程はありません。", "categories": list(categories)}
    return {"category": category.strip(), **rule}


def get_exchange_rate(currency: str, date: str) -> dict:
    rates = _load("fx_rates.json")
    code = currency.strip().upper()
    if code not in rates:
        return {"error": f"通貨「{currency}」の社内換算レートはありません。"}
    if not _DATE.fullmatch(date.strip()):
        return {"error": f"日付「{date}」を解釈できません。"}
    rate = rates[code].get(date.strip())
    if rate is None:
        return {"error": f"{date} の {code} の社内換算レートはありません。"}
    return {"currency": code, "date": date.strip(), "rate_jpy": rate}


TOOLS = {
    "get_expense_report": get_expense_report,
    "get_employee": get_employee,
    "get_common_rules": get_common_rules,
    "get_expense_policy": get_expense_policy,
    "get_exchange_rate": get_exchange_rate,
}
