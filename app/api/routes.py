import json
import logging
import math
import os
from datetime import time as dtime

import numpy as np
import pandas as pd
from flask import jsonify, render_template, request

from app.analysis.chart_decoder import decode, next_check_time
from app.backtest.backtester import Backtester
from app.config.settings import Settings
from app.models.market_ai import MarketAI
from app.utils import clock, scan_timing
from app.utils.candles import BAR_MIN, CandleStore, closed_bars, history_warning
from app.analysis.chart_signals import (_public_pair, live_watch, no_confirm_text, session_events, swing_pair, triggers,
                                        verify_no_lookahead)
from app.agents.strike_compare import compare
from app.agents.strike_explain import explain_selection
from app.analysis.signal_trace import SignalTrace
from app.utils.live_candles import merge_bar

logger = logging.getLogger(__name__)


def J(obj):
    """Make numpy / pandas / NaN values JSON-safe."""
    if isinstance(obj, dict):
        return {str(k): J(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [J(v) for v in obj]
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else round(v, 4)
    if isinstance(obj, (pd.Timestamp,)):
        return str(obj)
    return obj


def register(app):
    C = app.config["C"]
    S, api, bot, pm, engine, fo, oc = C["settings"], C["api"], C["bot"], C["pm"], C["engine"], C["fo"], C["oc"]

    def ok(data=None, **kw):
        d = dict(success=True)
        d.update(data or {})
        d.update(kw)
        return jsonify(J(d))

    def err(msg, code=400):
        return jsonify(dict(success=False, error=msg)), code

    # ------------------------------------------------------------------ pages
    @app.route("/")
    def index():
        return render_template("index.html")

    # ------------------------------------------------------------------ status
    @app.route("/api/status")
    def status():
        now = clock.now()
        mo = now.weekday() < 5 and dtime(9, 15) <= now.time() <= dtime(15, 30)
        sigs = {}
        for sym, s in bot.signals.items():
            sigs[sym] = {k: s.get(k) for k in ("symbol", "signal", "candidate_direction", "score", "min_score", "name", "setup",
                                               "summary", "spot", "htf_bias", "blocked_by", "scanned_at", "expiry_day")}
            sigs[sym]["trade_plan"] = {k: (s.get("trade_plan") or {}).get(k) for k in
                                       ("valid", "reason", "tradingsymbol", "num_lots", "quantity", "option_ltp",
                                        "premium_sl", "premium_target", "max_loss", "max_profit_at_target",
                                        "risk_pct_of_capital", "small_account_override", "total_cost", "why", "rr",
                                        "expected_pct_gain", "iv", "delta")}
        return ok(dict(
            data_mode="SIMULATION" if getattr(api, "is_simulation", False) else "ANGEL ONE LIVE DATA",
            simulation=getattr(api, "is_simulation", False),
            api_connected=api.connected(), api_user=getattr(api, "user_name", None), api_error=getattr(api, "last_error", None),
            running=bot.running, auto_trade=S.get("auto_trade"), paper_trading=pm.paper_trading,
            clock=now.strftime("%a %d %b %H:%M:%S"), market_open=mo,
            mcx_open=now.weekday() < 5 and dtime(9, 0) <= now.time() <= dtime(23, 30),
            last_scan=bot.last_scan, bot_error=bot.last_error, scan_timing=bot.last_scan_timing, rest_by_thread=scan_timing.tally_snapshot(),
            watchlist=S.get("watchlist"), signals=sigs, summary=pm.summary(), min_score=S.get("min_score"),
            agents=[{k: a.get(k) for k in ("name", "running", "last_ms", "avg_ms", "errors", "note")} for a in bot.agents_status()],
        ))

    # ------------------------------------------------------------------ agents / universe / scanner
    @app.route("/api/agents")
    def agents():
        return ok(agents=bot.agents_status(), bus=list(bot.bus.history)[:50])

    @app.route("/api/universe/stats")
    def universe_stats():
        uni = getattr(api, "universe", None)
        if uni is None:
            return ok(stats=None, note="Simulation market: only NIFTY / BANKNIFTY / FINNIFTY / MIDCPNIFTY")
        return ok(stats=uni.stats())

    @app.route("/api/universe/search")
    def universe_search():
        uni = getattr(api, "universe", None)
        if uni is None:
            return ok(results=[api.resolve(s) for s in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY")])
        return ok(results=uni.search(request.args.get("q", ""), kind=request.args.get("kind"),
                                     only_options=request.args.get("opt") == "1", limit=int(request.args.get("limit", 60))))

    @app.route("/api/scanner")
    def scanner():
        if request.args.get("refresh") or not bot.scanner.result:
            try:
                bot.scanner.scan()
            except Exception as e:
                logger.exception("scanner")
                return err(str(e), 500)
        return ok(result=bot.scanner.result, note=bot.scanner.note)

    @app.route("/api/strikes/<symbol>")
    def strikes(symbol):
        symbol = symbol.upper()
        direction = request.args.get("direction", "BUY_CE")
        sig = bot.signals.get(symbol) or {}
        use = sig if sig.get("candidate_direction") == direction else None
        cap = request.args.get("capital")
        sel = fo.selector.select(symbol, direction, use, capital=float(cap) if cap else None)
        return ok(selection=explain_selection(sel, direction))

    compare_cache = {}

    @app.route("/api/strike_compare/<symbol>")
    def strike_compare(symbol):
        """Best CALL and best PUT side by side, decoded against the option chain, with a hold-and-exit plan per side."""
        symbol = symbol.upper()
        cap = request.args.get("capital")
        key = (symbol, cap)
        try:
            hit = compare_cache.get(key)
            if hit and (clock.now() - hit[0]).total_seconds() < 10:
                return ok(**hit[1])
            sig = bot.signals.get(symbol) or {}
            sels = {}
            for d in ("BUY_CE", "BUY_PE"):
                use = sig if sig.get("candidate_direction") == d else None
                sels[d] = explain_selection(fo.selector.select(symbol, d, use, capital=float(cap) if cap else None), d)
            spot = sels["BUY_CE"].get("spot") or sels["BUY_PE"].get("spot")
            if not spot:
                return err("Spot price nahi mila", 503)
            chain = oc.analyze(symbol, spot=spot)
            htf, gap = "NEUTRAL", None
            try:
                _, closed = chart_frames(symbol, S.get("timeframe"))
                htf = str(closed["htf_bias"].iloc[-1])
                vw = float(closed["vwap"].iloc[-1])
                gap = round(spot - vw, 2) if vw == vw else None
            except Exception:
                logger.exception("compare trend error")
            basis = "bot ka strategy plan" if any(sig.get("candidate_direction") == d for d in ("BUY_CE", "BUY_PE")) else "manual andaza: 0.4% stop (koi strategy setup nahi)"
            data = compare(sels["BUY_CE"], sels["BUY_PE"], chain, htf, gap, clock.now(), S.get("square_off_time"),
                           strategy_now=dict(signal=sig.get("signal"), blocked=(sig.get("blocked_by") or [])[:2]))
            ee = S.get("entry_end")
            data.update(symbol=symbol, basis=basis, at=clock.now().strftime("%H:%M:%S"),
                        entry_window=dict(end=ee, open=clock.now().time() <= dtime(*map(int, ee.split(":")))))
            compare_cache[key] = (clock.now(), data)
            return ok(**data)
        except Exception as e:
            logger.exception("strike compare error")
            return err(str(e), 500)

    @app.route("/api/watchlist", methods=["POST"])
    def watchlist():
        d = request.json or {}
        wl = list(S.get("watchlist"))
        add, rem = (d.get("add") or "").upper().strip(), (d.get("remove") or "").upper().strip()
        if add:
            if hasattr(api, "resolve") and not api.resolve(add):
                return err(f"'{add}' not found in Angel One instruments")
            if add not in wl:
                wl.append(add)
        if rem and rem in wl:
            wl.remove(rem)
            bot.signals.pop(rem, None)
        S.update({"watchlist": wl})
        return ok(watchlist=S.get("watchlist"))

    @app.route("/api/telegram/test", methods=["POST"])
    def telegram_test():
        good, msg = bot.notifier.test()
        return ok(sent=good, message=msg) if good else err(msg)

    # ------------------------------------------------------------------ control
    @app.route("/api/start", methods=["POST"])
    @app.route("/api/start_trading", methods=["POST"])
    def start():
        bot.start()
        return ok(message="Bot started")

    @app.route("/api/stop", methods=["POST"])
    @app.route("/api/stop_trading", methods=["POST"])
    def stop():
        bot.stop()
        return ok(message="Bot stopped")

    @app.route("/api/mode", methods=["POST"])
    def mode():
        d = request.json or {}
        want_paper = bool(d.get("paper", True))
        if not want_paper:
            if getattr(api, "is_simulation", False):
                return err("LIVE trading needs Angel One live data (DATA_MODE is simulation).")
            if not api.connected():
                return err("Angel One not connected — fix login first.")
            if str(d.get("confirm", "")).strip().upper() != "LIVE":
                return err("Type LIVE to confirm real-money trading.")
            if pm.positions:
                return err("Close open paper positions before switching to LIVE.")
        pm.paper_trading = want_paper
        pm.event("warn" if not want_paper else "info", f"Mode switched to {'PAPER' if want_paper else 'LIVE (REAL MONEY)'}")
        return ok(paper_trading=pm.paper_trading)

    @app.route("/api/toggle_paper_trading", methods=["POST"])
    def toggle_paper_legacy():
        d = request.json or {}
        if d.get("paper_trading", True):
            pm.paper_trading = True
            return ok(paper_trading=True)
        return err("Use the dashboard LIVE switch (requires typed confirmation).")

    @app.route("/api/resume", methods=["POST"])
    def resume():
        pm.resume_trading()
        return ok()

    # ------------------------------------------------------------------ signals
    @app.route("/api/scan", methods=["POST", "GET"])
    def scan():
        return ok(signals=bot.scan_all())

    @app.route("/api/signal/<symbol>")
    def signal(symbol):
        symbol = symbol.upper()
        if request.args.get("refresh") or symbol not in bot.signals:
            bot.scan_symbol(symbol)
        return ok(signal=bot.signals.get(symbol))

    @app.route("/api/analyze", methods=["POST"])
    def analyze_legacy():
        sym = ((request.json or {}).get("symbol") or "NIFTY").upper()
        return ok(signal=bot.scan_symbol(sym))

    @app.route("/api/option_chain/<symbol>")
    def option_chain(symbol):
        return ok(chain=oc.analyze(symbol.upper()))

    # ------------------------------------------------------------------ chart
    store = CandleStore(api)
    ai = MarketAI(api_key=os.getenv("NVIDIA_API_KEY"))
    marker_cache = {}
    to_ts = lambda t: int(pd.Timestamp(t).timestamp())  # naive IST shown as-is

    def exchange_of(symbol):
        ref = api.resolve(symbol) if hasattr(api, "resolve") else None
        return (ref or {}).get("exchange", "NSE")

    def session_open(exchange):
        now = clock.now()
        a, b = (dtime(9, 0), dtime(23, 30)) if exchange == "MCX" else (dtime(9, 15), dtime(15, 30))
        return now.weekday() < 5 and a <= now.time() <= b

    def watch_ticks(symbol):
        """Ask the websocket agent to stream the symbol the chart is showing."""
        try:
            bot.ctx["extra_ticks"] = bot.ctx["extra_ticks"] | {api.price_ref(symbol)}
        except Exception:
            pass

    trace = SignalTrace()
    event_cache = {}
    frame_cache = {}   # (symbol, interval) -> prepared frame incl. the forming candle, for the 1-second live watch
    SIGNAL_DEFAULTS = dict(ema=True, vwap=True, prevday=True, orange=True, trigger=True, fib=True, trade=True,
                           ib=False, noise=False, liquidity=False, fib_extra=False, watch_past=False)

    def expiry_for(symbol):
        today = clock.now().date()

        def f(date):
            if date == today:
                try:
                    return bool(api.is_expiry_day(symbol))
                except Exception:
                    return False
            return date.weekday() == 1  # past days: the recorded expiry flag is not available, Tuesday is assumed
        return f

    def events_between(symbol, tf, closed, start_i, end_i, exch):
        key = (symbol, tf, str(closed.index[start_i]), str(closed.index[end_i]), S.get("min_score"),
               ",".join(S.get("strategies_enabled") or []), S.get("expiry_day_mode"), S.get("timeframe"))
        if key not in event_cache:
            if len(event_cache) > 60:
                event_cache.clear()
            event_cache[key] = session_events(engine, S, closed, start_i, end_i, expiry_for(symbol), exch)
        return event_cache[key]

    def with_recorded(symbol, events):
        out = []
        for e in events:
            e = dict(e)
            if e["kind"] == "confirmed":
                e["recorded"] = trace.lookup(symbol, e["bar_time"])
            out.append(e)
        return out

    def to_markers(events):
        ms = []
        for e in events:
            if e["kind"] == "confirmed":
                call = e["side"] == "CALL"
                ms.append(dict(time=e["ts"], position="belowBar" if call else "aboveBar", color="#16a34a" if call else "#dc2626",
                               shape="arrowUp" if call else "arrowDown", text="CALL" if call else "PUT", id=e["id"], kind="confirmed"))
            else:
                hh, mm = (e.get("bar_close") or "00:00").split(":")[:2]
                if int(mm) % 30 or int(hh) < 10:
                    continue   # the strategy only judges HH:00/HH:30 closes from 10:00; a dot elsewhere explains nothing
                up = e["side"] == "UP"
                ms.append(dict(time=e["ts"], position="aboveBar" if up else "belowBar", color="#98A2B3", shape="circle",
                               text="", id=e["id"], kind="watch_rejected"))
        return ms

    rest_tail = {}   # (symbol, interval) -> forming candle exactly as the exchange's REST history last reported it
    STALE_TICK_S = 15

    def tick_bar(symbol, bm):
        """(candle built on the backend from received ticks, newest tick) — or (None, None) if the feed is not fresh."""
        try:
            ex, tok = api.price_ref(symbol)
        except Exception:
            return None, None
        newest = bot.live_candles.latest_tick(ex, tok)
        if newest is None or (clock.now() - newest[0]).total_seconds() > STALE_TICK_S:
            return None, newest
        return bot.live_candles.bar(ex, tok, bm), newest

    def candle_dict(start, bar):
        return dict(time=to_ts(start), open=bar["open"], high=bar["high"], low=bar["low"], close=bar["close"])

    def chart_frames(symbol, tf):
        """(frame with the forming candle for drawing, frame of closed candles for judging)."""
        bm = BAR_MIN.get(tf, 5)
        df = store.get(symbol, tf)
        if df is None or df.empty:
            return None, None
        full, closed = engine.prepare(df, bar_minutes=bm), engine.prepare(closed_bars(df, bm), bar_minutes=bm)
        for frame in (full, closed):
            if frame is not None:
                frame.attrs["source"] = df.attrs.get("source")
        return full, closed

    def day_levels(row, closed_px, pools, sig, today):
        out = []
        for name, col, color, group in (("PDH", "pdh", "#a855f7", "prevday"), ("PDL", "pdl", "#a855f7", "prevday"),
                                        ("ORH", "orh", "#0ea5e9", "orange"), ("ORL", "orl", "#0ea5e9", "orange"),
                                        ("IBH", "ibh", "#f59e0b", "ib"), ("IBL", "ibl", "#f59e0b", "ib"),
                                        ("Noise top", "noise_ub", "#111827", "noise"), ("Noise bottom", "noise_lb", "#111827", "noise")):
            v = row.get(col)
            if v is not None and v == v:
                out.append(dict(name=name, price=float(v), color=color, group=group))
        up_t, dn_t = triggers(row)
        if up_t is not None:
            out.append(dict(name="CALL trigger", price=up_t, color="#16a34a", group="trigger", dashed=True))
            out.append(dict(name="PUT trigger", price=dn_t, color="#dc2626", group="trigger", dashed=True))
        pools_hi, pools_lo = pools
        for nm, lvl, _, _ in sorted(pools_hi, key=lambda p: p[1])[:3]:
            if lvl > closed_px:
                out.append(dict(name="BSL", price=lvl, color="#ef4444", dashed=True, group="liquidity"))
        for nm, lvl, _, _ in sorted(pools_lo, key=lambda p: -p[1])[:3]:
            if lvl < closed_px:
                out.append(dict(name="SSL", price=lvl, color="#22c55e", dashed=True, group="liquidity"))
        if today and sig.get("sl_spot") and sig.get("candidate_direction"):
            out.append(dict(name="Setup SL", price=sig["sl_spot"], color="#f43f5e", group="trade"))
            out.append(dict(name="Setup TGT", price=sig.get("target_spot"), color="#10b981", group="trade"))
        return out

    def session_signals(symbol, tf, closed, fr, candle=None):
        """Calculated markers, swing, triggers and live watch for today's session (shared by chart and decoder)."""
        exch = exchange_of(symbol)
        today = closed.index[-1].date()
        idx = [k for k, t in enumerate(closed.index) if t.date() == today]
        evs = with_recorded(symbol, events_between(symbol, tf, closed, idx[0], idx[-1], exch)) if idx else []
        pair = swing_pair(closed, len(closed) - 1)
        up_t, dn_t = triggers(closed.iloc[-1])
        lw = live_watch(fr, candle) if (fr is not None and session_open(exch)) else None
        return dict(date=str(today), events=evs, live_watch=lw, swing=_public_pair(pair), trigger_call=up_t, trigger_put=dn_t,
                    confirmed=[e for e in evs if e["kind"] == "confirmed"],
                    no_confirm=no_confirm_text(evs, "Aaj ke session"))

    @app.route("/api/chart/<symbol>")
    def chart(symbol):
        symbol = symbol.upper()
        tf = request.args.get("interval") or S.get("timeframe")
        date = request.args.get("date") or None
        try:
            fr, closed = chart_frames(symbol, tf)
            if fr is None or closed is None:
                return err(f"Not enough candles for {symbol}", 404)
            watch_ticks(symbol)
            exch = exchange_of(symbol)
            bm = BAR_MIN.get(tf, 5)
            today = closed.index[-1].date()
            dates = sorted({t.date() for t in closed.index}, reverse=True)[:12]
            replay = bool(date) and date != str(today)
            if replay:
                day = pd.Timestamp(date).date()
                view = fr[fr["date"] == day]
                pos = [k for k, t in enumerate(closed.index) if t.date() == day]
                if view.empty or not pos:
                    return err(f"{date} ka session data me nahi hai", 404)
                start_i, end_i = pos[0], pos[-1]
            else:
                view = fr.iloc[-min(len(fr), 220):]
                end_i = len(closed) - 1
                start_i = max(30, len(closed) - len(view) - 1)
            candles = [dict(time=to_ts(t), open=r.open, high=r.high, low=r.low, close=r.close) for t, r in view.iterrows()]
            line = lambda col: [dict(time=to_ts(t), value=float(v)) for t, v in view[col].items() if v == v]
            if not replay:
                rest_tail[(symbol, tf)] = dict(candles[-1])
                frame_cache[(symbol, tf)] = fr
                live_bar, _ = tick_bar(symbol, bm) if session_open(exch) else (None, None)
                if live_bar is not None:  # the forming candle comes from received ticks, merged with the exchange's own candle
                    lt = to_ts(live_bar["start"])
                    if lt == candles[-1]["time"]:
                        candles[-1].update(merge_bar(candles[-1], live_bar))
                    elif lt > candles[-1]["time"]:
                        candles.append(candle_dict(live_bar["start"], live_bar))
            first = candles[0]["time"]
            events = [e for e in with_recorded(symbol, events_between(symbol, tf, closed, start_i, end_i, exch)) if e["ts"] >= first]
            last = closed.iloc[end_i]
            pools = engine.liquidity_pools(closed, end_i)
            sig = bot.signals.get(symbol) or {}
            levels = day_levels(last, float(closed["close"].iloc[end_i]) if replay else float(fr["close"].iloc[-1]), pools, sig, not replay)
            pair = swing_pair(closed, end_i)
            volume = float(view["volume"].sum()) if "volume" in view else 0.0
            vwap_source = ("VWAP: din ka volume-weighted average" if volume > 0 else
                           "VWAP: din ka typical-price average (index mein volume nahi hota, isliye barabar wazan)")
            lw = None if replay or not session_open(exch) else live_watch(fr, candles[-1])
            sd = pd.Timestamp(date).date() if replay else today
            dv = view[[t.date() == sd for t in view.index]]
            dv = dv if len(dv) else view
            hi_i, lo_i = int(dv["high"].values.argmax()), int(dv["low"].values.argmin())
            vwv = float(last["vwap"]) if "vwap" in last and last["vwap"] == last["vwap"] else None
            daystat = dict(open=float(dv["open"].iloc[0]), high=float(dv["high"].max()), low=float(dv["low"].min()),
                       last=float(candles[-1]["close"]), vwap=vwv,
                       high_time=pd.Timestamp(dv.index[hi_i]).strftime("%H:%M"), low_time=pd.Timestamp(dv.index[lo_i]).strftime("%H:%M"))
            rules = dict(skip_lunch=bool(S.get("skip_lunch")) and exch != "MCX", entry_end=None if exch == "MCX" else S.get("entry_end"))
            return ok(dict(symbol=symbol, interval=tf, candles=candles, ema9=line("ema9"), ema21=line("ema21"),
                           vwap=line("vwap"), vwap_source=vwap_source, markers=to_markers(events), events=events, live_watch=lw,
                           fib=_public_pair(pair), levels=levels, defaults=SIGNAL_DEFAULTS,
                           sessions=[dict(date=str(d), label="Aaj (live)" if d == today else d.strftime("%d %b %Y")) for d in dates],
                           session=date if replay else str(today), replay=replay, day=daystat, rules=rules,
                           no_confirm=no_confirm_text(events, "Is session" if replay else "Aaj ke session"),
                           last_price=float(fr["close"].iloc[-1]) if not replay else float(view["close"].iloc[-1]),
                           htf_bias=closed["htf_bias"].iloc[end_i], source=fr.attrs.get("source")))
        except Exception as e:
            logger.exception("chart error")
            return err(str(e), 500)

    @app.route("/api/replay_check/<symbol>")
    def replay_check(symbol):
        """Re-run every marker of a session on candles up to its own close: a marker that moves would be repainting."""
        symbol = symbol.upper()
        tf = request.args.get("interval") or S.get("timeframe")
        try:
            raw = store.get(symbol, tf)
            bm = BAR_MIN.get(tf, 5)
            closed_raw = closed_bars(raw, bm)
            fr, closed = chart_frames(symbol, tf)
            day = pd.Timestamp(request.args.get("date") or closed.index[-1].date()).date()
            pos = [k for k, t in enumerate(closed.index) if t.date() == day]
            if not pos:
                return err("session data me nahi hai", 404)
            events = events_between(symbol, tf, closed, pos[0], pos[-1], exchange_of(symbol))
            return ok(**verify_no_lookahead(engine, S, closed_raw, bm, events, expiry_for(symbol), exchange_of(symbol)), date=str(day))
        except Exception as e:
            logger.exception("replay check error")
            return err(str(e), 500)

    @app.route("/api/live/<symbol>")
    def live(symbol):
        """Cheap poll: latest price and the start time of the candle it belongs to."""
        symbol = symbol.upper()
        bm = BAR_MIN.get(request.args.get("interval") or S.get("timeframe"), 5)
        watch_ticks(symbol)
        price = api.get_ltp(symbol, "NSE")
        now = clock.now()
        bar = pd.Timestamp(now).floor(f"{bm}min")
        tf = request.args.get("interval") or S.get("timeframe")
        live_bar, newest = tick_bar(symbol, bm)
        candle = None
        if live_bar is not None:  # high / low / close are the backend's, built from received ticks by exchange time
            candle = candle_dict(live_bar["start"], live_bar)
            rest = rest_tail.get((symbol, tf))
            if rest and rest["time"] == candle["time"]:
                candle.update(merge_bar(rest, live_bar))
            bar = live_bar["start"]
        fr = frame_cache.get((symbol, tf))
        lw = None
        if candle is not None and fr is not None and to_ts(fr.index[-1]) == candle["time"] and session_open(exchange_of(symbol)):
            lw = live_watch(fr, candle)
        return ok(price=price, bar_time=to_ts(bar), clock=now.strftime("%H:%M:%S"), candle=candle, live_watch=lw,
                  tick_time=newest[0].strftime("%H:%M:%S") if newest else None,
                  tick_lag_s=round((now - newest[0]).total_seconds(), 1) if newest else None,
                  market_open=session_open(exchange_of(symbol)),
                  streaming=bool(getattr(bot.market_data, "connected", False)))

    closes = {}

    def previous_close(symbol):
        """Official previous close from the live quote; None if the feed cannot say."""
        key = (symbol, clock.now().date())
        if key not in closes:
            try:
                quote = api.get_quote(*api.price_ref(symbol))
                closes[key] = float(quote["close"]) or None
            except Exception:
                return None
        return closes[key]

    def decoded(symbol, tf):
        fr, closed = chart_frames(symbol, tf)
        if closed is None:
            return None
        exch = exchange_of(symbol)
        price = api.get_ltp(symbol, "NSE")
        options = oc.analyze(symbol, spot=price)
        # the verdict always uses the bot's own timeframe, whatever the chart is showing
        bot_tf = S.get("timeframe")
        signal_frame = closed if bot_tf == tf else chart_frames(symbol, bot_tf)[1]
        allowed, why = pm.is_trading_allowed("MCX" if exch == "MCX" else "NSE")
        result = engine.evaluate(signal_frame, option_ctx=options, is_expiry_day=api.is_expiry_day(symbol),
                                 extra_blocks=[] if allowed else [why], exchange=exch)
        if signal_frame.attrs.get("source") == "yahoo":
            result.update(signal="HOLD", blocked_by=["Angel One candles nahi aaye — delayed Yahoo data par trade nahi"])
        sg = session_signals(symbol, tf, closed, fr)
        brief = lambda e: dict(kind=e["kind"], side=e["side"], candle=f"{e['bar_open']}-{e['bar_close']}", trigger=(e.get("trigger") or {}).get("level"),
                               close=(e.get("trigger") or {}).get("close"), summary=e["summary"], reasons=e["reasons"][:3])
        rejected = [e for e in sg["events"] if e["kind"] == "watch_rejected"]
        signals = dict(calculated_by="strategy engine + chart_signals (no model involved)", trigger_call=sg["trigger_call"], trigger_put=sg["trigger_put"],
                       swing=(sg["swing"] and dict(text=sg["swing"]["text"], levels={x["label"]: x["price"] for x in sg["swing"]["levels"] if x["default"]})),
                       confirmed_setups=[brief(e) for e in sg["confirmed"]], rejected_watch_count=len(rejected),
                       last_rejected_watches=[brief(e) for e in rejected[-3:]], live_watch=sg["live_watch"] and sg["live_watch"]["reasons"],
                       no_confirm=sg["no_confirm"])
        return decode(symbol, closed, price, result, options, S, session_open(exch), exch, previous_close(symbol), signals=signals)

    @app.route("/api/decode/<symbol>")
    def decode_chart(symbol):
        symbol = symbol.upper()
        try:
            facts = decoded(symbol, request.args.get("interval") or S.get("timeframe"))
            return ok(facts=facts) if facts else err(f"Not enough candles for {symbol}", 404)
        except Exception as e:
            logger.exception("decode error")
            return err(str(e), 500)

    @app.route("/api/ai/<symbol>", methods=["POST"])
    def ai_explain(symbol):
        symbol = symbol.upper()
        d = request.json or {}
        try:
            facts = decoded(symbol, d.get("interval") or S.get("timeframe"))
        except Exception as e:
            logger.exception("ai facts error")
            return err(str(e), 500)
        if not facts:
            return err(f"Not enough candles for {symbol}", 404)
        res = ai.explain(facts, d.get("question"))
        return ok(text=res["text"]) if res["ok"] else err(res["error"], 503)

    story_cache = {}

    @app.route("/api/desk_story")
    def desk_story():
        """Plain numbers for the Desk card: where price is versus the strategy's own entry lines, and the next check time."""
        out = []
        for symbol in list(S.get("watchlist") or [])[:6]:
            try:
                hit = story_cache.get(symbol)
                if hit and (clock.now() - hit[0]).total_seconds() < 12:
                    out.append(hit[1])
                    continue
                tf = S.get("timeframe")
                _, closed = chart_frames(symbol, tf)
                if closed is None:
                    continue
                exch = exchange_of(symbol)
                price = api.get_ltp(symbol, "NSE")
                up_t, dn_t = triggers(closed.iloc[-1])
                sig = bot.signals.get(symbol) or {}
                nxt = next_check_time(clock.now(), S, exch) if session_open(exch) else None
                row = dict(symbol=symbol, price=price, trigger_call=up_t, trigger_put=dn_t,
                           to_call=None if (up_t is None or not price) else round(up_t - price, 1),
                           to_put=None if (dn_t is None or not price) else round(price - dn_t, 1),
                           htf_bias=str(closed["htf_bias"].iloc[-1]), next_check=nxt.strftime("%H:%M") if nxt else None,
                           signal=sig.get("signal"), score=sig.get("score"), min_score=sig.get("min_score") or S.get("min_score"),
                           blocked=(sig.get("blocked_by") or [])[:2], market_open=session_open(exch))
                story_cache[symbol] = (clock.now(), row)
                out.append(row)
            except Exception:
                logger.exception("desk story error")
        return ok(symbols=out, strategy="noise_breakout" if "noise_breakout" in (S.get("strategies_enabled") or []) else ",".join(S.get("strategies_enabled") or []))

    @app.route("/api/page_explain", methods=["POST"])
    def page_explain():
        """NVIDIA explains what a dashboard page is showing, from numbers the page sent. No account data, no new signals."""
        d = request.json or {}
        page = str(d.get("page") or "")[:30]
        facts = d.get("facts")
        raw = json.dumps(facts, default=str) if facts is not None else ""
        if len(raw) > 7000:
            return err("Facts bahut bade hain", 400)
        res = ai.explain_page(page, facts, d.get("question"))
        return ok(text=res["text"]) if res["ok"] else err(res["error"], 503)

    @app.route("/api/marker_explain/<symbol>", methods=["POST"])
    def marker_explain(symbol):
        """NVIDIA explains ONE already-recorded marker. It gets the recorded numbers only and creates no signal."""
        symbol = symbol.upper()
        d = request.json or {}
        tf = d.get("interval") or S.get("timeframe")
        try:
            fr, closed = chart_frames(symbol, tf)
            day = pd.Timestamp(d.get("date") or closed.index[-1].date()).date()
            pos = [k for k, t in enumerate(closed.index) if t.date() == day]
            evs = with_recorded(symbol, events_between(symbol, tf, closed, pos[0], pos[-1], exchange_of(symbol))) if pos else []
            ev = next((e for e in evs if e["id"] == d.get("id")), None)
            if ev is None:
                return err("Marker nahi mila", 404)
            keep = ("kind", "side", "bar_open", "bar_close", "date", "ohlc", "trigger", "score", "min_score", "checks", "reasons", "swing", "recorded")
            res = ai.explain_marker({k: ev.get(k) for k in keep})
            return ok(text=res["text"]) if res["ok"] else err(res["error"], 503)
        except Exception as e:
            logger.exception("marker explain error")
            return err(str(e), 500)

    # ------------------------------------------------------------------ trading
    @app.route("/api/preview_trade", methods=["POST"])
    def preview_trade():
        d = request.json or {}
        sym = (d.get("symbol") or "NIFTY").upper()
        direction = d.get("direction")
        sig = bot.signals.get(sym) or {}
        sig_use = dict(sig) if sig.get("candidate_direction") == direction else {"direction": direction, "risk_spot": None}
        sig_use["direction"] = direction
        return ok(plan=fo.prepare_option_trade(sym, sig_use))

    @app.route("/api/trade", methods=["POST"])
    @app.route("/api/execute_trade", methods=["POST"])
    def trade():
        d = request.json or {}
        sym = (d.get("symbol") or "NIFTY").upper()
        direction = d.get("direction") or d.get("trade_direction")
        if direction not in ("BUY_CE", "BUY_PE"):
            return err("direction must be BUY_CE or BUY_PE")
        if not pm.paper_trading and str(d.get("confirm", "")).upper() != "YES":
            return err("LIVE order needs confirm=YES")
        sig = bot.signals.get(sym) or {}
        sig_use = dict(sig) if sig.get("candidate_direction") == direction else {"direction": direction, "risk_spot": None}
        sig_use["direction"] = direction
        plan = fo.prepare_option_trade(sym, sig_use)
        if not plan.get("valid"):
            return err(plan.get("reason"))
        res = pm.open_position(plan, signal=sig_use, manual=True)
        if res.get("status") != "SUCCESS":
            return err(res.get("reason") or res.get("status"))
        return ok(res)

    @app.route("/api/exit", methods=["POST"])
    @app.route("/api/close_position", methods=["POST"])
    def exit_pos():
        d = request.json or {}
        return ok(result=pm.close_position(d.get("id"), "Manual exit"))

    @app.route("/api/exit_all", methods=["POST"])
    def exit_all():
        bot.stop()
        return ok(result=pm.close_all("KILL SWITCH"))

    # ------------------------------------------------------------------ settings
    @app.route("/api/settings", methods=["GET"])
    def get_settings():
        return ok(values=S.all(), schema=Settings.schema())

    @app.route("/api/settings", methods=["POST"])
    def set_settings():
        applied, errors = S.update(request.json or {})
        if applied:
            pm.event("info", "Settings updated: " + ", ".join(f"{k}={v}" for k, v in applied.items()))
        return ok(applied=applied, errors=errors, values=S.all())

    @app.route("/api/settings/reset", methods=["POST"])
    def reset_settings():
        S.reset()
        pm.event("info", "Settings reset to defaults")
        return ok(values=S.all())

    # ------------------------------------------------------------------ journal / backtest
    @app.route("/api/journal")
    def journal():
        book = bot.shadow if request.args.get("book") == "shadow" else pm
        rows = book.read_journal()
        net = [float(r["net_pnl"]) for r in rows]
        wins = [x for x in net if x > 0]
        losses = [x for x in net if x <= 0]
        stats = dict(trades=len(net), net=round(sum(net), 2), win_rate=round(100 * len(wins) / len(net), 1) if net else 0,
                     profit_factor=round(sum(wins) / abs(sum(losses)), 2) if losses and sum(losses) else None,
                     avg_win=round(sum(wins) / len(wins), 2) if wins else 0,
                     avg_loss=round(sum(losses) / len(losses), 2) if losses else 0)

        def group(keyfn):
            g = {}
            for r in rows:
                k = keyfn(r)
                b = g.setdefault(k, dict(trades=0, net=0.0, wins=0))
                b["trades"] += 1
                b["net"] = round(b["net"] + float(r["net_pnl"]), 2)
                b["wins"] += float(r["net_pnl"]) > 0
            return g
        eq, run = [], 0.0
        for r in rows:
            run += float(r["net_pnl"])
            eq.append(dict(t=r.get("exit_time"), equity=round(run, 2)))
        stats["by_setup"] = group(lambda r: r.get("setup") or "-")
        stats["by_symbol"] = group(lambda r: r.get("symbol") or "-")
        stats["by_hour"] = group(lambda r: (r.get("entry_time") or "T00")[11:13] + ":00")
        stats["by_exit"] = group(lambda r: (r.get("exit_reason") or "-").split(" ")[0])
        stats["equity"] = eq
        extra = {}
        if book is bot.shadow:
            extra = dict(open_positions=bot.shadow.summary()["positions"], events=list(bot.shadow.events)[:40],
                         capital=bot.shadow.capital_override)
        return ok(rows=rows[::-1], stats=stats, **extra)

    @app.route("/api/recorder")
    def recorder():
        import glob
        import os
        from app.agents.recorder import DATA_DIR
        files = sorted(glob.glob(os.path.join(DATA_DIR, "options", "*", "*.csv.gz")))
        days = {}
        for f in files:
            sym = os.path.basename(os.path.dirname(f))
            days.setdefault(sym, []).append(dict(day=os.path.basename(f)[:10], kb=round(os.path.getsize(f) / 1024, 1)))
        return ok(status=bot.recorder.status(), days=days, data_dir=os.path.abspath(DATA_DIR))

    @app.route("/api/backtest", methods=["POST"])
    def backtest():
        d = request.json or {}
        sym = (d.get("symbol") or "NIFTY").upper()
        days = int(d.get("days") or 30)
        tf = S.get("timeframe")
        bm = {"THREE_MINUTE": 3, "FIVE_MINUTE": 5, "FIFTEEN_MINUTE": 15}.get(tf, 5)
        df = api.get_historical_data(sym, "NSE", tf, days=days + 21)  # +3 weeks warm-up for the noise area
        if df is None or df.empty:
            return err("No historical data")
        warning = history_warning(df)
        lot = api.lot_size(sym)
        ivd = _vix_iv(sym, days + 30)
        iv = None
        if not ivd:  # stocks / commodities: realised volatility of the candles × 1.1 (options trade a bit rich)
            r = np.log(df["close"]).diff().dropna()
            bars_per_day = max(1, len(df) / max(1, len(set(df.index.date))))
            iv = float(min(1.5, max(0.08, r.std() * math.sqrt(bars_per_day * 252) * 1.1)))
        step = api.strike_step(sym) if hasattr(api, "strike_step") else None
        ref = api.resolve(sym) if hasattr(api, "resolve") else None
        res = Backtester(engine, S).run(df, sym, lot_size=lot, bar_minutes=bm, iv_by_day=ivd, iv=iv, strike_step=step,
                                        exchange=(ref or {}).get("exchange", "NSE"))
        res["warning"] = warning
        res["data_source"] = ("simulated" if getattr(api, "is_simulation", False) else
                              "Yahoo (delayed)" if df.attrs.get("source") == "yahoo" else "Angel One history")
        res["iv_source"] = "India VIX (daily)" if ivd else f"realised volatility {iv * 100:.0f}%" if iv else "fixed IV"
        return ok(result=res)

    _vix_cache = {}

    def _vix_iv(sym, days):
        """Daily IV from India VIX (BANKNIFTY ≈ 1.2× VIX) — far closer to real option prices than one fixed IV."""
        if getattr(api, "is_simulation", False) or not hasattr(api, "smart_api"):
            return None
        key = (clock.now().date(), days)
        if key not in _vix_cache:
            try:
                v = api.get_historical_data("INDIAVIX", "NSE", "ONE_DAY", days=days)
                _vix_cache[key] = {d.date(): float(c) / 100 for d, c in v["close"].items()} if v is not None and not v.empty else {}
            except Exception:
                _vix_cache[key] = {}
        mult = {"BANKNIFTY": 1.2, "FINNIFTY": 1.1, "MIDCPNIFTY": 1.35}.get(sym, 1.0)
        base = _vix_cache[key]
        return {d: v * mult for d, v in base.items()} if base and sym in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX") else None

    @app.route("/api/events")
    def events():
        return ok(events=list(pm.events))
