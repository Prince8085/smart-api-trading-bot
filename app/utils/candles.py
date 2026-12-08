"""Candle helpers shared by the signal engine and the live chart."""
import threading
import time

import pandas as pd

from app.utils import clock

BAR_MIN = {"ONE_MINUTE": 1, "THREE_MINUTE": 3, "FIVE_MINUTE": 5, "FIFTEEN_MINUTE": 15}


def closed_bars(df, bar_minutes):
    """Drop candles that have not finished yet (Angel One returns the forming one too)."""
    if df is None or df.empty:
        return df
    return df[df.index + pd.Timedelta(minutes=bar_minutes) <= pd.Timestamp(clock.now())]


def history_warning(df):
    """What the user must know before trusting a result computed on these candles."""
    if df.attrs.get("source") == "yahoo":
        return "Angel One se data nahi aaya: ye nateeja delayed Yahoo data par hai."
    if df.attrs.get("truncated"):
        return f"Poora data nahi aaya: nateeja sirf {df.index[0]:%d-%b-%Y} se aage ka hai. Dobara chala kar dekho."
    return None


class CandleStore:
    """
    Keeps chart history in memory so the chart does not re-download weeks of candles
    on every refresh: one full load per day, then only the latest day is re-fetched.
    """

    def __init__(self, api, tail_seconds=15):
        self.api = api
        self.tail_seconds = tail_seconds
        self._data = {}   # (symbol, interval) -> [day, last_fetch, frame]
        self._locks = {}
        self._guard = threading.Lock()

    def get(self, symbol, interval):
        key = (symbol.upper(), interval)
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            today = clock.now().date()
            entry = self._data.get(key)
            if entry is not None and entry[0] == today and time.time() - entry[1] < self.tail_seconds:
                return entry[2]
            # a day that started on Yahoo data keeps asking Angel for the full history
            full = entry is None or entry[0] != today or entry[2].attrs.get("source") == "yahoo"
            days = (25 if BAR_MIN.get(interval, 5) <= 5 else 40) if full else 1  # noise area needs 14+ days
            df = self.api.get_historical_data(key[0], "NSE", interval, days=days)
            if df is None or df.empty:
                if entry is None or entry[0] != today:
                    return df
                entry[1] = time.time()
                return entry[2]
            if not full:
                if df.attrs.get("source") == "yahoo":  # never mix delayed prices into Angel candles
                    entry[1] = time.time()
                    return entry[2]
                merged = pd.concat([entry[2], df])
                merged = merged[~merged.index.duplicated(keep="last")].sort_index()
                merged.attrs = dict(entry[2].attrs)
                df = merged
            self._data[key] = [today, time.time(), df]
            return df
