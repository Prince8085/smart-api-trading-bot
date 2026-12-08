"""Angel One data must never be silently replaced by delayed Yahoo data."""
import threading
from types import SimpleNamespace

import pandas as pd
import requests

from app.api.smart_api_wrapper import SmartAPIWrapper
from app.utils.candles import CandleStore, history_warning

ROW = [["2026-12-09T10:00:00+05:30", 1, 2, 0.5, 1.5, 0]]


def wrapper(monkeypatch, failures):
    """An Angel client whose candle call times out `failures` times before answering."""
    calls = []

    def get_candles(params):
        calls.append(params)
        if len(calls) <= failures:
            raise requests.exceptions.ConnectTimeout("timed out")
        return {"status": True, "data": ROW}

    api = SmartAPIWrapper.__new__(SmartAPIWrapper)
    api.smart_api = SimpleNamespace(getCandleData=get_candles)
    api._rate_lock, api._last_call = threading.Lock(), 0.0
    api.ensure_session = lambda: True
    api.get_token = lambda s, e="NSE": ("1", 1, s)
    api._route = lambda s, e: e
    yahoo = frame([("2026-12-09 09:40", 99.0)])
    api._yf_fallback = lambda *a: yahoo.copy()
    return api, calls


def frame(rows, source=None):
    df = pd.DataFrame([dict(open=c, high=c, low=c, close=c, volume=0.0) for _, c in rows],
                      index=pd.DatetimeIndex([t for t, _ in rows]))
    if source:
        df.attrs["source"] = source
    return df


def test_a_network_timeout_is_retried_before_giving_up(monkeypatch):
    api, calls = wrapper(monkeypatch, failures=2)
    df = api.get_historical_data("NIFTY", "NSE", "FIVE_MINUTE", days=1)
    assert len(calls) == 3 and df.attrs["source"] == "angel" and df["close"].iloc[0] == 1.5


def test_yahoo_fallback_is_labelled(monkeypatch):
    api, _ = wrapper(monkeypatch, failures=99)
    assert api.get_historical_data("NIFTY", "NSE", "FIVE_MINUTE", days=1).attrs["source"] == "yahoo"


class Seq:
    def __init__(self, *frames):
        self.frames = list(frames)

    def get_historical_data(self, *a, **kw):
        return self.frames.pop(0)


def test_yahoo_never_overwrites_angel_candles(market_time):
    angel = frame([("2026-12-09 10:00", 100.0)], "angel")
    yahoo = frame([("2026-12-09 10:00", 90.0), ("2026-12-09 10:05", 91.0)], "yahoo")
    store = CandleStore(Seq(angel, yahoo), tail_seconds=0)
    store.get("NIFTY", "FIVE_MINUTE")
    out = store.get("NIFTY", "FIVE_MINUTE")
    assert list(out["close"]) == [100.0] and out.attrs["source"] == "angel"


def test_a_yahoo_first_load_is_replaced_as_soon_as_angel_answers(market_time):
    yahoo = frame([("2026-12-09 10:00", 90.0)], "yahoo")
    angel = frame([("2026-12-09 10:00", 100.0)], "angel")
    store = CandleStore(Seq(yahoo, angel), tail_seconds=0)
    assert store.get("NIFTY", "FIVE_MINUTE").attrs["source"] == "yahoo"
    out = store.get("NIFTY", "FIVE_MINUTE")
    assert list(out["close"]) == [100.0] and out.attrs["source"] == "angel"


def chunked(monkeypatch, answers):
    """Angel answers one chunk per call: a list of rows, or None for a refused call."""
    api, _ = wrapper(monkeypatch, failures=0)
    monkeypatch.setattr("app.api.smart_api_wrapper.time.sleep", lambda s: None)
    queue = list(answers)

    def get_candles(params):
        a = queue.pop(0) if queue else None
        return {"status": False, "message": "rate limit"} if a is None else {"status": True, "data": a}

    api.smart_api = SimpleNamespace(getCandleData=get_candles)
    return api


def day_row(day):
    return [[f"{day}T10:00:00+05:30", 1, 2, 0.5, 1.5, 0]]


def test_a_refused_chunk_is_asked_again(monkeypatch):
    api = chunked(monkeypatch, [day_row("2026-12-09"), None, day_row("2026-09-01")])
    df = api.get_historical_data("NIFTY", "NSE", "FIVE_MINUTE", days=200)
    assert len(df) == 2 and not df.attrs.get("truncated")


def test_a_lost_chunk_never_leaves_a_hole_and_is_reported(monkeypatch):
    api = chunked(monkeypatch, [day_row("2026-12-09"), None, None, None, day_row("2026-06-01")])
    df = api.get_historical_data("NIFTY", "NSE", "FIVE_MINUTE", days=300)
    assert [str(d.date()) for d in df.index] == ["2026-12-09"]
    assert df.attrs["truncated"] and df.attrs["source"] == "angel"


def test_a_backtest_says_when_its_history_is_short_or_delayed():
    short = frame([("2026-12-09 10:00", 1.0)], "angel")
    short.attrs["truncated"] = True
    assert "09-Dec-2026" in history_warning(short)
    assert "Yahoo" in history_warning(frame([("2026-12-09 10:00", 1.0)], "yahoo"))
    assert history_warning(frame([("2026-12-09 10:00", 1.0)], "angel")) is None
