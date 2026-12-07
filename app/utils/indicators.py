"""
Dependency-free indicator library (pandas/numpy only).

Replaces the external `ta` / TA-Lib dependency and fixes the old VWAP bug
(index candles have zero volume, which made VWAP = 0 and the bot read every
candle as "price above VWAP" -> permanent bullish bias).
"""
import numpy as np
import pandas as pd


def ema(s, span):
    return s.ewm(span=span, adjust=False).mean()


def rma(s, n):
    """Wilder's smoothing."""
    return s.ewm(alpha=1.0 / n, adjust=False).mean()


def true_range(df):
    prev_close = df["close"].shift(1)
    return pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)


def atr(df, n=14):
    return rma(true_range(df), n)


def rsi(close, n=14):
    delta = close.diff()
    up = rma(delta.clip(lower=0), n)
    down = rma((-delta).clip(lower=0), n)
    rs = up / down.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(50)


def macd(close, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def adx(df, n=14):
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = rma(true_range(df), n)
    plus_di = 100 * rma(pd.Series(plus_dm, index=df.index), n) / tr.replace(0, np.nan)
    minus_di = 100 * rma(pd.Series(minus_dm, index=df.index), n) / tr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return rma(dx.fillna(0), n), plus_di.fillna(0), minus_di.fillna(0)


def session_vwap(df):
    """
    VWAP that resets every trading day.
    If the instrument has no volume (NSE indices), falls back to a
    session-anchored *typical-price average* (equal weight), which is the
    standard proxy traders use for index VWAP. Never returns 0.
    """
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    day = pd.Series(df.index.date, index=df.index)
    vol = df["volume"].fillna(0) if "volume" in df.columns else pd.Series(0.0, index=df.index)
    has_volume = float(vol.sum()) > 0
    w = vol if has_volume else pd.Series(1.0, index=df.index)
    # if some days have zero volume, weight them equally
    day_vol = w.groupby(day).transform("sum")
    w = w.where(day_vol > 0, 1.0)
    cum_pv = (tp * w).groupby(day).cumsum()
    cum_v = w.groupby(day).cumsum()
    return cum_pv / cum_v


def supertrend(df, period=10, mult=3.0):
    a = atr(df, period).values
    hl2 = ((df["high"] + df["low"]) / 2).values
    close = df["close"].values
    n = len(df)
    ub = hl2 + mult * a
    lb = hl2 - mult * a
    fub = np.copy(ub)
    flb = np.copy(lb)
    trend = np.ones(n, dtype=int)
    st = np.zeros(n)
    for i in range(1, n):
        fub[i] = ub[i] if (ub[i] < fub[i - 1] or close[i - 1] > fub[i - 1]) else fub[i - 1]
        flb[i] = lb[i] if (lb[i] > flb[i - 1] or close[i - 1] < flb[i - 1]) else flb[i - 1]
        if trend[i - 1] == 1:
            trend[i] = -1 if close[i] < flb[i] else 1
        else:
            trend[i] = 1 if close[i] > fub[i] else -1
        st[i] = flb[i] if trend[i] == 1 else fub[i]
    st[0] = hl2[0]
    return pd.Series(st, index=df.index), pd.Series(trend, index=df.index)


def resample_ohlc(df, rule="15min"):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    if "volume" in df.columns:
        agg["volume"] = "sum"
    # offset aligns 15-min bars to 09:15 market open
    out = df.resample(rule, origin="start_day", offset="15min").agg(agg)
    return out.dropna(subset=["open", "close"])
