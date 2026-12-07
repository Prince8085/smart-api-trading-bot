"""
OptionRecorderAgent — builds a REAL option-price history, one day at a time.

Why: the backtester has to *model* option prices (Black-Scholes + India VIX).
Angel One only serves candles for contracts that have not expired yet, so real
option history disappears every week. This agent saves it before it is gone:

  data/options/<SYMBOL>/<YYYY-MM-DD>.csv.gz     1-min candles of ATM ± N strikes (CE+PE),
                                                  nearest 2 expiries
  data/underlying/<SYMBOL>/<YYYY-MM-DD>.csv.gz  1-min candles of the index itself

It only works when NSE is CLOSED (after 15:35, before 09:00, weekends) so it never
competes with live trading for API calls. On first run it back-fills the last
`recorder_backfill_days` trading days for the contracts that are still alive.
After 2–3 months this data lets the backtest use real option prices instead of a model.
"""
import logging
import os
from datetime import datetime, time as dtime, timedelta

import pandas as pd

from app.agents.base import Agent
from app.utils import clock

logger = logging.getLogger(__name__)
DATA_DIR = os.environ.get("BOT_DATA_DIR", "data")


class OptionRecorderAgent(Agent):
    name = "recorder"
    role = "Saves real 1-min option candles (ATM ± strikes) every day for future real-price backtests"
    interval = 300.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.saved_days = 0
        self.saved_contracts = 0
        self.queue = []          # [(symbol, date)]
        self._planned_for = None

    # ------------------------------------------------------------------
    def nse_closed(self):
        now = clock.now()
        if now.weekday() >= 5:
            return True
        t = now.time()
        return t < dtime(9, 0) or t > dtime(15, 35)

    def tick(self):
        S, api = self.ctx["settings"], self.ctx["api"]
        if not S.get("recorder_enabled"):
            self.note = "Disabled in settings"
            return
        if getattr(api, "is_simulation", False) or not hasattr(api, "get_candles_token"):
            self.note = "Simulation market — nothing real to record"
            return
        if not self.nse_closed():
            self.interval = 300.0
            self.note = f"Waiting for market close · {self.saved_days} day-files saved this run"
            return
        self._plan()
        if not self.queue:
            self.interval = 300.0
            self.note = f"Up to date · {self.saved_days} day-files, {self.saved_contracts} contracts saved this run"
            return
        sym, day = self.queue.pop(0)
        n = self.record_day(sym, day)
        self.saved_days += 1 if n else 0
        self.saved_contracts += n
        self.interval = 3.0  # keep draining the backlog
        self.note = f"Recorded {sym} {day} ({n} contracts) · {len(self.queue)} left in backlog"

    def _plan(self):
        today = clock.now().date()
        if self._planned_for == today:
            return
        self._planned_for = today
        S = self.ctx["settings"]
        days, d = [], today
        if clock.now().time() < dtime(15, 35):
            d -= timedelta(days=1)  # today's session not finished yet
        while len(days) < int(S.get("recorder_backfill_days")):
            if d.weekday() < 5:
                days.append(d)
            d -= timedelta(days=1)
        q = []
        for sym in S.get("recorder_symbols"):
            for day in days:
                if not os.path.exists(self._path("options", sym, day)):
                    q.append((sym, day))
        self.queue = q

    @staticmethod
    def _path(kind, sym, day):
        return os.path.join(DATA_DIR, kind, sym, f"{day.isoformat()}.csv.gz")

    # ------------------------------------------------------------------
    def record_day(self, sym, day):
        api = self.ctx["api"]
        S = self.ctx["settings"]
        start, end = datetime.combine(day, dtime(9, 15)), datetime.combine(day, dtime(15, 30))
        ex, tok = api.price_ref(sym)
        und = api.get_candles_token(ex, tok, "ONE_MINUTE", start, end)
        if und is None or und.empty:
            # holiday OR a temporary API failure — we cannot tell them apart, so write nothing:
            # a missing file is retried on the next run, an empty marker would lose the day forever
            logger.warning(f"recorder: no index candles for {sym} {day}; will retry later")
            return 0
        self._write(und, "underlying", sym, day)
        ref = api.resolve(sym)
        oex = (ref or {}).get("options_exchange")
        if not oex:
            return 0
        uni = api.universe
        step = uni.strike_step(sym, oex) or 50
        n_side = int(S.get("recorder_strikes_each_side"))
        lo, hi = float(und["low"].min()), float(und["high"].max())
        expiries = [e for e in uni.expiries(sym, oex) if pd.Timestamp(e).date() >= day][:2]
        frames, asked = [], 0
        for exp in expiries:
            # strikes covering the whole day's range plus n_side steps on each side
            centre = (lo + hi) / 2
            width = int((hi - lo) / step / 2) + n_side
            for c in uni.chain(sym, oex, expiry=exp, center=centre, n=width):
                asked += 1
                df = api.get_candles_token(oex, c["token"], "ONE_MINUTE", start, end)
                if df is None or df.empty:
                    continue
                df = df.reset_index()
                df["token"], df["tradingsymbol"] = c["token"], c["tradingsymbol"]
                df["strike"], df["option_type"], df["expiry"] = c["strike"], c["option_type"], c["expiry"]
                frames.append(df)
        if len(frames) < 0.9 * asked or not frames:
            logger.warning(f"recorder: only {len(frames)}/{asked} contracts for {sym} {day}; will retry later")
            return 0
        out = pd.concat(frames, ignore_index=True)
        self._write(out, "options", sym, day)
        return out["token"].nunique()

    def _write(self, df, kind, sym, day):
        p = self._path(kind, sym, day)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        df.to_csv(p, index=kind == "underlying", compression="gzip")

    def status(self):
        s = super().status()
        s.update(backlog=len(self.queue), saved_days=self.saved_days)
        return s
