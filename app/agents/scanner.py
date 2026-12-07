"""
ScannerAgent — scans the whole tradable universe every minute and ranks what is moving.

Universe: all F&O stocks (≈218), the main indices, and MCX commodities.
One batched FULL quote call per 50 instruments (≈6 calls ≈ 5 s for everything).

Ranks (research: Zarattini-Barbon-Aziz 2024 "stocks in play" — unusual relative
volume + range expansion is where intraday momentum works best):
  * stocks_in_play   relative volume (today vs 20-day average, time-adjusted) × range expansion
  * gainers / losers % change
  * gap_up / gap_down
  * near_52w_high / near_52w_low
  * commodities      MCX table
  * oi_buildup       Angel's own Long/Short build-up, Short covering, Long unwinding (F&O futures)
"""
import json
import logging
import os
import threading
import time
from datetime import datetime

import pandas as pd

from app.agents.base import Agent
from app.utils import clock

logger = logging.getLogger(__name__)
CACHE = os.path.join(os.environ.get("BOT_STATE_DIR", "state"), "daily_stats.json")


class ScannerAgent(Agent):
    name = "scanner"
    role = "Scans all F&O stocks, indices & MCX commodities; ranks movers / stocks-in-play / OI build-up"
    interval = 60.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.result = {}
        self.daily = {}          # name -> dict(avg_vol, atr)
        self._daily_day = None
        self._daily_thread = None
        self._angel_at = 0
        self.angel = {}
        self._load_daily()

    # ------------------------------------------------------------------
    def tick(self):
        S, api = self.ctx["settings"], self.ctx["api"]
        self.interval = float(S.get("scanner_interval_sec"))
        if not S.get("scanner_enabled"):
            self.note = "Disabled in settings"
            return
        is_open = self.market_open("NSE") or self.market_open("MCX")
        if self.result and not is_open:
            self.note = f"Market closed — showing last scan ({self.result.get('at')})"
            return
        self.scan()
        if not getattr(api, "is_simulation", False):
            self._ensure_daily()

    def scan(self):
        api = self.ctx["api"]
        uni = getattr(api, "universe", None)
        if uni is None or not uni.ensure():
            self.note = "Universe unavailable (simulation or scrip master missing)"
            return {}
        t0 = time.time()
        items = uni.fo_stocks() + [u for u in uni.underlyings.to_dict("records") if u["kind"] in ("index", "commodity")]
        by_ex = {}
        for it in items:
            by_ex.setdefault(it["exchange"], []).append(str(it["token"]))
        quotes = {}
        for ex, toks in by_ex.items():
            for tok, q in api.get_market_quotes(ex, toks, mode="FULL").items():
                quotes[(ex, tok)] = q
        now = clock.now()
        rows = []
        for it in items:
            q = quotes.get((it["exchange"], str(it["token"])))
            if not q or not q.get("ltp"):
                continue
            ltp, prev = float(q["ltp"]), float(q.get("close") or 0)
            hi, lo, op = float(q.get("high") or 0), float(q.get("low") or 0), float(q.get("open") or 0)
            vol = float(q.get("tradeVolume") or 0)
            d = self.daily.get(it["name"], {})
            frac = self._session_fraction(it["exchange"], now)
            rvol = (vol / (d["avg_vol"] * frac)) if d.get("avg_vol") and frac > 0 else None
            rng_atr = ((hi - lo) / d["atr"]) if d.get("atr") else None
            w52h, w52l = float(q.get("52WeekHigh") or 0), float(q.get("52WeekLow") or 0)
            tb, ts = float(q.get("totBuyQuan") or 0), float(q.get("totSellQuan") or 0)
            rows.append(dict(
                name=it["name"], kind=it["kind"], exchange=it["exchange"], symbol=it["symbol"], has_options=bool(it["has_options"]),
                lot=it.get("lot"), ltp=round(ltp, 2), pct=round(float(q.get("percentChange") or ((ltp / prev - 1) * 100 if prev else 0)), 2),
                gap=round((op / prev - 1) * 100, 2) if prev and op else None,
                range_pos=round((ltp - lo) / (hi - lo), 2) if hi > lo else None,
                rvol=round(rvol, 2) if rvol else None, range_atr=round(rng_atr, 2) if rng_atr else None,
                from_52wh=round((ltp / w52h - 1) * 100, 2) if w52h else None,
                from_52wl=round((ltp / w52l - 1) * 100, 2) if w52l else None,
                buy_sell=round(tb / ts, 2) if ts else None, volume=vol,
                oi=float(q.get("opnInterest") or 0) or None,
            ))
        df = pd.DataFrame(rows)
        if df.empty:
            self.note = "No quotes returned"
            return {}
        stocks = df[df.kind == "stock"]

        def top(frame, col, asc=False, n=15, cond=None):
            f = frame if cond is None else frame[cond]
            f = f.dropna(subset=[col])
            return f.sort_values(col, ascending=asc).head(n).to_dict("records")

        sip = stocks.copy()
        if sip["rvol"].notna().any():
            sip["in_play"] = sip["rvol"].fillna(0) * sip["range_atr"].fillna(1).clip(upper=3) * (1 + sip["pct"].abs() / 3)
        else:  # no daily stats yet: use % move × buy/sell imbalance as a proxy
            sip["in_play"] = sip["pct"].abs() * (1 + (sip["buy_sell"].fillna(1) - 1).abs())
        self._refresh_angel()
        self.result = dict(
            at=now.strftime("%H:%M:%S"), scanned=len(df), ms=round((time.time() - t0) * 1000),
            have_daily_stats=bool(self.daily),
            stocks_in_play=top(sip, "in_play", n=20),
            gainers=top(stocks, "pct"), losers=top(stocks, "pct", asc=True),
            gap_up=top(stocks, "gap", cond=stocks.gap > 0.5), gap_down=top(stocks, "gap", asc=True, cond=stocks.gap < -0.5),
            near_52w_high=top(stocks, "from_52wh", cond=stocks.from_52wh > -2),
            near_52w_low=top(stocks, "from_52wl", asc=True, cond=stocks.from_52wl < 2),
            indices=df[df.kind == "index"].to_dict("records"),
            commodities=df[df.kind == "commodity"].sort_values("pct", key=abs, ascending=False).to_dict("records"),
            oi_buildup=self.angel,
        )
        self.note = f"{len(df)} instruments in {self.result['ms']} ms" + ("" if self.daily else " · building 20-day volume stats…")
        return self.result

    # ------------------------------------------------------------------
    @staticmethod
    def _session_fraction(exchange, now):
        from app.market.universe import SESSIONS
        a, b = SESSIONS.get(exchange, SESSIONS["NSE"])
        start = datetime.combine(now.date(), datetime.strptime(a, "%H:%M").time())
        end = datetime.combine(now.date(), datetime.strptime(b, "%H:%M").time())
        f = (now - start).total_seconds() / max(1, (end - start).total_seconds())
        return min(1.0, max(0.08, f)) if now.weekday() < 5 and now >= start else 1.0

    def _refresh_angel(self):
        api = self.ctx["api"]
        if not hasattr(api, "oi_buildup") or time.time() - self._angel_at < 300:
            return
        self._angel_at = time.time()
        out = {}
        for k in ("Long Built Up", "Short Built Up", "Short Covering", "Long Unwinding"):
            out[k] = (api.oi_buildup(k) or [])[:10]
        out["OI gainers"] = (api.gainers_losers("PercOIGainers") or [])[:10]
        self.angel = out

    # ---- 20-day average volume & daily ATR (one background pass per day, cached to disk)
    def _load_daily(self):
        try:
            if os.path.exists(CACHE):
                with open(CACHE, encoding="utf-8") as f:
                    d = json.load(f)
                self._daily_day = d.get("day")
                self.daily = d.get("stats", {})
        except Exception:
            pass

    def _ensure_daily(self):
        today = clock.now().date().isoformat()
        if self._daily_day == today or (self._daily_thread and self._daily_thread.is_alive()):
            return
        self._daily_thread = threading.Thread(target=self._build_daily, args=(today,), daemon=True, name="daily-stats")
        self._daily_thread.start()

    def _build_daily(self, today):
        api = self.ctx["api"]
        uni = api.universe
        items = uni.fo_stocks() + uni.commodities()
        stats = {}
        for it in items:
            if not self.running:
                return
            try:
                df = api.get_historical_data(it["name"], it["exchange"], "ONE_DAY", days=40)
                if df is None or len(df) < 15:
                    continue
                df = df[df.index.date < clock.now().date()].tail(20)
                tr = pd.concat([df["high"] - df["low"], (df["high"] - df["close"].shift()).abs(),
                                (df["low"] - df["close"].shift()).abs()], axis=1).max(axis=1)
                stats[it["name"]] = dict(avg_vol=float(df["volume"].mean()), atr=float(tr.tail(14).mean()))
            except Exception:
                continue
        if stats:
            self.daily, self._daily_day = stats, today
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            with open(CACHE, "w", encoding="utf-8") as f:
                json.dump(dict(day=today, stats=stats), f)
            logger.info(f"Scanner daily stats built for {len(stats)} instruments")
