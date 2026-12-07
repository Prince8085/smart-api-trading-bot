"""
StrikeSelector agent — picks the option contract that gives the MOST payoff per rupee risked.

For every strike around ATM (same expiry, CE for bullish / PE for bearish):
  1. Implied volatility is solved from the LIVE market price (so expensive / cheap
     strikes are seen as they really are — the smile and skew are respected).
  2. The option is RE-PRICED with Black-Scholes at:
        * the signal's spot TARGET, after the expected holding time  -> premium at target
        * the signal's spot STOP-LOSS (reached sooner)               -> premium at stop
     This includes delta, gamma AND theta decay, plus the bid/ask spread you pay.
  3. reward_to_risk = (premium at target − entry) / (entry − premium at stop)
     expected_value  = p·gain − (1−p)·loss   (p = backtested win-rate of the setup)
  4. Contracts are rejected if illiquid (OI/volume), spread too wide, delta outside
     the safe band (deep OTM "lottery" strikes lose money on average — research:
     Coval & Shumway 2001 and SEBI FY26 study: 90% of option buyers lose), premium
     outside limits, or 1 lot cannot be afforded inside the risk budget.
  5. The winner has the best reward-to-risk among the survivors (EV per ₹ risk).

So the bot does NOT just buy "the cheapest" option — it buys the one whose price
would rise the most, relative to what you can lose, if the expected move happens.
"""
import logging
import math
from datetime import datetime, time as dtime

import pandas as pd

from app.utils import clock

logger = logging.getLogger(__name__)
YEAR = 365 * 24 * 3600


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(S, K, T, iv, kind):
    T = max(T, 1e-6)
    iv = max(iv, 1e-4)
    d1 = (math.log(S / K) + 0.5 * iv * iv * T) / (iv * math.sqrt(T))
    d2 = d1 - iv * math.sqrt(T)
    if kind == "CE":
        return max(0.0, S * _ncdf(d1) - K * _ncdf(d2))
    return max(0.0, K * _ncdf(-d2) - S * _ncdf(-d1))


def bs_delta(S, K, T, iv, kind):
    T = max(T, 1e-6)
    d1 = (math.log(S / K) + 0.5 * iv * iv * T) / (max(iv, 1e-4) * math.sqrt(T))
    return _ncdf(d1) if kind == "CE" else _ncdf(d1) - 1.0


def implied_vol(price, S, K, T, kind, lo=0.01, hi=4.0):
    intrinsic = max(0.0, S - K) if kind == "CE" else max(0.0, K - S)
    if price <= intrinsic + 1e-6 or T <= 0:
        return None
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if bs_price(S, K, T, mid, kind) > price:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def rank_strikes(direction, spot, sl_spot, target_spot, contracts, years_to_expiry, hold_minutes, cfg):
    """
    Pure function (used live AND in the backtester).
    contracts: list of dict(strike, price, bid, ask, oi, volume, lot, ...). Returns (ranked survivors, rejected).
    cfg: dict(win_rate, min_delta, max_delta, min_premium, max_premium, max_spread_pct, min_oi, risk_budget, cap_budget,
              one_lot_risk_cap)
    """
    kind = "CE" if direction == "BUY_CE" else "PE"
    T0 = max(years_to_expiry, 60 / YEAR)
    T_tgt = max(T0 - hold_minutes * 60 / YEAR, 30 / YEAR)
    T_sl = max(T0 - hold_minutes * 60 / YEAR / 3, 30 / YEAR)
    p = float(cfg.get("win_rate", 0.33))
    out, rejected = [], []
    for c in contracts:
        K, price = float(c["strike"]), float(c.get("price") or 0)
        why = []
        if price <= 0:
            rejected.append(dict(c, why="no price"))
            continue
        bid, ask = c.get("bid") or 0, c.get("ask") or 0
        spread_pct = (ask - bid) / ask * 100 if bid > 0 and ask > 0 else None
        entry = ask if ask > 0 else price * 1.003
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else price
        iv = implied_vol(mid, spot, K, T0, kind) or cfg.get("fallback_iv", 0.15)
        delta = bs_delta(spot, K, T0, iv, kind)
        p_tgt = bs_price(target_spot, K, T_tgt, iv, kind)
        p_sl = bs_price(sl_spot, K, T_sl, iv, kind)
        half_spread = (spread_pct or 0.6) / 200.0
        exit_tgt = p_tgt * (1 - half_spread)
        exit_sl = p_sl * (1 - half_spread)
        gain = exit_tgt - entry
        loss = max(entry - exit_sl, entry * 0.04)
        rr = gain / loss if loss > 0 else 0
        ev = p * gain - (1 - p) * loss
        lot = int(c.get("lot") or 1)
        risk_per_lot = loss * lot
        cost_per_lot = entry * lot
        lots_risk = math.floor(cfg.get("risk_budget", 1e18) / risk_per_lot) if risk_per_lot > 0 else 0
        lots_cap = math.floor(cfg.get("cap_budget", 1e18) / cost_per_lot) if cost_per_lot > 0 else 0
        lots = min(lots_risk, lots_cap, int(cfg.get("max_lots", 1)))
        small = False
        if lots < 1 and lots_cap >= 1 and risk_per_lot <= cfg.get("one_lot_risk_cap", 0):
            lots, small = 1, True
        row = dict(c, kind=kind, iv=round(iv * 100, 1), delta=round(delta, 2), entry=round(entry, 2),
                   spread_pct=None if spread_pct is None else round(spread_pct, 2),
                   prem_at_target=round(p_tgt, 2), prem_at_sl=round(p_sl, 2), gain=round(gain, 2), loss=round(loss, 2),
                   pct_gain=round(100 * gain / entry, 1), pct_loss=round(100 * loss / entry, 1), rr=round(rr, 2),
                   ev_per_risk=round(ev / loss, 3) if loss else 0, lots=lots, small_account=small,
                   cost_per_lot=round(cost_per_lot, 2), risk_per_lot=round(risk_per_lot, 2))
        ad = abs(delta)
        if ad < cfg.get("min_delta", 0.25):
            why.append(f"delta {ad:.2f} too low (lottery strike)")
        if ad > cfg.get("max_delta", 0.75):
            why.append(f"delta {ad:.2f} too high (costly, little leverage)")
        if entry < cfg.get("min_premium", 0):
            why.append(f"premium ₹{entry:.1f} < min")
        if entry > cfg.get("max_premium", 1e9):
            why.append(f"premium ₹{entry:.1f} > max")
        if spread_pct is not None and spread_pct > cfg.get("max_spread_pct", 99):
            why.append(f"spread {spread_pct:.1f}% too wide")
        if c.get("oi") is not None and cfg.get("min_oi") and c["oi"] < cfg["min_oi"]:
            why.append(f"OI {c['oi']:,.0f} too low")
        if gain <= 0:
            why.append("no gain even if target is hit (theta/spread eat it)")
        if lots < 1:
            why.append(f"1 lot risk ₹{risk_per_lot:,.0f} / cost ₹{cost_per_lot:,.0f} exceeds budget")
        if why:
            row["why"] = "; ".join(why)
            rejected.append(row)
        else:
            # liquidity nudges ties toward tighter, deeper contracts
            liq = 1.0 - min(0.15, (spread_pct or 0.6) / 100 * 5)
            row["score"] = round(row["ev_per_risk"] * liq if row["ev_per_risk"] > 0 else row["ev_per_risk"] / liq, 4)
            out.append(row)
    out.sort(key=lambda r: (r["score"], r["rr"]), reverse=True)
    return out, rejected


class StrikeSelector:
    name = "strike_selector"
    role = "Picks the option with best payoff per ₹ risk (IV-aware Black-Scholes repricing)"

    def __init__(self, api, settings):
        self.api = api
        self.settings = settings
        self.last = {}  # symbol -> last selection (for dashboard)

    def _years_to_expiry(self, expiry_str, exchange):
        close = dtime(23, 30) if exchange == "MCX" else dtime(15, 30)
        exp = datetime.combine(pd.to_datetime(expiry_str, format="%d%b%Y").date(), close)
        return max((exp - clock.now()).total_seconds(), 60) / YEAR

    def _cfg(self, capital=None):
        S = self.settings
        cap = float(capital or S.get("capital"))
        return dict(win_rate=S.get("assumed_win_rate") / 100.0, min_delta=S.get("min_delta"),
                    max_delta=S.get("max_delta"), min_premium=S.get("min_premium"), max_premium=S.get("max_premium"),
                    max_spread_pct=S.get("max_spread_pct"), min_oi=S.get("min_oi"),
                    risk_budget=cap * S.get("risk_per_trade_pct") / 100.0,
                    cap_budget=cap * S.get("max_capital_per_trade_pct") / 100.0,
                    one_lot_risk_cap=cap * S.get("one_lot_max_risk_pct") / 100.0, max_lots=S.get("max_lots"))

    def select(self, symbol, direction, signal=None, capital=None):
        S = self.settings
        symbol = symbol.upper()
        kind = "CE" if direction == "BUY_CE" else "PE"
        spot = self.api.get_ltp(symbol, "NSE")
        if not spot:
            return dict(ok=False, reason="Spot price unavailable")
        sig = signal or {}
        sl_spot, tgt_spot = sig.get("sl_spot"), sig.get("target_spot")
        if not sl_spot or not tgt_spot:  # manual trade: assume a 0.4% stop and RR target
            r = spot * 0.004
            sl_spot = spot - r if kind == "CE" else spot + r
            tgt_spot = spot + S.get("reward_risk") * r * (1 if kind == "CE" else -1)
        width = int(S.get("strike_scan_width"))
        chain = [c for c in self.api.get_option_chain_contracts(symbol, spot, width) if c["option_type"] == kind]
        if not chain:
            return dict(ok=False, reason=f"No {kind} contracts for {symbol}")
        rolled = False
        if S.get("avoid_expiry_day_contract") and hasattr(self.api, "universe"):
            # 0-DTE: gamma/theta make SL & target almost random -> use the next expiry
            exp_d = pd.to_datetime(chain[0]["expiry"], format="%d%b%Y").date()
            if exp_d == clock.now().date():
                oex = chain[0].get("exchange")
                nxt = [e for e in self.api.universe.expiries(symbol, oex) if pd.Timestamp(e).date() > exp_d]
                if nxt:
                    ch2 = [c for c in self.api.get_option_chain_contracts(symbol, spot, width, expiry=nxt[0])
                           if c["option_type"] == kind]
                    if ch2:
                        chain, rolled = ch2, True
        exch = chain[0].get("exchange", "NFO")
        quotes = self.api.get_market_quotes(exch, [c["token"] for c in chain])
        rows = []
        for c in chain:
            q = quotes.get(str(c["token"])) or {}
            bid = ask = 0.0
            try:
                bid = float(q["depth"]["buy"][0]["price"])
                ask = float(q["depth"]["sell"][0]["price"])
            except Exception:
                pass
            rows.append(dict(token=c["token"], tradingsymbol=c["tradingsymbol"], strike=c["strike"], expiry=c["expiry"],
                             lot=c["lotsize"], tick_size=c.get("tick_size", 0.05), exchange=exch,
                             price=float(q.get("ltp") or 0), bid=bid, ask=ask,
                             oi=float(q.get("opnInterest") or 0) if q else None, volume=float(q.get("tradeVolume") or 0)))
        T = self._years_to_expiry(chain[0]["expiry"], exch)
        now = clock.now()
        sq = datetime.combine(now.date(), dtime(*map(int, (S.get("square_off_time") if exch != "MCX" else "23:00").split(":"))))
        hold = max(10.0, min(float(S.get("expected_hold_min")), (sq - now).total_seconds() / 60))
        cfg = self._cfg(capital)
        ref = self.api.resolve(symbol) if hasattr(self.api, "resolve") else None
        if (ref or {}).get("kind") in ("stock", "commodity"):
            # stock & MCX options: far less OI than NIFTY, and MCX premiums are quoted per unit (₹1000s)
            cfg["min_oi"] = (cfg.get("min_oi") or 0) * 0.1
            if exch == "MCX":
                cfg["max_premium"] = 1e9
                cfg["max_spread_pct"] = max(cfg["max_spread_pct"], 3.0)
        ranked, rejected = rank_strikes(direction, spot, float(sl_spot), float(tgt_spot), rows, T, hold, cfg)
        res = dict(ok=bool(ranked), symbol=symbol, direction=direction, spot=round(spot, 2), sl_spot=round(float(sl_spot), 2),
                   target_spot=round(float(tgt_spot), 2), hold_min=round(hold), days_to_expiry=round(T * 365, 2),
                   expiry=chain[0]["expiry"], rolled_from_expiry_day=rolled,
                   capital=float(capital or S.get("capital")),
                   best=ranked[0] if ranked else None, candidates=ranked[:8], rejected=rejected[:12],
                   reason=None if ranked else "No strike passed the filters: " + "; ".join(
                       sorted({r.get("why", "") for r in rejected})[:3]),
                   at=now.strftime("%H:%M:%S"))
        self.last[symbol] = res
        return res
