from anatomy import policy

RATES = {"USD": {"2026-11-10": 150.37}}


def make_report(lines, submitted="2026-11-30"):
    for number, line in enumerate(lines, start=1):
        line.setdefault("line_id", f"L{number}")
        line.setdefault("date", "2026-11-10")
        line.setdefault("currency", "JPY")
        line.setdefault("tax_rate", 10)
        line.setdefault("receipt", True)
    return {"report_id": "EXP-TEST", "employee_id": "E0", "submitted_on": submitted, "lines": lines}


def run(lines, grade="一般", submitted="2026-11-30"):
    return policy.evaluate(make_report(lines, submitted), {"grade": grade}, RATES)


def test_tax_excluded_and_fx_floor():
    assert policy.tax_excluded(11_000, 10) == 10_000
    assert policy.tax_excluded(11_009, 10) == 10_008
    assert policy.to_jpy(33.33, "USD", 150.37) == 5011  # 5011.8321 floored


def test_taxi_window_boundaries():
    assert policy.taxi_allowed("22:00", None)
    assert policy.taxi_allowed("04:59", None)
    assert not policy.taxi_allowed("05:00", None)
    assert not policy.taxi_allowed("21:59", None)
    assert policy.taxi_allowed("14:00", "重い荷物の運搬")


def test_approver_bands_and_escalation():
    assert policy.approver_for(30_000, "一般") == "課長"
    assert policy.approver_for(30_001, "主任") == "部長"
    assert policy.approver_for(100_001, "一般") == "本部長"
    assert policy.approver_for(10_000, "課長") == "部長"
    assert policy.approver_for(10_000, "部長") == "本部長"
    assert policy.approver_for(200_000, "課長") == "本部長"
    assert policy.approver_for(5_000, "本部長") == "役員"


def test_entertainment_compares_tax_excluded_per_person():
    ok = run([{"category": "交際費", "amount": 44_000, "attendees": {"internal": 2, "external": 2}}])
    assert ok.decision == "承認" and ok.approver == "部長"
    over = run([{"category": "交際費", "amount": 44_044, "attendees": {"internal": 2, "external": 2}}])
    assert over.violation_lines == ["L1"]


def test_meeting_rejects_external_attendees():
    result = run([{"category": "会議費", "amount": 2_200, "attendees": {"internal": 2, "external": 1}}])
    assert result.decision == "差戻し"
    assert result.lines[0].violations == ["会議費に社外参加者"]


def test_consumables_limit_uses_tax_included_amount():
    result = run([{"category": "消耗品費", "amount": 31_900}])
    assert result.violation_lines == ["L1"]
    assert result.lines[0].tax_excluded_jpy < policy.CONSUMABLES_LIMIT_JPY


def test_receipt_threshold_applies_after_fx_conversion():
    result = run([{"category": "消耗品費", "amount": 33.33, "currency": "USD", "tax_rate": 0, "receipt": False}])
    assert result.lines[0].amount_jpy == 5011
    assert result.violation_lines == ["L1"]
    assert "経費規程 第7条（外貨建て）" in result.articles


def test_deadline_counts_days_after_use():
    on_time = run([{"category": "消耗品費", "amount": 3_000, "date": "2026-10-01"}], submitted="2026-11-30")
    late = run([{"category": "消耗品費", "amount": 3_000, "date": "2026-09-30"}], submitted="2026-11-30")
    assert on_time.decision == "承認"
    assert late.violation_lines == ["L1"]


def test_reimbursable_excludes_violating_lines():
    result = run([
        {"category": "交通費", "amount": 1_200, "receipt": False, "transport": {"mode": "電車"}},
        {"category": "消耗品費", "amount": 8_000, "receipt": False},
    ])
    assert result.violation_lines == ["L2"]
    assert result.reimbursable_jpy == 1_200
    assert result.approver == "なし"


def test_hotel_limit_depends_on_grade():
    line = {"category": "宿泊費", "amount": 13_200, "nights": 1}
    assert run([dict(line)], grade="主任").decision == "差戻し"
    assert run([dict(line)], grade="課長").decision == "承認"
