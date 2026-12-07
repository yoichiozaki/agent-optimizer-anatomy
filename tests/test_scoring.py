from anatomy.scoring import parse_answer, score

EXPECTED = {"decision": "差戻し", "violations": ["L2", "L4"], "reimbursable_jpy": 12_300, "approver": "なし"}


def test_parses_plain_answer():
    text = "審査しました。\n判定: 差戻し\n違反明細: L2, L4\n精算可能額: 12,300円\n承認者: なし"
    assert score(EXPECTED, text)["exact"]


def test_tolerates_full_width_markdown_and_variants():
    text = "**判定**：差し戻し\n**違反明細**：Ｌ４、Ｌ２\n**精算可能額**：１２，３００円\n**承認者**：なし"
    result = score(EXPECTED, text)
    assert result["fields"] == {"decision": True, "violations": True, "reimbursable_jpy": True, "approver": True}


def test_uses_last_occurrence_of_each_field():
    text = "判定: 承認（仮）\n…再確認…\n判定: 差戻し\n違反明細: L2, L4\n精算可能額: 12300 円\n承認者: なし"
    assert parse_answer(text)["decision"] == "差戻し"


def test_distinguishes_honbucho_from_bucho():
    assert parse_answer("承認者: 本部長")["approver"] == "本部長"
    assert parse_answer("承認者: 部長")["approver"] == "部長"


def test_trailing_explanations_do_not_change_the_reading():
    assert parse_answer("承認者: 役員（申請者が本部長のため）")["approver"] == "役員"
    assert parse_answer("判定: 承認（差戻し事由なし）")["decision"] == "承認"
    assert parse_answer("違反明細: なし（L1〜L3 はすべて規程内）")["violations"] == []
    assert parse_answer("違反明細: L2、L4（L5 は規程内）")["violations"] == ["L2", "L4"]
    assert parse_answer("精算可能額: L1 と L3 の合計 12,300円")["reimbursable_jpy"] == 12_300


def test_missing_fields_are_none():
    assert parse_answer("規程を確認できませんでした。") == {
        "decision": None, "violations": None, "reimbursable_jpy": None, "approver": None,
    }
    assert parse_answer("違反明細: なし")["violations"] == []
