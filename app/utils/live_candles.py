"""
Live candles built on the backend from the websocket ticks the bot actually received.

* Every tick is filed by its EXCHANGE time, not by when it reached us: a late tick stamped 11:29:59 that arrives
  at 11:30:02 belongs to the 11:25 candle, never to the one that is forming now.
* Ticks are kept as 1-minute bars; any chart interval (3 / 5 / 15 min) is assembled from them.
* Open = tick with the earliest exchange time, Close = tick with the latest one (ties: arrival order),
  High / Low = extremes of every tick received. The browser never builds these itself.
* The exchange stamps whole seconds, so several ticks can share one second; arrival order breaks the tie.

Bad stamps (missing, zero, or far in the future) are counted and dropped, never filed into any candle.
"""
import threading
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

import pandas as pd

from app.utils import clock

IST = timedelta(hours=5, minutes=30)
MAX_FUTURE_S = 120          # a tick stamped later than this ahead of our clock is treated as garbage
KEEP_MINUTES = 900          # about one full session of 1-minute bars per token


def exchange_time(ms):
    """Angel's exchange_timestamp (epoch milliseconds, UTC) as a naive IST datetime; None if unusable."""
    try:
        ms = float(ms)
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).replace(tzinfo=None) + IST


class LiveCandles:
    def __init__(self, keep_minutes=KEEP_MINUTES):
        self._bars = {}                 # (exchange, token) -> OrderedDict[minute_start -> bar]
        self._seq = 0
        self._lock = threading.Lock()
        self.keep = keep_minutes
        self.stats = dict(accepted=0, late=0, bad_time=0, future=0, too_old=0)
        self.last_tick = {}             # (exchange, token) -> (exchange_time, price)

    # ------------------------------------------------------------------ write
    def add(self, exchange, token, price, exch_ms):
        """File one tick. Returns 'ok', 'late', or the reason it was dropped."""
        t = exchange_time(exch_ms)
        if t is None:
            self.stats["bad_time"] += 1
            return "bad_time"
        if t > clock.now() + timedelta(seconds=MAX_FUTURE_S):
            self.stats["future"] += 1
            return "future"
        key = (exchange, str(token))
        minute = pd.Timestamp(t).floor("1min")
        with self._lock:
            bars = self._bars.setdefault(key, OrderedDict())
            newest = next(reversed(bars)) if bars else None
            if newest is not None and minute < newest - pd.Timedelta(minutes=self.keep):
                self.stats["too_old"] += 1
                return "too_old"
            self._seq += 1
            seq = self._seq
            b = bars.get(minute)
            if b is None:
                bars[minute] = dict(o=price, h=price, l=price, c=price, ot=t, ct=t, o_seq=seq, c_seq=seq)
                if newest is not None and minute < newest:
                    bars = self._bars[key] = OrderedDict(sorted(bars.items()))
                while len(bars) > self.keep:
                    bars.popitem(last=False)
            else:
                b["h"], b["l"] = max(b["h"], price), min(b["l"], price)
                if (t, seq) < (b["ot"], b["o_seq"]):
                    b["o"], b["ot"], b["o_seq"] = price, t, seq
                if (t, seq) >= (b["ct"], b["c_seq"]):
                    b["c"], b["ct"], b["c_seq"] = price, t, seq
            late = newest is not None and minute < newest
            prev = self.last_tick.get(key)
            if prev is None or t >= prev[0]:
                self.last_tick[key] = (t, price)
            self.stats["late" if late else "accepted"] += 1
            return "late" if late else "ok"

    # ------------------------------------------------------------------ read
    def bar(self, exchange, token, minutes, at=None):
        """The candle of `minutes` length that contains `at` (default: the newest tick). None if no ticks there."""
        key = (exchange, str(token))
        with self._lock:
            bars = self._bars.get(key)
            if not bars:
                return None
            if at is None:
                at = self.last_tick[key][0]
            start = pd.Timestamp(at).floor(f"{minutes}min")
            end = start + pd.Timedelta(minutes=minutes)
            parts = [b for m, b in bars.items() if start <= m < end]
            if not parts:
                return None
            first = min(parts, key=lambda b: (b["ot"], b["o_seq"]))
            last = max(parts, key=lambda b: (b["ct"], b["c_seq"]))
            return dict(start=start, open=first["o"], high=max(b["h"] for b in parts), low=min(b["l"] for b in parts),
                        close=last["c"], first_tick=first["ot"], last_tick=last["ct"])

    def latest_tick(self, exchange, token):
        return self.last_tick.get((exchange, str(token)))


def merge_bar(rest, ticks):
    """
    Combine the exchange's own candle (REST, authoritative for the open and for ticks we were not connected for)
    with the one built from received ticks (newest close). Both only ever contain real ticks, so the union of
    their ranges is correct. `rest` and `ticks` are dicts with open/high/low/close; either may be None.
    """
    if rest is None:
        return ticks
    if ticks is None:
        return rest
    return dict(open=rest["open"], high=max(rest["high"], ticks["high"]), low=min(rest["low"], ticks["low"]),
                close=ticks["close"])
