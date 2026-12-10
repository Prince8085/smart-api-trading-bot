"""
Bot orchestrator — wires the specialist agents together.

  MarketDataAgent  (2 s)   websocket ticks → price cache
  SignalAgent      (20 s)  strategy engine on the watchlist → trade proposals (only while bot is started)
  RiskGuardian     (1 s)   manages open positions: SL / target / trail / broker SL / square-off
  ScannerAgent     (60 s)  whole-market scanner (F&O stocks, indices, MCX)
  NotifierAgent    (1 s)   Telegram queue
  StrikeSelector   (on demand, inside SignalAgent) best option contract per ₹ risk
"""
import logging
import time

import pandas as pd

from app.agents.base import Agent, Bus
from app.agents.market_data import MarketDataAgent
from app.agents.notifier import NotifierAgent
from app.agents.recorder import OptionRecorderAgent
from app.agents.scanner import ScannerAgent
from app.utils import clock, scan_timing
from app.utils.candles import closed_bars
from app.utils.live_candles import LiveCandles

logger = logging.getLogger(__name__)

BAR_MIN = {"THREE_MINUTE": 3, "FIVE_MINUTE": 5, "FIFTEEN_MINUTE": 15}


class SignalAgent(Agent):
    name = "signals"
    role = "Runs the backtested strategy on the watchlist; proposes trades with the Strike Selector"
    interval = 20.0

    def tick(self):
        bot, S = self.ctx["bot"], self.ctx["settings"]
        self.interval = float(S.get("scan_interval_sec"))
        watching = S.get("shadow_trading") and (self.market_open("NSE") or self.market_open("MCX"))
        if not bot.running and not watching:
            self.note = "Idle — press Start bot (shadow book scans automatically while the market is open)"
            return
        res = bot.scan_all()
        for sym, r in res.items():
            if S.get("shadow_trading"):
                bot._shadow_trade(sym, r)
            if bot.running:
                bot._maybe_trade(sym, r)
        n = sum(1 for r in res.values() if r.get("signal") in ("BUY_CE", "BUY_PE"))
        self.note = f"Scanned {len(res)} symbols · {n} live signal(s)" + ("" if bot.running else " · shadow-only")


class RiskGuardian(Agent):
    name = "risk_guardian"
    role = "Watches open positions every second (SL, target, spot invalidation, broker SL, square-off)"
    interval = 1.0

    def tick(self):
        pm, shadow = self.ctx["pm"], self.ctx.get("shadow")
        if shadow is not None and shadow.positions:
            shadow.update()
        if not pm.positions:
            self.note = "No open position" + (f" · shadow book: {len(shadow.positions)} open" if shadow and shadow.positions else "")
            return
        pm.update()
        p = pm.positions[0] if pm.positions else None
        self.note = (f"{len(pm.positions)} open · {p['tradingsymbol']} ₹{p['current_price']} "
                     f"(SL {p['stop_loss']} / TGT {p['target_price']})") if p else "Position closed"


class TradingBot:
    def __init__(self, api, settings, engine, option_analyzer, fo_engine, pm, llm=None):
        self.api = api
        self.settings = settings
        self.engine = engine
        self.oc = option_analyzer
        self.fo = fo_engine
        self.pm = pm
        self.llm = llm
        self.running = False
        self.signals = {}
        self.frames = {}
        self._acted_bar = {}
        self.last_scan = None
        self.scan_timing = {}
        self.last_scan_timing = None
        self.last_error = None
        self.bus = Bus()
        import os
        from app.utils.position_manager import PositionManager, STATE_DIR
        self.shadow = PositionManager(api, settings, paper_trading=True, state_dir=os.path.join(STATE_DIR, "shadow"),
                                      label="SHADOW")
        self.shadow.capital_override = settings.get("shadow_capital")
        self._shadow_bar = {}
        self.live_candles = LiveCandles()
        ctx = dict(api=api, settings=settings, pm=pm, shadow=self.shadow, bot=self, bus=self.bus, extra_ticks=set(),
                   live_candles=self.live_candles)
        self.ctx = ctx
        self.market_data = MarketDataAgent(ctx)
        self.signal_agent = SignalAgent(ctx)
        self.guardian = RiskGuardian(ctx)
        self.scanner = ScannerAgent(ctx)
        self.notifier = NotifierAgent(ctx)
        self.recorder = OptionRecorderAgent(ctx)
        self.agents = [self.market_data, self.signal_agent, self.guardian, self.scanner, self.notifier, self.recorder]

    def start_agents(self):
        # BOT_LITE=1 (small cloud servers): the whole-market scanner and data recorder are too heavy there.
        import os
        lite = os.getenv("BOT_LITE", "1" if os.getenv("RENDER") else "0") == "1"  # Render sets RENDER=true
        skip = (self.scanner, self.recorder) if lite else ()
        for a in self.agents:
            if a in skip:
                a.note = "Off on this server (lite mode)"
                continue
            a.start()

    def agents_status(self):
        rows = [a.status() for a in self.agents]
        sel = self.fo.selector
        rows.insert(3, dict(name=sel.name, role=sel.role, running=True, interval=None, last_run=None,
                            last_ms=None, avg_ms=None, runs=len(sel.last), errors=0, last_error=None,
                            note=f"Last pick: " + ", ".join(f"{k} → {(v.get('best') or {}).get('tradingsymbol', '—')}"
                                                            for k, v in sel.last.items()) if sel.last else "Waiting for a signal"))
        return rows

    # ------------------------------------------------------------------
    def scan_symbol(self, symbol, with_options=True):
        """Scan one symbol and keep a timing record of every stage (see app/utils/scan_timing.py)."""
        scan_timing.begin(symbol.upper())
        try:
            return self._scan_symbol(symbol, with_options)
        finally:
            rec = scan_timing.end()
            if rec:
                rec["stages_s"] = scan_timing.stage_seconds(rec)
                self.__dict__.setdefault("scan_timing", {})[symbol.upper()] = rec

    def _scan_symbol(self, symbol, with_options=True):
        S = self.settings
        symbol = symbol.upper()
        scan_timing.mark("start")
        tf = S.get("timeframe")
        bm = BAR_MIN.get(tf, 5)
        days = 30 if bm <= 5 else 45  # noise area needs 14+ previous days
        ref = self.api.resolve(symbol) if hasattr(self.api, "resolve") else None
        exch = (ref or {}).get("exchange", "NSE")
        if hasattr(self.api, "resolve") and ref is None and not getattr(self.api, "is_simulation", False):
            res = self.engine._hold(f"Unknown instrument '{symbol}'")
            res["symbol"] = symbol
            self.signals[symbol] = res
            return res
        scan_timing.mark("history_fetch_start")
        raw = self._history(symbol, tf, bm, days)
        scan_timing.mark("history_fetch_end")
        df = closed_bars(raw, bm)  # never judge a forming candle
        if df is None or df.empty:
            res = self.engine._hold("No candle data (check login / internet)")
            res["symbol"] = symbol
            self.signals[symbol] = res
            return res
        frame = self.engine.prepare(df, bar_minutes=bm)
        self.frames[symbol] = frame
        scan_timing.mark("frame_ready")
        spot = self.api.get_ltp(symbol, "NSE")
        has_opt = (ref or {}).get("has_options", True)
        scan_timing.mark("option_chain_fetch_start")
        oc = self.oc.analyze(symbol, spot=spot) if with_options and has_opt else None
        scan_timing.mark("option_chain_fetch_end")
        allowed, why = self.pm.is_trading_allowed("MCX" if exch == "MCX" else "NSE")
        res = self.engine.evaluate(frame, option_ctx=oc, is_expiry_day=self.api.is_expiry_day(symbol),
                                   extra_blocks=[] if allowed else [why], exchange=exch)
        scan_timing.mark("evaluated")
        if df.attrs.get("source") == "yahoo":
            res["signal"] = "HOLD"
            res["blocked_by"] = ["Angel One candles nahi aaye — delayed Yahoo data par trade nahi"] + \
                list(res.get("blocked_by") or [])
        res["symbol"] = symbol
        res["exchange"] = exch
        res["spot"] = spot
        res["bar_time"] = str(frame.index[-1]) if frame is not None else None
        res["option_chain"] = {k: v for k, v in (oc or {}).items() if k != "chain"}
        res["expiry_day"] = self.api.is_expiry_day(symbol)
        res["scanned_at"] = clock.now().strftime("%H:%M:%S")
        if res.get("candidate_direction") and has_opt:
            scan_timing.mark("plan_start")
            res["trade_plan"] = self.fo.prepare_option_trade(symbol, res)
            scan_timing.mark("plan_ready")
        self.signals[symbol] = res
        return res

    def _history(self, symbol, tf, bm, days):
        """
        Candles for a scan. Measured: re-downloading the whole history on every scan was 80-98% of scan time
        (mostly Angel's rate-limit retries). Closed candles never change, so they are kept; a scan asks Angel for
        the newest day only, and only once a new candle has closed. Same throttle and rate limits as before.
        Delayed (Yahoo) or short (truncated) data is never cached and never merged into Angel candles.
        """
        key, today = (symbol, tf), clock.now().date()
        cache = self.__dict__.setdefault("_hist", {})
        entry = cache.get(key)
        if entry is not None and entry["day"] == today:
            # a candle that was still forming when it was downloaded is NOT complete, even after the clock passes its end
            idx = entry["df"].index
            complete = idx[idx + pd.Timedelta(minutes=bm) <= pd.Timestamp(entry["fetched"])]
            newest_due = pd.Timestamp(clock.now()).floor(f"{bm}min") - pd.Timedelta(minutes=bm)
            if len(complete) and complete[-1] >= newest_due:
                scan_timing.add("history_cache_hit")
                return entry["df"]
            tail = self.api.get_historical_data(symbol, "NSE", tf, days=1)
            scan_timing.add("history_tail_fetch")
            if tail is not None and not tail.empty and tail.attrs.get("source") == "angel" and not tail.attrs.get("truncated"):
                merged = pd.concat([entry["df"], tail])
                merged = merged[~merged.index.duplicated(keep="last")].sort_index()
                merged.attrs = dict(entry["df"].attrs)
                entry["df"], entry["fetched"] = merged, clock.now()
                return merged
            return tail if tail is not None and not tail.empty else entry["df"]  # delayed data stays labelled as delayed
        df = self.api.get_historical_data(symbol, "NSE", tf, days=days)
        scan_timing.add("history_full_fetch")
        if df is not None and not df.empty and df.attrs.get("source") == "angel" and not df.attrs.get("truncated"):
            cache[key] = {"day": today, "df": df, "fetched": clock.now()}
        return df

    def scan_all(self):
        out = {}
        self.scan_timing = {}
        cycle_start = scan_timing.wall()
        cycle_t0 = time.perf_counter()
        for sym in self.settings.get("watchlist"):
            try:
                out[sym] = self.scan_symbol(sym)
            except Exception as e:
                logger.exception(f"scan {sym} failed")
                out[sym] = {"symbol": sym, "signal": "HOLD", "summary": f"Error: {e}", "blocked_by": [str(e)], "checks": []}
                self.signals[sym] = out[sym]
        total = round(time.perf_counter() - cycle_t0, 3)
        self.last_scan = clock.now().strftime("%H:%M:%S")
        self.last_scan_timing = {"start": cycle_start, "end": scan_timing.wall(), "total_s": total,
                                 "history": "closed_candles_cached", "symbols": self.scan_timing}
        scan_timing.append_log(self.last_scan_timing)
        logger.info("scan timing: total %.1fs | %s", total, "; ".join(
            f"{s} {r['total_s']}s (rest {r['count'].get('rest_calls', 0):.0f} calls, throttle "
            f"{r['count'].get('throttle_wait_s', 0):.1f}s, retries {r['count'].get('history_retries', 0):.0f})"
            for s, r in self.scan_timing.items()))
        return out

    # ------------------------------------------------------------------
    def start(self):
        if self.running:
            return False
        self.running = True
        self.pm.event("info", f"Bot started ({'AUTO-TRADE' if self.settings.get('auto_trade') else 'signals only'}, "
                              f"{'PAPER' if self.pm.paper_trading else 'LIVE'})")
        return True

    def stop(self):
        self.running = False
        self.pm.event("info", "Bot stopped (open positions are still managed by the Risk Guardian)")

    def _shadow_trade(self, sym, res):
        """Shadow book: paper-trade EVERY valid signal on real quotes, sized on a fixed notional capital."""
        if res.get("signal") not in ("BUY_CE", "BUY_PE") or self._shadow_bar.get(sym) == res.get("bar_time"):
            return
        self._shadow_bar[sym] = res.get("bar_time")
        cap = float(self.settings.get("shadow_capital"))
        self.shadow.capital_override = cap
        plan = self.fo.prepare_option_trade(sym, res, capital_override=cap)
        if not plan.get("valid"):
            self.shadow.event("warn", f"{sym} {res['signal']} skipped: {plan.get('reason')}")
            return
        self.shadow.open_position(plan, signal=res)

    def _maybe_trade(self, sym, res):
        if res.get("signal") not in ("BUY_CE", "BUY_PE"):
            return
        if self._acted_bar.get(sym) == res.get("bar_time"):
            return
        self._acted_bar[sym] = res.get("bar_time")
        plan = res.get("trade_plan") or {}
        msg = f"SIGNAL {sym} {res['signal']} score {res['score']} — {res.get('name')}"
        if plan.get("why"):
            msg += f" | {plan['why']}"
        if not self.settings.get("auto_trade"):
            self.pm.event("signal", msg + " (auto-trade OFF: take manually)")
            return
        if not plan.get("valid"):
            self.pm.event("warn", msg + f" — skipped: {plan.get('reason')}")
            return
        self.pm.event("signal", msg)
        r = self.pm.open_position(plan, signal=res)
        if r.get("status") != "SUCCESS":
            self.pm.event("warn", f"Entry rejected: {r.get('reason')}")
