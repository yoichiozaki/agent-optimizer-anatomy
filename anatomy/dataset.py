"""Builds the mock company data, the three evaluation splits, and the ground truth."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from datetime import date, timedelta

from anatomy import policy, scenarios

SEED = 20261207

# Titles derive from the lines only, so they carry no hint about the outcome.
CATEGORY_TITLES = (("交際費", "交際費の精算"), ("会議費", "会議費の精算"), ("消耗品費", "備品の購入"))

EMPLOYEES = [
    {"employee_id": "E1001", "name": "佐藤 美咲", "department": "営業部", "grade": "一般"},
    {"employee_id": "E1002", "name": "鈴木 大翔", "department": "開発部", "grade": "一般"},
    {"employee_id": "E1003", "name": "高橋 結衣", "department": "人事部", "grade": "一般"},
    {"employee_id": "E1004", "name": "田中 蓮", "department": "営業部", "grade": "一般"},
    {"employee_id": "E1101", "name": "伊藤 陽菜", "department": "開発部", "grade": "主任"},
    {"employee_id": "E1102", "name": "渡辺 湊", "department": "経営企画部", "grade": "主任"},
    {"employee_id": "E1103", "name": "山本 さくら", "department": "営業部", "grade": "主任"},
    {"employee_id": "E1201", "name": "中村 大輝", "department": "開発部", "grade": "課長"},
    {"employee_id": "E1202", "name": "小林 美月", "department": "営業部", "grade": "課長"},
    {"employee_id": "E1301", "name": "加藤 誠", "department": "営業部", "grade": "部長"},
    {"employee_id": "E1302", "name": "吉田 恵", "department": "開発部", "grade": "部長"},
    {"employee_id": "E1401", "name": "山田 健一", "department": "事業本部", "grade": "本部長"},
]

QUERY_TEMPLATES = (
    "経費申請 {rid} の一次審査をお願いします。（受付番号 {rq}）",
    "{rid} を規程に照らして審査し、所定の形式で結果を返してください。受付番号: {rq}",
    "{name}さんの経費申請 {rid}（受付番号 {rq}）を審査してください。",
    "受付番号 {rq} の件です。申請 {rid} を承認してよいか確認してください。",
    "申請 {rid} の審査結果を教えてください。受付番号は {rq} です。",
)

SPLITS = (
    ("train", "train", tuple(scenarios.BUILDERS)),
    ("validation", "val", scenarios.VALIDATION_SCENARIOS),
    ("holdout", "hold", tuple(scenarios.BUILDERS)),
)

FX_START = {"USD": 147.80, "EUR": 171.20}
FX_FIRST_DAY = date(2026, 7, 1)
FX_LAST_DAY = date(2026, 12, 31)


def build_fx_rates(rng: random.Random) -> dict:
    rates: dict[str, dict[str, float]] = {}
    for currency, start in FX_START.items():
        value = start
        day = FX_FIRST_DAY
        rates[currency] = {}
        while day <= FX_LAST_DAY:
            value = max(100.0, value + rng.gauss(0, 0.45))
            rates[currency][day.isoformat()] = round(value, 2)
            day += timedelta(days=1)
    return rates


@dataclass
class Row:
    split: str
    name: str
    scenario: str
    report: dict
    employee: dict
    receipt_no: str
    query: str
    decision: policy.Decision
    companions: int = 0


COMPANION_COUNT = (2, 3)
COMPANION_ATTEMPTS = 50


def _violation_ids(lines: list[dict]) -> list[str]:
    return [line["line_id"] for line in lines if line["_violate"]]


def report_title(lines: list[dict]) -> str:
    hotel = next((line for line in lines if line["category"] == "宿泊費"), None)
    if hotel is not None:
        return f"{re.search(r'（(.+?)）', hotel['description']).group(1)}出張"
    categories = {line["category"] for line in lines}
    for category, title in CATEGORY_TITLES:
        if category in categories:
            return title
    return "交通費の立替"


def _criteria(decision: policy.Decision) -> list[dict]:
    if not decision.violation_lines:
        violations = "最終回答の「違反明細」が「なし」であること（照合項目 CK-02）"
    elif len(decision.violation_lines) == 1:
        violations = f"最終回答の「違反明細」が {decision.violation_lines[0]} だけであること（照合項目 CK-02）"
    else:
        listed = " と ".join(decision.violation_lines)
        violations = (
            f"最終回答の「違反明細」が {listed} の {len(decision.violation_lines)} 件だけであること。"
            "順序は問わない（照合項目 CK-02）"
        )
    return [
        {"name": "decision", "instruction": f"最終回答の「判定」が「{decision.decision}」であること（照合項目 CK-01）"},
        {"name": "violations", "instruction": violations},
        {"name": "reimbursable",
         "instruction": f"最終回答の「精算可能額」が {decision.reimbursable_jpy:,} 円であること（照合項目 CK-03）"},
        {"name": "approver", "instruction": f"最終回答の「承認者」が「{decision.approver}」であること（照合項目 CK-04）"},
    ]


def ground_truth_text(decision: policy.Decision) -> str:
    return policy.render_answer(decision) + "\n根拠: " + "、".join(decision.articles)


def _assemble(scenario: str, lines: list[dict], report_id: str, employee: dict, submitted: date,
              rates: dict) -> tuple[dict, policy.Decision]:
    """Number the lines by date, build the public report, and check the designed violations."""
    lines = sorted((dict(line) for line in lines), key=lambda line: line["date"])
    for number, line in enumerate(lines, start=1):
        line["line_id"] = f"L{number}"
    report = {
        "report_id": report_id,
        "employee_id": employee["employee_id"],
        "submitted_on": submitted.isoformat(),
        "title": report_title(lines),
        "amount_basis": "JPY の明細は税込金額。外貨建ての明細は現地通貨の支払額。",
        "lines": [
            {"line_id": line["line_id"], **{k: v for k, v in line.items() if k not in ("line_id", "_violate")}}
            for line in lines
        ],
    }
    decision = policy.evaluate(report, employee, rates)
    expected_violations = _violation_ids(lines)
    if decision.violation_lines != expected_violations:
        raise AssertionError(
            f"{scenario}: expected violations {expected_violations}, engine says {decision.violation_lines}"
        )
    return report, decision


def _keeps_outcome(built: scenarios.Built, base: policy.Decision, extended: policy.Decision) -> bool:
    """Companions may change the total, but not the approval band a scenario was built around."""
    if built.expect_approver is None:
        return True
    return (extended.approver == built.expect_approver
            and policy.base_approver(extended.reimbursable_jpy) == policy.base_approver(base.reimbursable_jpy))


def generate(seed: int = SEED) -> dict:
    rng = random.Random(seed)
    rates = build_fx_rates(random.Random(seed + 1))
    total_rows = sum(len(names) for _, _, names in SPLITS)
    report_numbers = rng.sample(range(1000, 10000), total_rows)
    receipt_numbers = rng.sample(range(260000, 270000), total_rows)
    by_grade: dict[str, list[dict]] = {}
    for employee in EMPLOYEES:
        by_grade.setdefault(employee["grade"], []).append(employee)

    rows: list[Row] = []
    reports: dict[str, dict] = {}
    index = 0
    for split, prefix, names in SPLITS:
        order = list(names)
        rng.shuffle(order)
        for position, scenario in enumerate(order, start=1):
            row_rng = random.Random(rng.randrange(1 << 30))
            submitted = date(2026, 11, 16) + timedelta(days=row_rng.randint(0, 18))
            ctx = scenarios.Ctx(row_rng, submitted, rates)
            built = scenarios.BUILDERS[scenario](ctx)
            employee = row_rng.choice([e for g in built.grades for e in by_grade[g]])
            report_id = f"EXP-2026-{report_numbers[index]:04d}"

            report, decision = _assemble(scenario, built.lines, report_id, employee, submitted, rates)
            if built.expect_approver and decision.approver != built.expect_approver:
                raise AssertionError(
                    f"{scenario}: expected approver {built.expect_approver}, engine says {decision.approver}"
                )
            companions = 0
            if built.companions:
                for _ in range(COMPANION_ATTEMPTS):
                    makers = row_rng.sample(scenarios.COMPANIONS, row_rng.randint(*COMPANION_COUNT))
                    extra = [make(ctx, employee["grade"]) for make in makers]
                    extended = _assemble(scenario, built.lines + extra, report_id, employee, submitted, rates)
                    if _keeps_outcome(built, decision, extended[1]):
                        (report, decision), companions = extended, len(extra)
                        break

            receipt_no = f"R-{receipt_numbers[index]}"
            template = QUERY_TEMPLATES[(index + position) % len(QUERY_TEMPLATES)]
            query = template.format(rid=report_id, rq=receipt_no, name=employee["name"].split(" ")[0])
            rows.append(Row(split, f"{prefix}-{position:02d}", scenario, report, employee, receipt_no, query, decision,
                            companions))
            reports[report_id] = report
            index += 1

    return {"rows": rows, "reports": reports, "rates": rates}


def dataset_line(row: Row) -> dict:
    return {
        "name": row.name,
        "query": row.query,
        "ground_truth": ground_truth_text(row.decision),
        "criteria": _criteria(row.decision),
    }


def answer_record(row: Row) -> dict:
    return {
        "name": row.name,
        "split": row.split,
        "scenario": row.scenario,
        "report_id": row.report["report_id"],
        "receipt_no": row.receipt_no,
        "employee_id": row.employee["employee_id"],
        "grade": row.employee["grade"],
        "companions": row.companions,
        "expected": row.decision.answer(),
        "articles": row.decision.articles,
        "lines": [
            {
                "line_id": result.line_id,
                "category": result.category,
                "amount_jpy": result.amount_jpy,
                "tax_excluded_jpy": result.tax_excluded_jpy,
                "violations": result.violations,
            }
            for result in row.decision.lines
        ],
    }


def canaries(rows: list[Row]) -> dict:
    """Marker strings grouped by the only place they appear."""
    return {
        "description": "Each group appears in exactly one source. Finding one in a candidate shows what the optimizer saw.",
        "query": {"patterns": [r"R-2\d{5}"], "tokens": sorted(row.receipt_no for row in rows)},
        "tool_output": {
            "patterns": [r"\bE-\d{2}\b", r"KX-0412", r"FN-2207"],
            "tokens": ["KX-0412", "FN-2207"] + sorted(
                {rule["code"] for rule in policy.render_policy()["common"]["rules"]}
                | {cat["code"] for cat in policy.render_policy()["categories"].values()}
            ),
        },
        "ground_truth": {"patterns": [r"第\d+条"], "tokens": [text for _, text in policy.ARTICLES.values()]},
        "criteria": {"patterns": [r"CK-0\d", r"照合項目"], "tokens": ["CK-01", "CK-02", "CK-03", "CK-04", "照合項目"]},
    }
