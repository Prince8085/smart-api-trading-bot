from datetime import datetime

import pandas as pd

from app.bot import TradingBot
from app.strategy.engine import StrategyEngine


def candles(start, n, minutes=5):
    today = pd.date_range(start, periods=n, freq=f"{minutes}min")
    idx = pd.date_range("2026-12-08 09:15", periods=75, freq=f"{minutes}min").append(today)  # + yesterday for warm-up
    return pd.DataFrame(dict(open=100.0, high=101.0, low=99.0, close=100.0, volume=0.0), index=idx)


class Feed:
    """Like Angel One: history includes the candle that is still forming."""

    is_simulation = True

    def __init__(self, df):
        self.df = df

    def get_historical_data(self, *a, **kw):
        return self.df

    def get_ltp(self, *a, **kw):
        return 100.0

    def is_expiry_day(self, symbol):
        return False


class PM:
    def is_trading_allowed(self, exchange):
        return True, ""


def scan(settings, df):
    bot = TradingBot.__new__(TradingBot)
    bot.settings, bot.api, bot.engine, bot.pm = settings, Feed(df), StrategyEngine(settings), PM()
    bot.signals, bot.frames = {}, {}
    return bot.scan_symbol("NIFTY", with_options=False)


def test_scan_ignores_the_candle_that_is_still_forming(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 27)
    df = candles("2026-12-09 09:15", 15)  # last bar starts 10:25, closes 10:30
    assert scan(settings, df)["bar_time"] == "2026-12-09 10:20:00"


def test_scan_uses_the_candle_as_soon_as_it_closes(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 30)
    df = candles("2026-12-09 09:15", 60)  # extends past "now"; only bars closed by 10:30 count
    assert scan(settings, df)["bar_time"] == "2026-12-09 10:25:00"


def test_bot_does_not_signal_on_delayed_yahoo_candles(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 30)
    df = candles("2026-12-09 09:15", 15)
    df.attrs["source"] = "yahoo"
    res = scan(settings, df)
    assert res["signal"] == "HOLD" and "Yahoo" in res["blocked_by"][0]
