from app.api.smart_api_wrapper import SmartAPIWrapper


def test_fallback_never_returns_a_different_candle_size():
    api = SmartAPIWrapper.__new__(SmartAPIWrapper)  # no login needed
    for interval in ("ONE_DAY", "THREE_MINUTE", "ONE_HOUR"):
        assert api._yf_fallback("ICICIBANK", interval, 40).empty
