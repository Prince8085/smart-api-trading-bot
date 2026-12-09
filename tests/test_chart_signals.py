import numpy as np
import pandas as pd
import pytest

from app.analysis.chart_signals import (NOT_RECORDED, events_for_bar, merge_levels, session_events, swing_pair,
                                        verify_no_lookahead, watch_for)
from app.analysis.signal_trace import SignalTrace
from app.strategy.engine import StrategyEngine


def walk(seed=3, days=9):
    """Choppy multi-day 5-min candles with a few big swings, so pivots, watches and some signals occur."""
    rng = np.random.default_rng(seed)
    idx = []
    for d in pd.bdate_range("2026-11-16", periods=days):
        idx += list(pd.date_range(f"{d.date()} 09:15", f"{d.date()} 15:25", freq="5min"))
    n = len(idx)
    wave = 60 * np.sin(np.arange(n) / 9.0) + np.cumsum(rng.normal(0, 4, n))
    close = 25000 + wave
    open_ = np.r_[close[0], close[:-1]]
    spread = rng.uniform(2, 14, n)
    df = pd.DataFrame(dict(open=open_, high=np.maximum(open_, close) + spread, low=np.minimum(open_, close) - spread,
                           close=close, volume=0.0), index=pd.DatetimeIndex(idx))
    return df


@pytest.fixture
def eng(settings):
    return StrategyEngine(settings)


def test_swing_pair_never_moves_when_future_candles_arrive(eng):
    raw = walk()
    full = eng.prepare(raw, bar_minutes=5)
    for i in range(60, len(raw), 7):
        pre = eng.prepare(raw.iloc[:i + 1], bar_minutes=5)
        a, b = swing_pair(pre, len(pre) - 1), swing_pair(full, i)
        assert (a is None) == (b is None)
        if a:
            assert (a["p1"]["price"], a["p1"]["index"], a["p2"]["price"], a["p2"]["index"]) == \
                   (b["p1"]["price"], b["p1"]["index"], b["p2"]["price"], b["p2"]["index"])


def test_swing_candle_and_confirmation_time_are_separate(eng):
    full = eng.prepare(walk(), bar_minutes=5)
    pair = next(p for p in (swing_pair(full, i) for i in range(80, len(full))) if p)
    p2 = pair["p2"]
    assert p2["candle_time"] != p2["confirmed_time"]
    assert p2["confirmed_after_bars"] == 3
    fib = {x["ratio"]: x for x in pair["levels"]}
    assert [r for r, x in fib.items() if x["default"]] == [0.382, 0.5, 0.618]
    mid = (pair["p1"]["price"] + pair["p2"]["price"]) / 2
    assert fib[0.5]["price"] == pytest.approx(mid, abs=0.01)


def test_confirmed_marker_exists_only_where_the_strategy_signalled(eng, settings):
    full = eng.prepare(walk(days=12), bar_minutes=5)
    evs = session_events(eng, settings, full, 31, len(full) - 1)
    confirmed = {e["bar_time"] for e in evs if e["kind"] == "confirmed"}
    signalled = {str(full.index[i]) for i in range(31, len(full)) if eng.evaluate(full, i)["signal"] in ("BUY_CE", "BUY_PE")}
    assert confirmed == signalled
    assert evs, "the synthetic walk should produce at least a watch"


def test_green_candle_or_touch_alone_is_never_confirmed(eng, settings):
    full = eng.prepare(walk(), bar_minutes=5)
    for i in range(31, len(full)):
        ev = events_for_bar(eng, settings, full, i)
        if eng.evaluate(full, i)["signal"] == "HOLD":
            assert ev is None or ev["kind"] != "confirmed"


def test_every_marker_has_reasons_with_numbers(eng, settings):
    full = eng.prepare(walk(days=12), bar_minutes=5)
    evs = session_events(eng, settings, full, 31, len(full) - 1)
    assert evs
    for e in evs:
        assert e["reasons"] and any(ch.isdigit() for r in e["reasons"] for ch in r)
        assert e["checks"] and all({"name", "ok", "value", "rule"} <= set(c) for c in e["checks"])
        if e["kind"] == "confirmed":
            assert all(c["ok"] for c in e["checks"]), "a confirmed setup must have passed every listed check"
        else:
            assert "confirm nahi" in e["summary"]


def test_rejected_watch_explains_wick_cross_without_close(eng, settings):
    full = eng.prepare(walk(days=20, seed=5), bar_minutes=5)
    texts = [e["reasons"][0] for e in session_events(eng, settings, full, 31, len(full) - 1) if e["kind"] == "watch_rejected"]
    assert any("Wick" in t and "band hui" in t for t in texts), texts[:5]


def test_replay_is_repaint_free(eng, settings):
    raw = walk(days=6)
    full = eng.prepare(raw, bar_minutes=5)
    day = raw.index[-1].date()
    pos = [k for k, t in enumerate(full.index) if t.date() == day]
    evs = session_events(eng, settings, full, pos[0], pos[-1])
    out = verify_no_lookahead(eng, settings, raw, 5, evs)
    assert out["bars_checked"] > 50 and out["repaint_free"], out["mismatches"][:3]


def test_watch_uses_previous_atr_and_needs_a_real_move(eng):
    full = eng.prepare(walk(), bar_minutes=5)
    for i in range(40, 120):
        w = watch_for(full, i)
        if w:
            assert w["atr"] == float(full["atr"].iloc[i - 1])
            r = full.iloc[i]
            big = max(r["high"] - r["open"], r["open"] - r["low"]) >= 2.0 * w["atr"]
            assert big or w["cross"] == "trigger"


def test_merge_levels_joins_same_price_into_one_line():
    rows = [dict(name="ORL", price=25912.95), dict(name="IBL", price=25912.95), dict(name="PDL", price=25873.95),
            dict(name="BSL", price=26041.85), dict(name="BSL", price=26041.85), dict(name="IBH", price=26041.85)]
    out = merge_levels(rows)
    assert [(r["name"], r["price"]) for r in out] == [("BSL + BSL + IBH", 26041.85), ("ORL + IBL", 25912.95), ("PDL", 25873.95)]


def test_unrecorded_facts_say_not_recorded(tmp_path):
    t = SignalTrace(str(tmp_path / "trace.jsonl"))
    out = t.lookup("NIFTY", "2026-12-09 11:55:00")
    assert set(out.values()) == {NOT_RECORDED}
