from datetime import datetime

import numpy as np
import pandas as pd

from app.analysis.structure import higher_bars, read_structure, timeframe_views


def bars(closes, start="2026-12-09 09:15", freq="5min"):
    c = np.array(closes, dtype=float)
    return pd.DataFrame(dict(open=c, high=c + 1, low=c - 1, close=c, volume=0.0),
                        index=pd.date_range(start, periods=len(c), freq=freq))


def zigzag(points, leg=4):
    """Straight legs between turning points."""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        out += list(np.linspace(a, b, leg + 1)[1:])
    return out


def test_higher_highs_and_higher_lows_is_an_uptrend():
    s = read_structure(bars(zigzag([100, 120, 110, 135, 125, 150, 140])))
    assert s["trend"] == "up" and s["swing_high"] == 151 and s["swing_low"] == 124


def test_lower_highs_and_lower_lows_is_a_downtrend():
    assert read_structure(bars(zigzag([150, 130, 140, 115, 125, 100, 110])))["trend"] == "down"


def test_mixed_swings_are_a_range():
    assert read_structure(bars(zigzag([100, 120, 100, 120, 100, 120, 100])))["trend"] == "range"


def test_too_few_swings_is_unclear_not_a_guess():
    assert read_structure(bars(range(100, 130)))["trend"] == "unclear"


def test_closing_beyond_the_last_swing_is_called_out():
    s = read_structure(bars(zigzag([100, 120, 110, 135, 125, 150, 140, 170])))
    assert "upar nikal" in s["text"]


def test_higher_timeframe_bars_start_at_the_open_and_skip_the_unfinished_one(market_time):
    market_time["now"] = datetime(2026, 12, 9, 11, 0)
    five = bars(range(100, 121))  # 09:15 .. 10:55
    hour = higher_bars(five, 60)
    assert list(hour.index.strftime("%H:%M")) == ["09:15"]  # 10:15 hour is still running
    assert hour.iloc[0].open == 100 and hour.iloc[0].close == 111 and hour.iloc[0].high == 112


def test_views_say_when_timeframes_disagree(market_time):
    market_time["now"] = datetime(2026, 12, 30, 15, 30)
    # long rise on the big picture, then a short falling zig-zag at the end
    day = lambda d, c: bars(c, start=f"2026-12-{d} 09:15")
    up = zigzag([100, 400, 300, 650, 550, 900, 800, 1100], leg=60)
    frames = [day(f"{10 + i:02d}", up[i * 60:(i + 1) * 60]) for i in range(7)]
    frames.append(day("17", zigzag([1100, 1070, 1090, 1050, 1070, 1030, 1050], leg=6)))
    out = timeframe_views(pd.concat(frames), 5)
    by = {v["tf"]: v["trend"] for v in out["rows"]}
    assert set(by) == {"5 min", "15 min", "1 ghanta"}
    assert by["5 min"] == "down" and by["1 ghanta"] == "up"
    assert "takra" in out["summary"]


def test_timeframes_smaller_than_the_chart_are_not_invented(market_time):
    market_time["now"] = datetime(2026, 12, 9, 15, 30)
    out = timeframe_views(bars(range(100, 125), freq="15min"), 15)
    assert [v["tf"] for v in out["rows"]] == ["15 min", "1 ghanta"]
