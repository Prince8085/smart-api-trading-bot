from datetime import datetime

import numpy as np
import pandas as pd

from app.analysis.chart_decoder import decode, next_check_time
from app.strategy.engine import StrategyEngine


def trend_frame(settings, step):
    """20 sessions of 5-min candles drifting by `step` points per bar, last bar closing 11:00."""
    days = pd.bdate_range("2026-11-12", "2026-12-09")
    idx = []
    for d in days:
        end = "10:55" if d == days[-1] else "15:25"
        idx += list(pd.date_range(f"{d.date()} 09:15", f"{d.date()} {end}", freq="5min"))
    close = 25000 + step * np.arange(len(idx))
    df = pd.DataFrame(dict(open=close - step, high=close + 5, low=close - step - 5, close=close, volume=0.0),
                      index=pd.DatetimeIndex(idx))
    return StrategyEngine(settings).prepare(df, bar_minutes=5)


def run(settings, frame, **kw):
    engine = StrategyEngine(settings)
    args = dict(symbol="NIFTY", frame=frame, price=float(frame["close"].iloc[-1]), result=engine.evaluate(frame),
                option_ctx=None, settings=settings, market_open=True)
    args.update(kw)
    return decode(**args)


def test_rising_market_reads_bullish_and_falling_reads_bearish(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 11, 0)
    up, down = run(settings, trend_frame(settings, 1.0)), run(settings, trend_frame(settings, -1.0))
    assert up["bias"]["score"] > 40 and down["bias"]["score"] < -40


def test_levels_are_sorted_high_to_low_and_split_around_price(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 11, 0)
    out = run(settings, trend_frame(settings, 1.0))
    prices = [lv["price"] for lv in out["levels"]]
    assert prices == sorted(prices, reverse=True) and prices
    for lv in out["levels"]:
        assert lv["kind"] == ("resistance" if lv["price"] > out["price"] else "support")


def test_action_never_says_buy_when_the_bot_rules_say_hold(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 11, 0)
    frame = trend_frame(settings, 1.0)
    held = dict(signal="HOLD", candidate_direction="BUY_CE", blocked_by=["Score 60 < required 80"], score=60)
    out = run(settings, frame, result=held)
    assert out["action"]["verdict"] == "WAIT"
    assert "Score 60 < required 80" in out["action"]["why"]


def test_action_follows_a_bot_signal(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 11, 0)
    sig = dict(signal="BUY_PE", candidate_direction="BUY_PE", blocked_by=[], score=88, name="Momentum",
               sl_spot=25100.0, target_spot=24800.0)
    out = run(settings, trend_frame(settings, -1.0), result=sig)
    assert out["action"]["verdict"] == "PUT"


def test_closed_market_gives_no_trade_call(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 18, 0)
    sig = dict(signal="BUY_CE", candidate_direction="BUY_CE", blocked_by=[], score=90)
    out = run(settings, trend_frame(settings, 1.0), result=sig, market_open=False)
    assert out["action"]["verdict"] == "CLOSED"


def test_next_check_skips_lunch_and_stops_after_entry_end(settings):
    assert next_check_time(datetime(2026, 12, 9, 9, 20), settings) == "10:00"
    assert next_check_time(datetime(2026, 12, 9, 11, 40), settings) == "13:30"
    assert next_check_time(datetime(2026, 12, 9, 14, 31), settings) is None


def test_after_entry_cutoff_scenarios_do_not_promise_a_bot_trade(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 15, 5)
    out = run(settings, trend_frame(settings, 1.0))
    assert not any("setup check karega" in s["then"] for s in out["scenarios"])
    assert any("entry band" in s["then"] for s in out["scenarios"])


def test_change_uses_the_exchange_previous_close_when_known(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 11, 0)
    out = run(settings, trend_frame(settings, 1.0), price=30000.0, official_close=29900.0)
    assert out["change"] == 100.0 and out["change_pct"] == 0.33
    assert {"name": "Kal ka close", "price": 29900.0, "kind": "support"} in out["levels"]


def test_decoder_reports_structure_on_three_timeframes_without_changing_the_verdict(settings, market_time):
    market_time["now"] = datetime(2026, 12, 9, 11, 0)
    held = dict(signal="HOLD", blocked_by=["x"], score=0)
    out = run(settings, trend_frame(settings, 1.0), result=held)
    assert [v["tf"] for v in out["structure"]["rows"]] == ["5 min", "15 min", "1 ghanta"]
    assert out["structure"]["summary"] and out["action"]["verdict"] == "WAIT"
