from analysis.costs import price_of

PRICES = {"models": {"gpt-5.4": {"input_jpy": 3.0}, "gpt-5.4-mini": {"input_jpy": 1.0}}}


def test_price_of_does_not_confuse_a_model_with_its_prefix():
    assert price_of(PRICES, "gpt-5.4-mini") == {"input_jpy": 1.0}
    assert price_of(PRICES, "gpt-5.4-mini-2026-03-17") == {"input_jpy": 1.0}
    assert price_of(PRICES, "gpt-5.4-2026-03-05") == {"input_jpy": 3.0}
    assert price_of(PRICES, "gpt-5.4-nano") is None
