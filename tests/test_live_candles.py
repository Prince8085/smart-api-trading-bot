"""Current-candle high / low / close come from the ticks the backend received, filed by exchange time."""
from datetime import datetime, timedelta, timezone

import pandas as pd

from app.utils.live_candles import LiveCandles, exchange_time, merge_bar

EX, TOK = "NSE", "99926000"


def ms(h, m, s=0):
    """Exchange epoch-ms for 09-Dec-2026 h:m:s IST."""
    ist = datetime(2026, 12, 9, h, m, s)
    return int((ist - timedelta(hours=5, minutes=30)).replace(tzinfo=timezone.utc).timestamp() * 1000)


def test_exchange_time_is_epoch_ms_in_ist():
    assert exchange_time(1796797145000) == datetime(2026, 12, 9, 11, 49, 5)
    assert exchange_time(0) is None and exchange_time(None) is None and exchange_time("x") is None


def test_a_spike_between_two_browser_polls_is_in_the_candle(market_time):
    lc = LiveCandles()
    for sec, px in ((1, 100.0), (2, 105.0), (3, 99.0), (4, 101.0)):   # poll 1 sees 100, poll 2 sees 101
        lc.add(EX, TOK, px, ms(10, 30, sec))
    bar = lc.bar(EX, TOK, 5)
    assert (bar["open"], bar["high"], bar["low"], bar["close"]) == (100.0, 105.0, 99.0, 101.0)
    assert 105.0 not in (100.0, 101.0) and 99.0 not in (100.0, 101.0), "polling at 100 and 101 would have missed both"


def test_a_late_tick_goes_to_its_own_candle_not_the_forming_one(market_time):
    lc = LiveCandles()
    lc.add(EX, TOK, 100.0, ms(10, 29, 50))
    lc.add(EX, TOK, 101.0, ms(10, 30, 1))
    lc.add(EX, TOK, 130.0, ms(10, 29, 59))      # stamped 10:29:59 but received after the 10:30 candle started
    old = lc.bar(EX, TOK, 5, at=datetime(2026, 12, 9, 10, 29, 59))
    new = lc.bar(EX, TOK, 5, at=datetime(2026, 12, 9, 10, 30, 1))
    assert old["high"] == 130.0                  # it belongs to the 10:25 candle
    assert new["high"] == 101.0 and new["open"] == 101.0   # and the forming candle is untouched
    assert lc.stats["late"] == 1


def test_open_and_close_follow_exchange_time_not_arrival_order(market_time):
    lc = LiveCandles()
    lc.add(EX, TOK, 110.0, ms(10, 31, 30))      # arrives first, but happened last
    lc.add(EX, TOK, 100.0, ms(10, 31, 5))       # arrives second, but happened first
    bar = lc.bar(EX, TOK, 5)
    assert bar["open"] == 100.0 and bar["close"] == 110.0


def test_ticks_in_the_same_second_use_arrival_order(market_time):
    lc = LiveCandles()
    lc.add(EX, TOK, 100.0, ms(10, 31, 5))
    lc.add(EX, TOK, 100.5, ms(10, 31, 5))
    assert lc.bar(EX, TOK, 5)["close"] == 100.5


def test_ticks_without_a_usable_time_are_dropped_not_filed(market_time):
    lc = LiveCandles()
    lc.add(EX, TOK, 100.0, ms(10, 30, 1))
    assert lc.add(EX, TOK, 500.0, 0) == "bad_time"
    assert lc.add(EX, TOK, 500.0, None) == "bad_time"
    assert lc.add(EX, TOK, 500.0, ms(14, 0, 0)) == "future"     # clock is frozen at 10:30
    bar = lc.bar(EX, TOK, 5)
    assert bar["high"] == 100.0
    assert lc.stats["bad_time"] == 2 and lc.stats["future"] == 1


def test_bigger_candles_are_assembled_from_minute_bars(market_time):
    market_time["now"] = datetime(2026, 12, 9, 10, 40)
    lc = LiveCandles()
    for minute, px in ((31, 100.0), (32, 104.0), (34, 98.0), (35, 120.0)):
        lc.add(EX, TOK, px, ms(10, minute, 10))
    first = lc.bar(EX, TOK, 5, at=datetime(2026, 12, 9, 10, 32))
    assert (first["open"], first["high"], first["low"], first["close"]) == (100.0, 104.0, 98.0, 98.0)
    assert lc.bar(EX, TOK, 5, at=datetime(2026, 12, 9, 10, 36))["open"] == 120.0
    assert lc.bar(EX, TOK, 15, at=datetime(2026, 12, 9, 10, 36))["high"] == 120.0


def test_bars_are_per_instrument(market_time):
    lc = LiveCandles()
    lc.add(EX, TOK, 100.0, ms(10, 30, 1))
    lc.add("NFO", "555", 7.0, ms(10, 30, 1))
    assert lc.bar(EX, TOK, 5)["high"] == 100.0 and lc.bar("NFO", "555", 5)["high"] == 7.0


def test_merge_keeps_exchange_open_and_widest_range_with_newest_close():
    rest = dict(open=100.0, high=110.0, low=95.0, close=104.0)      # exchange candle, includes ticks from before we connected
    ticks = dict(open=103.0, high=108.0, low=101.0, close=107.0)
    assert merge_bar(rest, ticks) == dict(open=100.0, high=110.0, low=95.0, close=107.0)
    assert merge_bar(None, ticks) == ticks and merge_bar(rest, None) == rest


def test_no_ticks_means_no_candle():
    assert LiveCandles().bar(EX, TOK, 5) is None
    assert pd.Timestamp("2026-12-09 10:30") == pd.Timestamp(datetime(2026, 12, 9, 10, 30))
