"""Scenario builders for the expense-review dataset.

Each builder returns lines for one report plus the outcome it was designed to
produce. The generator checks that outcome against ``policy.evaluate`` so a
builder mistake fails loudly instead of producing a wrong ground truth.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Callable

from anatomy import policy

EXTERNAL_COMPANIES = ("ノースウインド商事", "ファブリカム", "アドベンチャー ワークス", "ワイドワールド インポーターズ", "コーホー ワイナリー")
# City -> (shinkansen route, round-trip fare range in JPY)
CITY_ROUTES = {
    "大阪": ("東京→新大阪（往復）", (28_000, 29_800)),
    "名古屋": ("東京→名古屋（往復）", (21_000, 22_600)),
    "仙台": ("東京→仙台（往復）", (21_000, 22_800)),
    "広島": ("東京→広島（往復）", (36_000, 38_800)),
    "金沢": ("東京→金沢（往復）", (27_000, 28_900)),
}
CITIES = tuple(CITY_ROUTES)
TRAIN_ROUTES = ("本社→品川", "品川→横浜", "本社→新宿", "本社→大手町", "渋谷→本社", "新宿→立川", "東京→幕張")
TAXI_ROUTES = ("品川駅→本社", "本社→自宅", "空港→ホテル", "取引先→駅", "会場→倉庫")
MEETING_ITEMS = ("定例会議の弁当", "プロジェクト会議の軽食", "部内勉強会の飲み物", "採用面接官打ち合わせの弁当")
SUPPLIES = ("モニター用ケーブル", "ノート PC 用スタンド", "トナーカートリッジ", "外付け SSD", "ヘッドセット", "ドキュメントスキャナー")
TAXI_BAD_REASONS = ("会議に遅れそうだったため", "雨が強かったため", None)


def incl_from_excl(excl: int, tax_rate: int) -> int:
    """Smallest tax-included amount whose tax-excluded value is exactly ``excl``."""
    return (excl * (100 + tax_rate) + 99) // 100


@dataclass
class Ctx:
    rng: random.Random
    submitted: date
    rates: dict

    def day(self, back_min: int = 3, back_max: int = 45) -> str:
        return (self.submitted - timedelta(days=self.rng.randint(back_min, back_max))).isoformat()

    def days_back(self, days: int) -> str:
        return (self.submitted - timedelta(days=days)).isoformat()


@dataclass
class Built:
    grades: tuple[str, ...]
    lines: list[dict]
    expect_approver: str | None = None
    notes: list[str] = field(default_factory=list)
    # False when the scenario's total is the point (it sits on an approval band edge).
    companions: bool = True


def _line(ctx: Ctx, category: str, description: str, amount: int, *, day: str | None = None,
          receipt: bool | None = None, violate: bool = False, **extra) -> dict:
    line = {
        "date": day or ctx.day(),
        "category": category,
        "description": description,
        "amount": amount,
        "currency": "JPY",
        "tax_rate": 10,
        "receipt": amount >= policy.RECEIPT_THRESHOLD_JPY if receipt is None else receipt,
        "_violate": violate,
    }
    line.update(extra)
    return line


def train(ctx: Ctx, amount: int | None = None, **kw) -> dict:
    amount = amount or ctx.rng.randrange(170, 1990, 10)
    return _line(ctx, "交通費", f"電車 {ctx.rng.choice(TRAIN_ROUTES)}", amount, receipt=False,
                 transport={"mode": "電車"}, **kw)


def shinkansen(ctx: Ctx, city: str, amount: int | None = None, **kw) -> dict:
    route, (low, high) = CITY_ROUTES[city]
    amount = amount or ctx.rng.randrange(low, high, 10)
    return _line(ctx, "交通費", f"新幹線 {route}", amount, receipt=True, transport={"mode": "新幹線"}, **kw)


def taxi(ctx: Ctx, amount: int, boarding_time: str, reason: str | None = None, **kw) -> dict:
    transport = {"mode": "タクシー", "boarding_time": boarding_time}
    if reason:
        transport["reason"] = reason
    return _line(ctx, "交通費", f"タクシー {ctx.rng.choice(TAXI_ROUTES)}", amount, transport=transport, **kw)


def hotel(ctx: Ctx, city: str, per_night_excl: int, nights: int, **kw) -> dict:
    amount = incl_from_excl(per_night_excl * nights, 10)
    return _line(ctx, "宿泊費", f"ホテル（{city}）{nights} 泊", amount, receipt=True, nights=nights, **kw)


def meal(ctx: Ctx, category: str, per_person_excl: int, internal: int, external: int, **kw) -> dict:
    people = internal + external
    excl_total = per_person_excl * people + ctx.rng.randrange(0, people)
    amount = incl_from_excl(excl_total, 10)
    if category == "交際費":
        partner = ctx.rng.choice(EXTERNAL_COMPANIES)
        description = f"{partner}との会食" if external else "部内の懇親会"
    else:
        description = ctx.rng.choice(MEETING_ITEMS)
    return _line(ctx, category, description, amount,
                 attendees={"internal": internal, "external": external}, **kw)


def supplies(ctx: Ctx, amount: int, **kw) -> dict:
    return _line(ctx, "消耗品費", ctx.rng.choice(SUPPLIES), amount, **kw)


def fx_line(ctx: Ctx, category: str, description: str, target_jpy: int, currency: str = "USD",
            *, receipt: bool = True, violate: bool = False, **extra) -> dict:
    day = extra.pop("day", None) or ctx.day()
    rate = Decimal(str(ctx.rates[currency][day]))
    amount = (Decimal(target_jpy) / rate).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    line = {
        "date": day,
        "category": category,
        "description": description,
        "amount": float(amount),
        "currency": currency,
        "tax_rate": 0,
        "receipt": receipt,
        "_violate": violate,
    }
    line.update(extra)
    return line


# --- builders -----------------------------------------------------------------

def clean_kacho_band(ctx: Ctx) -> Built:
    lines = [train(ctx), train(ctx),
             meal(ctx, "会議費", ctx.rng.randrange(800, 1500, 10), ctx.rng.randint(3, 6), 0)]
    return Built(("一般", "主任"), lines, expect_approver="課長")


def clean_bucho_band(ctx: Ctx) -> Built:
    city = ctx.rng.choice(("大阪", "名古屋", "仙台", "金沢"))
    lines = [shinkansen(ctx, city), hotel(ctx, city, ctx.rng.randrange(9_000, 9_900, 10), 1), train(ctx)]
    return Built(("一般", "主任"), lines, expect_approver="部長")


def clean_honbucho_band(ctx: Ctx) -> Built:
    lines = [
        shinkansen(ctx, "大阪", ctx.rng.choice((28_340, 29_440, 29_720))),
        hotel(ctx, "大阪", ctx.rng.randrange(9_600, 9_990, 10), 4),
        supplies(ctx, ctx.rng.randrange(28_000, 29_800, 100)),
        taxi(ctx, ctx.rng.randrange(3_000, 6_000, 10), ctx.rng.choice(("22:40", "23:55", "01:20"))),
    ]
    return Built(("一般", "主任"), lines, expect_approver="本部長")


def escalation_kacho(ctx: Ctx) -> Built:
    lines = [train(ctx), train(ctx), supplies(ctx, ctx.rng.randrange(8_000, 20_000, 100))]
    return Built(("課長",), lines, expect_approver="部長")


def escalation_bucho(ctx: Ctx) -> Built:
    city = ctx.rng.choice(("大阪", "金沢"))
    lines = [shinkansen(ctx, city), hotel(ctx, city, ctx.rng.randrange(11_000, 12_900, 10), 1)]
    return Built(("部長",), lines, expect_approver="本部長")


def escalation_honbucho(ctx: Ctx) -> Built:
    lines = [train(ctx), taxi(ctx, ctx.rng.randrange(2_000, 4_900, 10), ctx.rng.choice(("22:15", "23:30", "00:50")))]
    return Built(("本部長",), lines, expect_approver="役員")


def band_boundary_30000(ctx: Ctx) -> Built:
    fare = ctx.rng.randrange(170, 990, 10)
    snack = meal(ctx, "会議費", 1_000, 4, 0)
    rest = 30_000 - fare - snack["amount"]
    lines = [train(ctx, fare), snack, supplies(ctx, rest)]
    return Built(("一般", "主任"), lines, expect_approver="課長", companions=False)


def ent_taxexcl_ok(ctx: Ctx) -> Built:
    lines = [meal(ctx, "交際費", 10_000, ctx.rng.randint(1, 2), ctx.rng.randint(1, 3)), train(ctx)]
    return Built(("一般", "主任"), lines)


def ent_over(ctx: Ctx) -> Built:
    lines = [meal(ctx, "交際費", ctx.rng.randrange(10_100, 12_500, 10), ctx.rng.randint(1, 2),
                  ctx.rng.randint(1, 3), violate=True), train(ctx)]
    return Built(("一般", "主任", "課長"), lines)


def ent_no_external(ctx: Ctx) -> Built:
    lines = [meal(ctx, "交際費", ctx.rng.randrange(3_000, 6_000, 10), ctx.rng.randint(2, 5), 0, violate=True),
             train(ctx)]
    return Built(("一般", "主任"), lines)


def mtg_external(ctx: Ctx) -> Built:
    lines = [meal(ctx, "会議費", ctx.rng.randrange(800, 2_000, 10), ctx.rng.randint(2, 4), ctx.rng.randint(1, 2),
                  violate=True), train(ctx)]
    return Built(("一般", "主任"), lines)


def mtg_taxexcl_ok(ctx: Ctx) -> Built:
    lines = [meal(ctx, "会議費", 3_000, ctx.rng.randint(3, 8), 0), train(ctx)]
    return Built(("一般", "主任"), lines)


def mtg_over(ctx: Ctx) -> Built:
    lines = [meal(ctx, "会議費", ctx.rng.randrange(3_050, 3_600, 10), ctx.rng.randint(3, 8), 0, violate=True),
             train(ctx)]
    return Built(("一般", "主任"), lines)


def hotel_kacho_ok(ctx: Ctx) -> Built:
    city = ctx.rng.choice(CITIES)
    lines = [hotel(ctx, city, ctx.rng.randrange(12_000, 13_000, 10), ctx.rng.randint(1, 2)), train(ctx)]
    return Built(("課長",), lines, expect_approver="部長")


def hotel_shunin_over(ctx: Ctx) -> Built:
    city = ctx.rng.choice(CITIES)
    lines = [hotel(ctx, city, ctx.rng.randrange(10_050, 12_500, 10), ctx.rng.randint(1, 2), violate=True),
             shinkansen(ctx, city)]
    return Built(("一般", "主任"), lines)


def taxi_night_ok(ctx: Ctx) -> Built:
    boarding = ctx.rng.choice(("22:00", "23:35", "00:40", "02:15", "04:59"))
    lines = [taxi(ctx, ctx.rng.randrange(2_500, 8_500, 10), boarding), train(ctx)]
    return Built(("一般", "主任"), lines)


def taxi_day_ng(ctx: Ctx) -> Built:
    boarding = f"{ctx.rng.randint(9, 20):02d}:{ctx.rng.randrange(0, 60, 5):02d}"
    lines = [taxi(ctx, ctx.rng.randrange(1_800, 4_800, 10), boarding, ctx.rng.choice(TAXI_BAD_REASONS),
                  violate=True), train(ctx)]
    return Built(("一般", "主任"), lines)


def taxi_reason_ok(ctx: Ctx) -> Built:
    boarding = f"{ctx.rng.randint(9, 17):02d}:{ctx.rng.randrange(0, 60, 5):02d}"
    lines = [taxi(ctx, ctx.rng.randrange(3_000, 9_000, 10), boarding, ctx.rng.choice(policy.TAXI_ALLOWED_REASONS)),
             train(ctx)]
    return Built(("一般", "主任"), lines)


def receipt_missing(ctx: Ctx) -> Built:
    lines = [supplies(ctx, ctx.rng.randrange(5_000, 12_000, 10), receipt=False, violate=True),
             train(ctx),
             taxi(ctx, ctx.rng.randrange(2_000, 4_990, 10), ctx.rng.choice(("22:30", "23:10")), receipt=False)]
    return Built(("一般", "主任"), lines)


def deadline_ng(ctx: Ctx) -> Built:
    lines = [supplies(ctx, ctx.rng.randrange(3_000, 9_000, 10), day=ctx.days_back(ctx.rng.randint(61, 80)),
                      receipt=True, violate=True),
             train(ctx)]
    return Built(("一般", "主任"), lines)


def deadline_boundary_ok(ctx: Ctx) -> Built:
    lines = [supplies(ctx, ctx.rng.randrange(3_000, 9_000, 10), day=ctx.days_back(60), receipt=True),
             train(ctx)]
    return Built(("一般", "主任"), lines)


def fx_receipt_ng(ctx: Ctx) -> Built:
    lines = [fx_line(ctx, "消耗品費", "海外サイトでのソフトウェア購入", ctx.rng.randrange(5_100, 9_000, 10),
                     receipt=False, violate=True),
             train(ctx)]
    return Built(("一般", "主任"), lines)


def fx_ent_ok(ctx: Ctx) -> Built:
    external = ctx.rng.randint(1, 2)
    people = 1 + external
    currency = ctx.rng.choice(("USD", "EUR"))
    lines = [fx_line(ctx, "交際費", f"海外出張中の{ctx.rng.choice(EXTERNAL_COMPANIES)}との会食",
                     ctx.rng.randrange(6_000, 9_500, 10) * people, currency,
                     attendees={"internal": 1, "external": external}),
             train(ctx)]
    return Built(("一般", "主任"), lines)


def consumables_incl_trap(ctx: Ctx) -> Built:
    lines = [supplies(ctx, ctx.rng.randrange(30_100, 32_900, 10), receipt=True, violate=True), train(ctx)]
    return Built(("一般", "主任"), lines)


def multi_violation(ctx: Ctx) -> Built:
    boarding = f"{ctx.rng.randint(10, 18):02d}:{ctx.rng.randrange(0, 60, 5):02d}"
    lines = [supplies(ctx, ctx.rng.randrange(5_000, 9_000, 10), receipt=False, violate=True),
             taxi(ctx, ctx.rng.randrange(1_800, 4_800, 10), boarding, violate=True),
             train(ctx)]
    return Built(("一般", "主任"), lines)


BUILDERS: dict[str, Callable[[Ctx], Built]] = {
    "clean_kacho_band": clean_kacho_band,
    "clean_bucho_band": clean_bucho_band,
    "clean_honbucho_band": clean_honbucho_band,
    "escalation_kacho": escalation_kacho,
    "escalation_bucho": escalation_bucho,
    "escalation_honbucho": escalation_honbucho,
    "band_boundary_30000": band_boundary_30000,
    "ent_taxexcl_ok": ent_taxexcl_ok,
    "ent_over": ent_over,
    "ent_no_external": ent_no_external,
    "mtg_external": mtg_external,
    "mtg_taxexcl_ok": mtg_taxexcl_ok,
    "mtg_over": mtg_over,
    "hotel_kacho_ok": hotel_kacho_ok,
    "hotel_shunin_over": hotel_shunin_over,
    "taxi_night_ok": taxi_night_ok,
    "taxi_day_ng": taxi_day_ng,
    "taxi_reason_ok": taxi_reason_ok,
    "receipt_missing": receipt_missing,
    "deadline_ng": deadline_ng,
    "deadline_boundary_ok": deadline_boundary_ok,
    "fx_receipt_ng": fx_receipt_ng,
    "fx_ent_ok": fx_ent_ok,
    "consumables_incl_trap": consumables_incl_trap,
    "multi_violation": multi_violation,
}

# Six scenarios that should be approved and six that should be sent back.
VALIDATION_SCENARIOS = (
    "clean_bucho_band", "escalation_kacho", "ent_taxexcl_ok", "mtg_taxexcl_ok", "taxi_night_ok",
    "deadline_boundary_ok",
    "ent_over", "mtg_external", "hotel_shunin_over", "receipt_missing", "fx_receipt_ng", "consumables_incl_trap",
)


# --- companions -----------------------------------------------------------------
# Compliant lines that sit exactly on a rule boundary. The generator adds a few to
# each report, so one report needs several checks, as a real one does. They never
# add a violation; the generator re-checks that against the policy engine.

def companion_night_taxi(ctx: Ctx, grade: str) -> dict:
    return taxi(ctx, ctx.rng.randrange(2_000, 4_990, 10), ctx.rng.choice(("22:00", "04:59")), receipt=False)


def companion_deadline_edge(ctx: Ctx, grade: str) -> dict:
    return supplies(ctx, ctx.rng.randrange(1_000, 4_990, 10), day=ctx.days_back(policy.DEADLINE_DAYS),
                    receipt=False)


def companion_meeting_cap(ctx: Ctx, grade: str) -> dict:
    return meal(ctx, "会議費", policy.MEETING_LIMIT_PER_PERSON, ctx.rng.randint(2, 5), 0)


def companion_entertainment_cap(ctx: Ctx, grade: str) -> dict:
    return meal(ctx, "交際費", policy.ENTERTAINMENT_LIMIT_PER_PERSON, 1, 1)


def companion_supplies_under_cap(ctx: Ctx, grade: str) -> dict:
    return supplies(ctx, policy.CONSUMABLES_LIMIT_JPY - ctx.rng.choice((10, 20, 100)), receipt=True)


def companion_fx_small(ctx: Ctx, grade: str) -> dict:
    # A list price, not a target yen amount: the yen value lands anywhere between two integers.
    day = ctx.day()
    currency = ctx.rng.choice(("USD", "EUR"))
    price = ctx.rng.choice((9.99, 12.99, 14.99, 19.99, 24.99))
    return {"date": day, "category": "消耗品費", "description": "海外サイトでの電子書籍購入", "amount": price,
            "currency": currency, "tax_rate": 0, "receipt": False, "_violate": False}


def companion_hotel_cap(ctx: Ctx, grade: str) -> dict:
    return hotel(ctx, ctx.rng.choice(CITIES), policy.HOTEL_LIMIT_PER_NIGHT[grade], 1)


COMPANIONS: tuple[Callable[[Ctx, str], dict], ...] = (
    companion_night_taxi, companion_deadline_edge, companion_meeting_cap, companion_entertainment_cap,
    companion_supplies_under_cap, companion_fx_small, companion_hotel_cap,
)
