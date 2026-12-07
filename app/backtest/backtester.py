"""
Event-driven backtester that runs THE SAME StrategyEngine bar-by-bar
(no look-ahead) and models option premium with Black-Scholes
(delta, gamma AND theta decay), slippage and real Indian charges.

Option-chain OI is not available historically, so those points are
scored as neutral (same as live when OI is missing).
"""
import logging
import math
from datetime import datetime, time as dtime, timedelta

import numpy as np
import pandas as pd

from app.utils.position_manager import estimate_charges

logger = logging.getLogger(__name__)

STEP = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25}
DEFAULT_LOT = {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60, "MIDCPNIFTY": 120}
DEFAULT_IV = {"NIFTY": 0.13, "BANKNIFTY": 0.16, "FINNIFTY": 0.15, "MIDCPNIFTY": 0.19}
OFFSET = {"ITM2": -2, "ITM1": -1, "ATM": 0, "OTM1": 1, "OTM2": 2}


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, iv, kind):
    T = max(T, 1e-5)
    d1 = (math.log(S / K) + 0.5 * iv * iv * T) / (iv * math.sqrt(T))
    d2 = d1 - iv * math.sqrt(T)
    if kind == "CE":
        return max(0.05, S * _ncdf(d1) - K * _ncdf(d2))
    return max(0.05, K * _ncdf(-d2) - S * _ncdf(-d1))


def _t(s):
    hh, mm = s.split(":")
    return dtime(int(hh), int(mm))


class Backtester:
    def __init__(self, engine, settings):
        self.engine = engine
        self.S = settings

    def _expiry_for(self, day, symbol):
        d = day
        while d.weekday() != 1:  # Tuesday expiries (NSE from Sep-2025)
            d += timedelta(days=1)
        if symbol != "NIFTY":
            while (d + timedelta(days=7)).month == d.month:
                d += timedelta(days=7)
        return d

    def run(self, df, symbol, lot_size=None, iv=None, bar_minutes=5, slippage_pct=0.5, iv_by_day=None, strike_step=None, exchange="NSE"):
        """iv_by_day: optional {date: iv} (e.g. from India VIX) — far more realistic than one fixed IV."""
        S = self.S
        symbol = symbol.upper()
        lot = int(lot_size or DEFAULT_LOT.get(symbol, 50))
        iv = float(iv or DEFAULT_IV.get(symbol, 0.15))
        iv_by_day = iv_by_day or {}
        frame = self.engine.prepare(df, bar_minutes=bar_minutes)
        if frame is None:
            return {"error": "Not enough data"}
        step = strike_step or STEP.get(symbol, 50)
        capital = float(S.get("capital"))
        equity = capital
        trades, curve = [], []
        pos = None
        day_state = {}
        skipped = {}
        H, L, C, O = (frame[k].values for k in ("high", "low", "close", "open"))
        idx = frame.index
        sq = dtime(23, 0) if exchange == "MCX" else _t(S.get("square_off_time"))

        def prem(spot, strike, kind, ts):
            exp = datetime.combine(self._expiry_for(ts.date(), symbol), dtime(15, 30))
            T = max((exp - ts.to_pydatetime()).total_seconds(), 300) / (365 * 24 * 3600)
            return bs(spot, strike, T, iv_by_day.get(ts.date(), iv), kind)

        for i in range(30, len(frame)):
            ts = idx[i]
            bar_end = ts + pd.Timedelta(minutes=bar_minutes)
            day = ts.date()
            ds = day_state.setdefault(day, dict(pnl=0.0, n=0, consec=0, last_loss=None, halted=False))

            # ---------------- manage open position on this bar ----------------
            if pos is not None:
                k, K = pos["kind"], pos["strike"]
                # favourable / adverse spot extremes in this bar
                fav = H[i] if k == "CE" else L[i]
                adv = L[i] if k == "CE" else H[i]
                p_adv = prem(adv, K, k, bar_end)
                p_fav = prem(fav, K, k, bar_end)
                p_close = prem(C[i], K, k, bar_end)
                exit_px, reason = None, None
                if p_adv <= pos["sl"]:  # conservative: adverse first
                    exit_px, reason = pos["sl"], "Trailing SL" if pos["be"] else "Stop-loss"
                elif p_fav >= pos["tgt"]:
                    exit_px, reason = pos["tgt"], "Target"
                else:
                    pos["peak"] = max(pos["peak"], p_fav)
                    gain_r = (p_fav - pos["entry"]) / pos["R"]
                    if S.get("breakeven_at_r") and not pos["be"] and gain_r >= S.get("breakeven_at_r"):
                        pos["be"] = True
                        pos["sl"] = max(pos["sl"], pos["entry"] * 1.005)
                    pe = S.get("partial_exit_at_r")
                    if pe and not pos["partial"] and gain_r >= pe and pos["qty"] // lot >= 2:
                        q = (pos["qty"] // lot // 2) * lot
                        px = pos["entry"] + pe * pos["R"]
                        pos["booked"] += (px * (1 - slippage_pct / 100) - pos["entry"]) * q
                        pos["sold_val"] += px * q
                        pos["qty"] -= q
                        pos["partial"] = True
                    if S.get("trail_mode") != "off" and pos["be"]:
                        if S.get("trail_mode") == "pct":
                            tsl = pos["peak"] * (1 - S.get("trail_pct") / 100)
                        else:
                            tsl = pos["peak"] - S.get("trail_atr_mult") * max(pos["patr"], pos["R"] * 0.5)
                        pos["sl"] = max(pos["sl"], tsl)
                    if (k == "CE" and C[i] < pos["spot_sl"]) or (k == "PE" and C[i] > pos["spot_sl"]):
                        exit_px, reason = p_close, "Setup invalidated"
                    elif (bar_end - pos["t"]).total_seconds() / 60 >= S.get("max_hold_minutes") and \
                            (p_close - pos["entry"]) / pos["R"] < 0.5:
                        exit_px, reason = p_close, "Time stop"
                    elif bar_end.time() >= sq or (i + 1 < len(frame) and idx[i + 1].date() != day):
                        exit_px, reason = p_close, "Square-off"
                if exit_px is not None:
                    px = exit_px * (1 - slippage_pct / 100)
                    pos["booked"] += (px - pos["entry"]) * pos["qty"]
                    pos["sold_val"] += px * pos["qty"]
                    charges = estimate_charges(pos["entry"] * pos["qty0"], pos["sold_val"], 3 if pos["partial"] else 2)
                    net = pos["booked"] - charges
                    equity += net
                    ds["pnl"] += net
                    ds["n"] += 1
                    if net < 0:
                        ds["consec"] += 1
                        ds["last_loss"] = bar_end
                    else:
                        ds["consec"] = 0
                    trades.append(dict(
                        entry_time=str(pos["t"]), exit_time=str(bar_end), direction=pos["dir"], setup=pos["setup"],
                        score=pos["score"], strike=K, qty=pos["qty0"], entry=round(pos["entry"], 2),
                        exit=round(pos["sold_val"] / pos["qty0"], 2), gross=round(pos["booked"], 2),
                        charges=charges, net=round(net, 2), r=round(pos["booked"] / (pos["R"] * pos["qty0"]), 2),
                        reason=reason, hour=pos["t"].hour))
                    pos = None
                curve.append(dict(t=str(bar_end), equity=round(equity, 2)))
                continue

            curve.append(dict(t=str(bar_end), equity=round(equity, 2)))

            # ---------------- look for entries ----------------
            if ds["halted"] or ds["n"] >= S.get("max_trades_per_day"):
                continue
            if ds["pnl"] <= -capital * S.get("max_daily_loss_pct") / 100 or ds["consec"] >= S.get("max_consecutive_losses"):
                ds["halted"] = True
                continue
            lock = S.get("daily_profit_lock_pct")
            if lock and ds["pnl"] >= capital * lock / 100:
                continue
            if ds["last_loss"] is not None and (bar_end - ds["last_loss"]).total_seconds() / 60 < S.get("cooldown_after_loss_min"):
                continue
            if bar_end.time() >= sq:
                continue
            exp_day = self._expiry_for(day, symbol) == day
            sig = self.engine.evaluate(frame, i, option_ctx=None, is_expiry_day=exp_day, exchange=exchange)
            if sig["signal"] not in ("BUY_CE", "BUY_PE"):
                continue
            # enter at next bar open (realistic)
            if i + 1 >= len(frame) or idx[i + 1].date() != day:
                continue
            kind = "CE" if sig["signal"] == "BUY_CE" else "PE"
            spot_in = O[i + 1]
            atm = round(spot_in / step) * step
            if S.get("strike_selection") == "SMART":
                picked = self._smart_pick(sig, spot_in, atm, step, kind, idx[i + 1], symbol, lot, iv_by_day.get(day, iv),
                                          capital, slippage_pct, sq)
                if picked is None:
                    skipped["SMART: no strike passed filters"] = skipped.get("SMART: no strike passed filters", 0) + 1
                    continue
                K, entry, plan = picked
            else:
                off = OFFSET.get(S.get("strike_selection"), 0)
                K = atm + off * step if kind == "CE" else atm - off * step
                entry = prem(spot_in, K, kind, idx[i + 1]) * (1 + slippage_pct / 100)
                if not (S.get("min_premium") <= entry <= S.get("max_premium")):
                    skipped["premium outside min/max"] = skipped.get("premium outside min/max", 0) + 1
                    continue
                plan = self.engine.premium_plan(sig, entry)
            risk_budget = capital * S.get("risk_per_trade_pct") / 100
            cap_budget = capital * S.get("max_capital_per_trade_pct") / 100
            lots_cap = int(cap_budget // (entry * lot))
            lots = min(int(risk_budget // (plan["premium_risk"] * lot)), lots_cap, int(S.get("max_lots")))
            if lots < 1 and lots_cap >= 1 and S.get("one_lot_max_risk_pct") and \
                    plan["premium_risk"] * lot <= capital * S.get("one_lot_max_risk_pct") / 100:
                lots = 1
            if lots < 1:
                skipped["position size < 1 lot (capital too small)"] = skipped.get("position size < 1 lot (capital too small)", 0) + 1
                continue
            R = entry - plan["sl"]
            pos = dict(t=idx[i + 1], dir=sig["signal"], kind=kind, strike=K, entry=entry, sl=plan["sl"], tgt=plan["target"],
                       R=R, qty=lots * lot, qty0=lots * lot, peak=entry, be=False, partial=False, booked=0.0, sold_val=0.0,
                       spot_sl=sig["sl_spot"], setup=sig["setup"], score=sig["score"],
                       patr=max(0.05, sig["atr"] * plan["delta"]))

        out = self._stats(trades, curve, capital, symbol, frame)
        out["skipped_signals"] = skipped
        out["lot_size"] = lot
        return out

    def _smart_pick(self, sig, spot, atm, step, kind, ts, symbol, lot, iv, capital, slippage_pct, sq):
        """Same ranking as the live StrikeSelector, on Black-Scholes prices (flat IV from India VIX)."""
        from app.agents.strike_selector import rank_strikes
        S = self.S
        exp = datetime.combine(self._expiry_for(ts.date(), symbol), dtime(15, 30))
        T = max((exp - ts.to_pydatetime()).total_seconds(), 300) / (365 * 24 * 3600)
        cands = []
        for k in range(-6, 7):
            K = atm + k * step
            px = bs(spot, K, T, iv, kind)
            half = max(0.05, px * slippage_pct / 100)
            cands.append(dict(strike=K, price=px, bid=px - half, ask=px + half, oi=None, lot=lot))
        hold = min(S.get("expected_hold_min"), max(10, (datetime.combine(ts.date(), sq) - ts.to_pydatetime()).total_seconds() / 60))
        cfg = dict(win_rate=S.get("assumed_win_rate") / 100, min_delta=S.get("min_delta"), max_delta=S.get("max_delta"),
                   min_premium=S.get("min_premium"), max_premium=S.get("max_premium"), max_spread_pct=99, min_oi=0,
                   risk_budget=capital * S.get("risk_per_trade_pct") / 100, cap_budget=capital * S.get("max_capital_per_trade_pct") / 100,
                   one_lot_risk_cap=capital * S.get("one_lot_max_risk_pct") / 100, max_lots=S.get("max_lots"), fallback_iv=iv)
        ranked, _ = rank_strikes(sig["signal"], spot, sig["sl_spot"], sig["target_spot"], cands, T, hold, cfg)
        if not ranked:
            return None
        b = ranked[0]
        plan = dict(sl=max(0.5, b["entry"] - b["loss"]), target=b["entry"] + b["gain"], premium_risk=b["loss"],
                    delta=abs(b["delta"]))
        return b["strike"], b["entry"], plan

    @staticmethod
    def _stats(trades, curve, capital, symbol, frame):
        n = len(trades)
        net = [t["net"] for t in trades]
        wins = [x for x in net if x > 0]
        losses = [x for x in net if x <= 0]
        eq = np.array([c["equity"] for c in curve]) if curve else np.array([capital])
        peak = np.maximum.accumulate(eq)
        dd = (eq - peak)
        max_dd = float(dd.min()) if len(dd) else 0.0
        by_setup = {}
        for t in trades:
            b = by_setup.setdefault(t["setup"], dict(trades=0, net=0.0, wins=0))
            b["trades"] += 1
            b["net"] = round(b["net"] + t["net"], 2)
            b["wins"] += t["net"] > 0
        by_reason = {}
        for t in trades:
            by_reason[t["reason"]] = by_reason.get(t["reason"], 0) + 1
        days = len(set(frame.index.date))
        step = max(1, len(curve) // 400)
        return dict(
            symbol=symbol, days=days, bars=len(frame), trades=n,
            win_rate=round(100 * len(wins) / n, 1) if n else 0,
            net_pnl=round(sum(net), 2), return_pct=round(100 * sum(net) / capital, 2),
            gross_profit=round(sum(wins), 2), gross_loss=round(sum(losses), 2),
            profit_factor=round(sum(wins) / abs(sum(losses)), 2) if losses and sum(losses) != 0 else (None if not wins else 99),
            avg_win=round(np.mean(wins), 2) if wins else 0, avg_loss=round(np.mean(losses), 2) if losses else 0,
            expectancy=round(np.mean(net), 2) if net else 0,
            avg_r=round(np.mean([t["r"] for t in trades]), 2) if trades else 0,
            max_drawdown=round(max_dd, 2), max_drawdown_pct=round(100 * max_dd / capital, 2),
            charges_paid=round(sum(t["charges"] for t in trades), 2),
            by_setup=by_setup, exit_reasons=by_reason,
            equity_curve=curve[::step] + ([curve[-1]] if curve and (len(curve) - 1) % step else []),
            trades_list=trades[-300:],
        )
