"""Strategy engine + backtester on synthetic candles (no network)."""
import numpy as np
import pandas as pd

from app.backtest.backtester import Backtester
from app.strategy.engine import StrategyEngine


def synthetic(days=40, seed=7):
    rng = np.random.default_rng(seed)
    frames, px = [], 25000.0
    day = pd.Timestamp("2026-09-01")
    while len(frames) < days:
        if day.weekday() < 5:
            idx = pd.date_range(day + pd.Timedelta(hours=9, minutes=15), periods=75, freq="5min")
            drift = rng.choice([-1, 1]) * rng.uniform(0, 0.0006)  # some trend days
            r = drift + rng.normal(0, 0.0012, 75)
            c = px * np.exp(np.cumsum(r))
            o = np.r_[px, c[:-1]]
            h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.0004, 75)))
            lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.0004, 75)))
            frames.append(pd.DataFrame(dict(open=o, high=h, low=lo, close=c, volume=0.0), index=idx))
            px = c[-1]
        day += pd.Timedelta(days=1)
    return pd.concat(frames)


def test_prepare_has_no_lookahead_in_noise_area(settings):
    eng = StrategyEngine(settings)
    d = eng.prepare(synthetic())
    first_days = sorted(set(d.index.date))[:10]
    assert d[d.index.date <= first_days[-1]]["noise_sigma"].isna().all(), "needs 10+ previous days"
    assert d["noise_ub"].notna().any()
    # changing a future candle must not change today's boundaries
    d2_src = synthetic()
    d2_src.iloc[-1, d2_src.columns.get_loc("close")] *= 1.05
    d2 = eng.prepare(d2_src)
    assert np.allclose(d["noise_ub"].iloc[:-75].fillna(0), d2["noise_ub"].iloc[:-75].fillna(0))


def test_backtest_runs_with_smart_strikes(settings):
    settings.update({"capital": 500000, "min_score": 50})
    res = Backtester(StrategyEngine(settings), settings).run(synthetic(), "NIFTY", lot_size=65,
                                                            iv_by_day={})
    assert "error" not in res
    assert res["trades"] >= 1
    for t in res["trades_list"]:
        assert t["setup"] == "noise_breakout"
        assert t["exit_time"] > t["entry_time"]
