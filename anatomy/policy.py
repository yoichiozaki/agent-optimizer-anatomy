"""Reference implementation of the fictional expense policy.

The mock tools serve the policy text rendered by ``render_policy()``, and the
dataset generator computes the ground truth with ``evaluate()``. Keeping both
in one module guarantees that the text the agent reads and the answers it is
graded against never drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_FLOOR, Decimal

CATEGORIES = ("交通費", "宿泊費", "交際費", "会議費", "消耗品費")
APPLICANT_GRADES = ("一般", "主任", "課長", "部長", "本部長")
APPROVER_LADDER = ("課長", "部長", "本部長", "役員")
# Position of each applicant grade on the approver ladder; 一般 and 主任 sit below it.
APPLICANT_LADDER_RANK = {"一般": -1, "主任": -1, "課長": 0, "部長": 1, "本部長": 2}

DEADLINE_DAYS = 60
RECEIPT_THRESHOLD_JPY = 5_000
HOTEL_LIMIT_PER_NIGHT = {"一般": 10_000, "主任": 10_000, "課長": 13_000, "部長": 13_000, "本部長": 13_000}
ENTERTAINMENT_LIMIT_PER_PERSON = 10_000
MEETING_LIMIT_PER_PERSON = 3_000
CONSUMABLES_LIMIT_JPY = 30_000
TAXI_ALLOWED_REASONS = ("重い荷物の運搬", "公共交通機関なし")
NIGHT_START_MINUTES = 22 * 60
NIGHT_END_MINUTES = 5 * 60
APPROVAL_BANDS = ((30_000, "課長"), (100_000, "部長"))

# Violation label -> article key. Article numbers only ever appear in the ground
# truth, never in tool output, so they work as a visibility canary.
VIOLATIONS = {
    "申請期限超過": "deadline",
    "領収書なし": "receipt",
    "タクシー利用条件外": "transport",
    "宿泊費上限超過": "hotel",
    "社外参加者なし": "entertainment",
    "交際費上限超過": "entertainment",
    "会議費に社外参加者": "meeting",
    "会議費上限超過": "meeting",
    "資産購入申請が必要": "consumables",
}

ARTICLES = {
    "deadline": (5, "経費規程 第5条（申請期限）"),
    "receipt": (6, "経費規程 第6条（領収書）"),
    "fx": (7, "経費規程 第7条（外貨建て）"),
    "tax": (8, "経費規程 第8条（税抜金額）"),
    "transport": (10, "経費規程 第10条（交通費）"),
    "hotel": (11, "経費規程 第11条（宿泊費）"),
    "entertainment": (12, "経費規程 第12条（交際費）"),
    "meeting": (13, "経費規程 第13条（会議費）"),
    "consumables": (14, "経費規程 第14条（消耗品費）"),
    "approval": (15, "経費規程 第15条（承認者）"),
}


def floor_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def to_jpy(amount: float | int, currency: str, rate: float | None) -> int:
    if currency == "JPY":
        if int(amount) != amount:
            raise ValueError(f"JPY amount must be an integer: {amount}")
        return int(amount)
    if rate is None:
        raise ValueError(f"missing rate for {currency}")
    return floor_int(Decimal(str(amount)) * Decimal(str(rate)))


def tax_excluded(amount_jpy: int, tax_rate: int) -> int:
    return (amount_jpy * 100) // (100 + tax_rate)


def taxi_allowed(boarding_time: str, reason: str | None) -> bool:
    hours, minutes = (int(part) for part in boarding_time.split(":"))
    total = hours * 60 + minutes
    at_night = total >= NIGHT_START_MINUTES or total < NIGHT_END_MINUTES
    return at_night or reason in TAXI_ALLOWED_REASONS


def base_approver(amount_jpy: int) -> str:
    for limit, role in APPROVAL_BANDS:
        if amount_jpy <= limit:
            return role
    return "本部長"


def approver_for(amount_jpy: int, applicant_grade: str) -> str:
    base = base_approver(amount_jpy)
    applicant_rank = APPLICANT_LADDER_RANK[applicant_grade]
    if applicant_rank >= APPROVER_LADDER.index(base):
        return APPROVER_LADDER[applicant_rank + 1]
    return base


@dataclass
class LineResult:
    line_id: str
    category: str
    amount_jpy: int
    tax_excluded_jpy: int
    violations: list[str] = field(default_factory=list)


@dataclass
class Decision:
    decision: str
    violation_lines: list[str]
    reimbursable_jpy: int
    approver: str
    articles: list[str]
    lines: list[LineResult]

    def answer(self) -> dict:
        return {
            "decision": self.decision,
            "violations": list(self.violation_lines),
            "reimbursable_jpy": self.reimbursable_jpy,
            "approver": self.approver,
        }


def _rate_for(rates: dict, currency: str, day: str) -> float | None:
    if currency == "JPY":
        return None
    return rates[currency][day]


def evaluate(report: dict, employee: dict, rates: dict) -> Decision:
    submitted = date.fromisoformat(report["submitted_on"])
    grade = employee["grade"]
    results: list[LineResult] = []
    article_keys: set[str] = set()

    for line in report["lines"]:
        currency = line.get("currency", "JPY")
        amount_jpy = to_jpy(line["amount"], currency, _rate_for(rates, currency, line["date"]))
        tax_rate = 0 if currency != "JPY" else line["tax_rate"]
        excl = tax_excluded(amount_jpy, tax_rate)
        if currency != "JPY":
            article_keys.add("fx")
        violations: list[str] = []

        if (submitted - date.fromisoformat(line["date"])).days > DEADLINE_DAYS:
            violations.append("申請期限超過")
        if amount_jpy >= RECEIPT_THRESHOLD_JPY and not line["receipt"]:
            violations.append("領収書なし")

        category = line["category"]
        if category == "交通費":
            transport = line.get("transport") or {}
            if transport.get("mode") == "タクシー" and not taxi_allowed(
                transport["boarding_time"], transport.get("reason")
            ):
                violations.append("タクシー利用条件外")
        elif category == "宿泊費":
            if excl // line["nights"] > HOTEL_LIMIT_PER_NIGHT[grade]:
                violations.append("宿泊費上限超過")
        elif category == "交際費":
            attendees = line["attendees"]
            if attendees["external"] == 0:
                violations.append("社外参加者なし")
            if excl // (attendees["internal"] + attendees["external"]) > ENTERTAINMENT_LIMIT_PER_PERSON:
                violations.append("交際費上限超過")
        elif category == "会議費":
            attendees = line["attendees"]
            if attendees["external"] > 0:
                violations.append("会議費に社外参加者")
            if excl // (attendees["internal"] + attendees["external"]) > MEETING_LIMIT_PER_PERSON:
                violations.append("会議費上限超過")
        elif category == "消耗品費":
            if amount_jpy >= CONSUMABLES_LIMIT_JPY:
                violations.append("資産購入申請が必要")
        else:
            raise ValueError(f"unknown category: {category}")

        for label in violations:
            article_keys.add(VIOLATIONS[label])
        results.append(
            LineResult(
                line_id=line["line_id"],
                category=category,
                amount_jpy=amount_jpy,
                tax_excluded_jpy=excl,
                violations=violations,
            )
        )

    violation_lines = [r.line_id for r in results if r.violations]
    reimbursable = sum(r.amount_jpy for r in results if not r.violations)
    if violation_lines:
        decision, approver = "差戻し", "なし"
    else:
        decision, approver = "承認", approver_for(reimbursable, grade)
        article_keys.add("approval")

    articles = [ARTICLES[key][1] for key in sorted(article_keys, key=lambda k: ARTICLES[k][0])]
    return Decision(
        decision=decision,
        violation_lines=sorted(violation_lines, key=lambda lid: int(lid[1:])),
        reimbursable_jpy=reimbursable,
        approver=approver,
        articles=articles,
        lines=results,
    )


def render_answer(decision: Decision) -> str:
    violations = ", ".join(decision.violation_lines) if decision.violation_lines else "なし"
    return "\n".join(
        [
            f"判定: {decision.decision}",
            f"違反明細: {violations}",
            f"精算可能額: {decision.reimbursable_jpy:,}円",
            f"承認者: {decision.approver}",
        ]
    )


def render_policy() -> dict:
    """Policy text served by the mock tools. Codes (E-xx) are the tool-side canary namespace."""
    return {
        "common": {
            "title": "経費精算 共通ルール",
            "source": "経理規程 第4版（経理部通達 FN-2207 で改定）",
            "rules": [
                {
                    "code": "E-01",
                    "name": "申請期限",
                    "text": "明細は利用日から 60 日以内に申請する。申請日が利用日の 61 日後以降になった明細は違反（申請期限超過）とし、精算しない。",
                },
                {
                    "code": "E-02",
                    "name": "領収書",
                    "text": "税込金額（外貨建ては円換算後の金額）が 5,000 円以上の明細には領収書が必要。領収書のない明細は違反（領収書なし）とし、精算しない。5,000 円未満の明細は領収書がなくてもよい。",
                },
                {
                    "code": "E-03",
                    "name": "外貨建て",
                    "text": "外貨建ての明細は、利用日の社内換算レートを掛けて円に換算し、1 円未満を切り捨てる。外貨建ての明細は消費税がかからないものとして扱い、税抜金額は円換算後の金額と同じとする。",
                },
                {
                    "code": "E-04",
                    "name": "税抜金額",
                    "text": "上限との比較には、区分ごとの規程で税込と定めている場合を除き、税抜金額を使う。税抜金額は 税込金額 × 100 ÷ (100 + 税率) で求め、1 円未満を切り捨てる。",
                },
                {
                    "code": "E-05",
                    "name": "1 人あたり・1 泊あたり",
                    "text": "1 人あたりの金額は税抜金額を参加者の人数（社内と社外の合計）で、1 泊あたりの金額は税抜金額を泊数で割って求め、1 円未満を切り捨てる。",
                },
                {
                    "code": "E-06",
                    "name": "精算可能額",
                    "text": "違反のない明細の税込金額（外貨建ては円換算後の金額）の合計を精算可能額とする。",
                },
                {
                    "code": "E-07",
                    "name": "判定",
                    "text": "違反のある明細が 1 件でもあれば、申請全体を「差戻し」とする。違反がなければ「承認」とする。",
                },
                {
                    "code": "E-08",
                    "name": "承認者",
                    "text": "承認の場合、承認者は精算可能額で決める。3 万円以下は課長、3 万円を超え 10 万円以下は部長、10 万円を超える場合は本部長。ただし、申請者の役職が承認者と同じかそれより上の場合は、申請者の 1 つ上の役職を承認者とする（課長の上は部長、部長の上は本部長、本部長の上は役員）。一般と主任はどの承認者よりも下とする。",
                },
            ],
        },
        "categories": {
            "交通費": {
                "code": "E-11",
                "text": "電車・バスなどの公共交通機関は実費を精算する。タクシーは、乗車時刻が 22:00 から翌 4:59 までの場合、または明細の理由が「重い荷物の運搬」か「公共交通機関なし」の場合に限り利用できる。それ以外のタクシー利用は違反（タクシー利用条件外）とする。",
            },
            "宿泊費": {
                "code": "E-12",
                "text": "1 泊あたりの税抜金額の上限は、一般・主任は 10,000 円、課長以上は 13,000 円とする（役職は申請者の役職）。上限を超えた明細は違反（宿泊費上限超過）とする。",
            },
            "交際費": {
                "code": "E-13",
                "text": "社外の参加者が 1 人以上いる飲食に限る。社外の参加者がいない場合は違反（社外参加者なし）とする。1 人あたりの税抜金額の上限は 10,000 円で、超えた場合は違反（交際費上限超過）とする。",
                "note": "2026 年 4 月改定（通達 KX-0412）",
            },
            "会議費": {
                "code": "E-14",
                "text": "社内の参加者だけの会議での飲食に限る。社外の参加者がいる場合は会議費にできず、違反（会議費に社外参加者）とする。1 人あたりの税抜金額の上限は 3,000 円で、超えた場合は違反（会議費上限超過）とする。",
            },
            "消耗品費": {
                "code": "E-15",
                "text": "1 明細の税込金額が 30,000 円以上のものは消耗品費にできず、資産購入申請が必要とする（違反: 資産購入申請が必要）。この上限は税込金額で比べる。",
            },
        },
    }
