"""A scan keeps closed candles and only asks Angel for what is new (measured: full re-downloads were 80-98% of scan time)."""
from datetime import datetime

import pandas as pd
from test_closed_candles import PM

from app.bot import TradingBot
from app.strategy.engine import StrategyEngine


def day(date, start, end):
    idx = pd.date_range(f"{date} {start}", f"{date} {end}", freq="5min")
    return pd.DataFrame(dict(open=100.0, high=101.0, low=99.0, close=100.0, volume=0.0), index=idx)


class Feed:
    """Angel-like: returns candles up to and including the one forming at the frozen clock; records every request."""

    is_simulation = True

    def __init__(self, now_fn):
        self.now_fn = now_fn
        self.calls = []
        self.source = "angel"

    def get_historical_data(self, symbol, exchange, tf, days=5):
        self.calls.append(days)
        now = pd.Timestamp(self.now_fn())
        full = day("2026-12-08", "09:15", "15:25").index.append(day("2026-12-09", "09:15", "15:25").index)
        idx = full[full <= now]
        if days == 1:
            idx = idx[idx >= now.normalize() - pd.Timedelta(days=1)]
        df = pd.DataFrame(dict(open=100.0, high=101.0, low=99.0, close=100.0, volume=0.0), index=idx)
        df.attrs["source"] = self.source
        df.attrs["truncated"] = False
        return df

    def get_ltp(self, *a, **kw):
        return 100.0

    def is_expiry_day(self, symbol):
        return False


def make_bot(settings, market_time):
    bot = TradingBot.__new__(TradingBot)
    bot.settings, bot.api, bot.engine, bot.pm = settings, Feed(lambda: market_time["now"]), StrategyEngine(settings), PM()
    bot.signals, bot.frames = {}, {}
    return bot


def test_second_scan_in_the_same_candle_makes_no_history_call(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 31)
    bot = make_bot(settings, market_time)
    bot.scan_symbol("NIFTY", with_options=False)
    market_time["now"] = datetime(2026, 12, 9, 10, 33)
    res = bot.scan_symbol("NIFTY", with_options=False)
    assert bot.api.calls == [30], "one full download, then nothing until a new candle closes"
    assert res["bar_time"] == "2026-12-09 10:25:00"


def test_a_new_closed_candle_costs_one_small_fetch_and_is_used(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 31)
    bot = make_bot(settings, market_time)
    bot.scan_symbol("NIFTY", with_options=False)
    market_time["now"] = datetime(2026, 12, 9, 10, 35, 5)       # the 10:30 candle has just closed
    res = bot.scan_symbol("NIFTY", with_options=False)
    assert bot.api.calls == [30, 1]
    assert res["bar_time"] == "2026-12-09 10:30:00"
    assert len(bot.frames["NIFTY"]) > 75                         # the old candles are still there


def test_cached_result_equals_a_fresh_full_download(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 31)
    cached = make_bot(settings, market_time)
    cached.scan_symbol("NIFTY", with_options=False)
    market_time["now"] = datetime(2026, 12, 9, 11, 0, 5)
    a = cached.scan_symbol("NIFTY", with_options=False)
    fresh = make_bot(settings, market_time)
    b = fresh.scan_symbol("NIFTY", with_options=False)
    assert a["bar_time"] == b["bar_time"] and a["score"] == b["score"] and a["signal"] == b["signal"]
    pd.testing.assert_frame_equal(cached.frames["NIFTY"], fresh.frames["NIFTY"])


def test_delayed_yahoo_data_is_never_cached_or_mixed_in(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 31)
    bot = make_bot(settings, market_time)
    bot.api.source = "yahoo"
    res = bot.scan_symbol("NIFTY", with_options=False)
    assert res["signal"] == "HOLD" and "Yahoo" in res["blocked_by"][0]
    bot.api.source = "angel"
    bot.scan_symbol("NIFTY", with_options=False)
    assert bot.api.calls == [30, 30], "a Yahoo answer must not count as a cached download"
    market_time["now"] = datetime(2026, 12, 9, 10, 35, 5)
    bot.api.source = "yahoo"                                      # the tail fetch falls back to Yahoo
    res = bot.scan_symbol("NIFTY", with_options=False)
    assert res["signal"] == "HOLD" and "Yahoo" in res["blocked_by"][0]
    assert bot._hist[("NIFTY", settings.get("timeframe"))]["df"].attrs["source"] == "angel"


def test_a_new_day_downloads_the_full_history_again(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 31)
    bot = make_bot(settings, market_time)
    bot.scan_symbol("NIFTY", with_options=False)
    market_time["now"] = datetime(2026, 12, 10, 10, 31)
    bot.scan_symbol("NIFTY", with_options=False)
    assert bot.api.calls[0] == 30 and bot.api.calls[1] == 30
