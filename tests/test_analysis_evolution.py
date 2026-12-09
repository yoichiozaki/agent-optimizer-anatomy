from analysis.evolution import build, highlights, row_values


def test_values_count_only_when_one_of_the_rounds_rows_contains_them():
    queries = {"train-01": "EXP-2026-1111 を審査してください。受付番号: R-261111",
               "train-02": "EXP-2026-2222 を審査してください。受付番号: R-262222"}
    reports = {"EXP-2026-1111": {"lines": [{"amount": 24.99, "currency": "USD"}, {"amount": 1000, "currency": "JPY"}]},
               "EXP-2026-2222": {"lines": [{"amount": 9.99, "currency": "EUR"}]}}
    values = row_values(["train-01"], queries, reports)
    found, other = highlights("例: EXP-2026-1111、R-261111、USD 24.99、R-262222、9.99 EUR", values)
    assert [(h["text"], h["kind"], h["rows"]) for h in found] == [
        ("EXP-2026-1111", "report_id", ["train-01"]),
        ("R-261111", "receipt", ["train-01"]),
        ("USD 24.99", "amount", ["train-01"]),
    ]
    assert other == ["R-262222", "9.99 EUR"]


def test_evolution_follows_the_rounds_in_the_article():
    rounds = build()["rounds"]
    order = ["instructions", "skill:foreign-currency", "skill:per-person-check", "tools"]
    assert [r["component"] for r in rounds] == order * 2 + ["instructions"]
    assert [(r["round"], r["candidate"]) for r in rounds if r["accepted"]] == [(4, 1), (8, 2), (9, 3)]
    assert rounds[8]["parent"] == "candidate_2"
    assert rounds[8]["origins"] == {"instructions": 9, "skill:foreign-currency": 0, "skill:per-person-check": 0, "tools": 8}
    assert {h["text"] for h in rounds[3]["highlights"]} == {"R-262908", "24.99 USD", "9.99 EUR"}
    assert [r["round"] for r in rounds if not any(h["kind"] == "receipt" for h in r["highlights"])] == [6]
