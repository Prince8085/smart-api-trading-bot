"""
Simulated market (same interface as SmartAPIWrapper).

Used when DATA_MODE=sim or when Angel One credentials are missing, so the whole
bot + dashboard can be tested 24x7 (nights, weekends) without risking money.
Generates realistic NIFTY/BANKNIFTY intraday paths (trend days, range days,
stop-hunts), option prices via Black-Scholes, and an OI chain.
The clock runs SIM_SPEED x faster than real time through a market session.
"""
import hashlib
import logging
import math
import os
import time
from datetime import datetime, timedelta, time as dtime

import numpy as np
import pandas as pd

from app.utils import clock

logger = logging.getLogger(__name__)

BASE = {"NIFTY": 25950.0, "BANKNIFTY": 59100.0, "FINNIFTY": 27400.0, "MIDCPNIFTY": 13600.0}
STEP = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25}
LOT = {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60, "MIDCPNIFTY": 120}
VOL = {"NIFTY": 0.13, "BANKNIFTY": 0.16, "FINNIFTY": 0.15, "MIDCPNIFTY": 0.19}
OPEN, CLOSE = dtime(9, 15), dtime(15, 30)


def _seed(*parts):
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(S, K, T, sigma, kind):
    T = max(T, 1e-5)
    d1 = (math.log(S / K) + 0.5 * sigma * sigma * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    if kind == "CE":
        return S * _ncdf(d1) - K * _ncdf(d2)
    return K * _ncdf(-d2) - S * _ncdf(-d1)


def _weekdays_back(day, n):
    out, d = [], day
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


class SimMarket:
    is_simulation = True

    def __init__(self, speed=None):
        self.speed = float(speed or os.environ.get("SIM_SPEED", 20))
        real_now = datetime.now()
        d = real_now.date()
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        self.session_day = d
        self.t0_real = time.time()
        self.t0_sim = datetime.combine(d, dtime(9, 20))
        clock.set_provider(self.now)
        self.session_token = "SIMULATION"
        self.user_name = "Simulation"
        self.last_error = None
        self._paths = {}
        self._orders = {}
        logger.info(f"SIM market started: {d} at {self.speed}x speed")

    # ---------------------------------------------------------------- clock
    def now(self):
        t = self.t0_sim + timedelta(seconds=(time.time() - self.t0_real) * self.speed)
        end = datetime.combine(self.session_day, dtime(15, 29))
        if t > end:  # loop the session so the demo never dies
            self.t0_real = time.time()
            nxt = self.session_day + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            self.session_day = nxt
            self.t0_sim = datetime.combine(nxt, dtime(9, 16))
            t = self.t0_sim
        return t

    def configured(self):
        return True

    def connected(self):
        return True

    def ensure_session(self):
        return True

    # ---------------------------------------------------------------- paths
    def _prev_close(self, sym, day):
        days = _weekdays_back(day, 60)
        px = BASE[sym]
        for dd in days[:-1]:
            rng = np.random.default_rng(_seed(sym, dd, "drift"))
            px *= math.exp(rng.normal(0, VOL[sym] / math.sqrt(252)))
        return px

    def _day_path(self, sym, day):
        key = (sym, day)
        if key in self._paths:
            return self._paths[key]
        rng = np.random.default_rng(_seed(sym, day))
        prev = self._prev_close(sym, day)
        n = 375  # minutes 09:15 -> 15:30
        daily_sigma = VOL[sym] / math.sqrt(252) * rng.uniform(0.5, 1.1)
        kind = rng.choice(["trend_up", "trend_down", "range", "reversal"], p=[0.3, 0.3, 0.25, 0.15])
        u = np.linspace(0, 1, n)
        intraday = 0.6 + 1.6 * (u - 0.5) ** 2 * 4  # U-shaped volatility
        sig = daily_sigma / math.sqrt(n) * intraday
        drift = np.zeros(n)
        tot = daily_sigma * rng.uniform(0.6, 1.4)
        if kind == "trend_up":
            drift[:] = tot / n
        elif kind == "trend_down":
            drift[:] = -tot / n
        elif kind == "reversal":
            k = rng.integers(90, 200)
            sgn = rng.choice([-1, 1])
            drift[:k] = sgn * tot / k
            drift[k:] = -sgn * 1.4 * tot / (n - k)
        rets = drift + rng.standard_t(5, n) * sig * 0.55
        # mean reversion on range days
        gap = rng.normal(0, daily_sigma * 0.35)
        lvl = np.empty(n)
        x = math.log(prev) + gap
        anchor = x
        for i in range(n):
            if kind == "range":
                rets[i] += -(x - anchor) * 0.02
            x += rets[i]
            lvl[i] = x
        px = np.exp(lvl)
        # inject 2-3 stop-hunts: spike through recent extreme then snap back
        for _ in range(rng.integers(1, 4)):
            j = int(rng.integers(40, n - 20))
            w = px[max(0, j - 30):j]
            if rng.random() < 0.5:
                tgt = w.min() * (1 - rng.uniform(0.0004, 0.0012))
                px[j:j + 3] = np.minimum(px[j:j + 3], tgt)
            else:
                tgt = w.max() * (1 + rng.uniform(0.0004, 0.0012))
                px[j:j + 3] = np.maximum(px[j:j + 3], tgt)
        idx = pd.date_range(datetime.combine(day, OPEN), periods=n, freq="1min")
        noise = np.abs(rng.normal(0, sig.mean() * px * 0.18, n))
        df = pd.DataFrame({"close": px}, index=idx)
        df["open"] = df["close"].shift(1).fillna(prev * math.exp(gap))
        df["high"] = np.maximum(df["open"], df["close"]) + noise
        df["low"] = np.minimum(df["open"], df["close"]) - noise
        df["volume"] = 0.0
        self._paths[key] = df
        return df

    def _minute_bars(self, sym, upto):
        day = upto.date()
        days = _weekdays_back(day, 1) if day.weekday() < 5 else []
        df = self._day_path(sym, day) if days else pd.DataFrame()
        return df[df.index + pd.Timedelta(minutes=1) <= upto]

    def spot(self, sym, at=None):
        at = at or self.now()
        df = self._day_path(sym, at.date())
        m = df[df.index <= at]
        if m.empty:
            return float(df["open"].iloc[0])
        last = m.iloc[-1]
        frac = (at - m.index[-1]).total_seconds() / 60.0
        return float(last["open"] + (last["close"] - last["open"]) * min(1.0, frac))

    # ---------------------------------------------------------------- interface: data
    def get_historical_data(self, symbol, exchange="NSE", interval="FIVE_MINUTE", days=5):
        symbol = symbol.upper()
        if symbol not in BASE:
            return pd.DataFrame()
        now = self.now()
        mins = {"ONE_MINUTE": 1, "THREE_MINUTE": 3, "FIVE_MINUTE": 5, "TEN_MINUTE": 10,
                "FIFTEEN_MINUTE": 15, "THIRTY_MINUTE": 30, "ONE_HOUR": 60}.get(interval, 5)
        frames = []
        for d in _weekdays_back(now.date(), max(1, int(days * 5 / 7) + 1)):
            p = self._day_path(symbol, d)
            if d == now.date():
                p = p[p.index + pd.Timedelta(minutes=1) <= now]
            if p.empty:
                continue
            agg = p.resample(f"{mins}min", origin="start_day", offset="15min").agg(
                {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
            if d == now.date():  # only closed bars
                agg = agg[agg.index + pd.Timedelta(minutes=mins) <= now]
            frames.append(agg)
        return pd.concat(frames) if frames else pd.DataFrame()

    def _expiry(self, sym, day=None):
        day = day or self.now().date()
        wd = 1 if sym == "NIFTY" else 1  # Tuesday expiries
        d = day
        while d.weekday() != wd:
            d += timedelta(days=1)
        if sym != "NIFTY":  # monthly: last Tuesday
            nxt = d
            while (nxt + timedelta(days=7)).month == d.month:
                nxt += timedelta(days=7)
            d = nxt
        return d

    def nearest_expiry(self, symbol):
        return pd.Timestamp(self._expiry(symbol.upper()))

    def is_expiry_day(self, symbol):
        return self._expiry(symbol.upper()) == self.now().date()

    def lot_size(self, symbol):
        return LOT.get(symbol.upper())

    def get_token(self, symbol, exchange="NSE"):
        return f"SIM-{symbol.upper()}", 1, symbol.upper()

    def _contract(self, sym, strike, ot, expiry=None):
        ex = expiry or self._expiry(sym)
        ts = f"{sym}{ex.strftime('%d%b%y').upper()}{int(strike)}{ot}"
        return dict(token=f"SIMOPT|{sym}|{int(strike)}|{ot}|{ex.isoformat()}", tradingsymbol=ts, strike=float(strike),
                    option_type=ot, lotsize=LOT[sym], expiry=ex.strftime("%d%b%Y").upper(), tick_size=0.05, exchange="NFO")

    def get_option_chain_contracts(self, symbol, atm, n, step=None, expiry=None):
        sym = symbol.upper()
        if sym not in STEP:
            return []
        step = STEP[sym]
        atm = round(float(atm) / step) * step
        return [self._contract(sym, atm + k * step, ot) for k in range(-n, n + 1) for ot in ("CE", "PE")]

    def get_option_contract(self, symbol, strike, option_type, expiry=None):
        sym = symbol.upper()
        return self._contract(sym, round(float(strike) / STEP[sym]) * STEP[sym], option_type.upper())

    # same helper surface as SmartAPIWrapper
    def resolve(self, name):
        sym = str(name).upper()
        if sym not in BASE:
            return None
        return dict(name=sym, kind="index", exchange="NSE", token=f"SIM-{sym}", symbol=sym, options_exchange="NFO",
                    lot=LOT[sym], has_options=True)

    def price_ref(self, name):
        return "NSE", f"SIM-{str(name).upper()}"

    def strike_step(self, symbol):
        return STEP.get(symbol.upper())

    def _opt_price(self, token, at=None):
        _, sym, k, ot, ex = token.split("|")
        at = at or self.now()
        S = self.spot(sym, at)
        exp_dt = datetime.combine(datetime.fromisoformat(ex).date(), dtime(15, 30))
        T = max((exp_dt - at).total_seconds(), 60) / (365 * 24 * 3600)
        iv = VOL[sym] * (1.05 + 0.15 * abs(math.log(float(k) / S)) * 20)
        return max(0.05, round(bs_price(S, float(k), T, iv, ot) * 20) / 20)

    def get_market_quotes(self, exchange, tokens, mode="FULL"):
        out = {}
        now = self.now()
        for t in tokens:
            t = str(t)
            if t.startswith("SIM-"):
                ltp = self.spot(t[4:])
                out[t] = {"symbolToken": t, "ltp": round(ltp, 2), "opnInterest": 0, "tradeVolume": 0}
                continue
            if not t.startswith("SIMOPT|"):
                continue
            _, sym, k, ot, ex = t.split("|")
            ltp = self._opt_price(t)
            S = self.spot(sym)
            dist = (float(k) - S) / (STEP[sym] * 4)
            rng = np.random.default_rng(_seed(t, now.date()))
            day_move = (S / self._prev_close(sym, now.date()) - 1) * 100
            base_oi = 4e6 * math.exp(-dist * dist) * rng.uniform(0.7, 1.3)
            if ot == "CE":
                oi = base_oi * (1.4 if float(k) > S else 0.6) * (1 - 0.15 * day_move)
            else:
                oi = base_oi * (1.4 if float(k) < S else 0.6) * (1 + 0.15 * day_move)
            spread = max(0.05, round(ltp * 0.004 * 20) / 20)
            out[t] = {"symbolToken": t, "ltp": ltp, "opnInterest": int(max(oi, 0)) + 60000, "tradeVolume": int(oi * 3),
                      "depth": {"buy": [{"price": round(ltp - spread / 2, 2)}], "sell": [{"price": round(ltp + spread / 2, 2)}]}}
        return out

    def get_ltp(self, symbol, exchange="NSE", token=None, max_age=2.0):
        if token and str(token).startswith("SIMOPT|"):
            return self._opt_price(str(token))
        return round(self.spot(symbol.upper()), 2)

    def get_quote(self, exchange, token):
        return self.get_market_quotes(exchange, [token]).get(str(token))

    def get_scrip_master(self, force=False):
        return pd.DataFrame()

    # ---------------------------------------------------------------- interface: orders (instant fills)
    def place_order(self, tradingsymbol, token, side, quantity, exchange="NFO", product="INTRADAY",
                    order_type="LIMIT", price=None, slippage_pct=1.0):
        ltp = self.get_ltp(tradingsymbol, exchange, token=token)
        fill = ltp * (1.002 if side.upper() == "BUY" else 0.998)
        oid = f"SIM{int(time.time() * 1000) % 10 ** 9}"
        self._orders[oid] = {"status": "complete", "avg_price": round(fill, 2), "filled_qty": int(quantity)}
        return {"status": "SUCCESS", "order_id": oid, "price": round(fill, 2)}

    def order_status(self, order_id):
        return self._orders.get(order_id, {"status": "unknown", "avg_price": 0, "filled_qty": 0})

    def cancel_order(self, order_id):
        return True

    def get_positions(self):
        return []

    def get_funds(self):
        return {"available_cash": 0.0, "net": 0.0}
