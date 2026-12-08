"""
Market structure from swing points, on the chart's timeframe and the larger ones built from it.
Descriptive only: it says what price has done and never feeds the trade decision.
"""
import pandas as pd

from app.utils import clock

TIMEFRAMES = ((5, "5 min"), (15, "15 min"), (60, "1 ghanta"))
LABEL = {"up": "Upar (higher high, higher low)", "down": "Neeche (lower high, lower low)",
         "range": "Range / mila-jula", "unclear": "Saaf nahi"}


def higher_bars(df, minutes):
    """Combine candles into `minutes` bars counted from each day's first candle; finished bars only."""
    parts = []
    size = pd.Timedelta(minutes=minutes)
    for _, day in df.groupby(df.index.date):
        first = day.index[0]
        start = first + ((day.index - first) // size) * size
        g = day.groupby(start)
        parts.append(pd.DataFrame(dict(open=g["open"].first(), high=g["high"].max(),
                                       low=g["low"].min(), close=g["close"].last())))
    out = pd.concat(parts)
    return out[out.index + size <= pd.Timestamp(clock.now())]


def _swings(values, k, better):
    """Turning points that have k candles on each side, so they are already confirmed."""
    return [float(values[i]) for i in range(k, len(values) - k)
            if all(better(values[i], values[i - j]) and (values[i] == values[i + j] or better(values[i], values[i + j]))
                   for j in range(1, k + 1))]


def read_structure(df, k=2):
    highs = _swings(df["high"].values, k, lambda a, b: a > b)
    lows = _swings(df["low"].values, k, lambda a, b: a < b)
    if len(highs) < 2 or len(lows) < 2:
        return dict(trend="unclear", label=LABEL["unclear"], swing_high=None, swing_low=None,
                    text="Abhi itne mod (swing) nahi bane ki structure bataya ja sake.")
    h1, h2, l1, l2 = highs[-2], highs[-1], lows[-2], lows[-1]
    trend = "up" if h2 > h1 and l2 > l1 else "down" if h2 < h1 and l2 < l1 else "range"
    close = float(df["close"].iloc[-1])
    if close > h2:
        where = f"price pichle swing high {h2:,.1f} se upar nikal gaya hai"
    elif close < l2:
        where = f"price pichle swing low {l2:,.1f} se neeche toot gaya hai"
    else:
        where = f"price {l2:,.1f} aur {h2:,.1f} ke beech hai"
    return dict(trend=trend, label=LABEL[trend], swing_high=round(h2, 2), swing_low=round(l2, 2),
                text=where[0].upper() + where[1:] + ".")


def timeframe_views(df, base_minutes):
    rows = []
    for minutes, name in TIMEFRAMES:
        if minutes < base_minutes:
            continue
        bars = df if minutes == base_minutes else higher_bars(df, minutes)
        rows.append(dict(tf=name, **read_structure(bars)))
    seen = {r["trend"] for r in rows}
    if {"up", "down"} <= seen:
        summary = "Timeframes aapas mein takra rahe hain: chhota aur bada trend ulte hain. Sambhal kar."
    elif seen == {"up"}:
        summary = "Sab timeframes par structure upar ki taraf hai."
    elif seen == {"down"}:
        summary = "Sab timeframes par structure neeche ki taraf hai."
    elif "up" in seen:
        summary = "Jhukav upar ka hai, par har timeframe saath nahi de raha."
    elif "down" in seen:
        summary = "Jhukav neeche ka hai, par har timeframe saath nahi de raha."
    else:
        summary = "Koi saaf trend nahi: market range mein hai."
    return dict(rows=rows, summary=summary)
