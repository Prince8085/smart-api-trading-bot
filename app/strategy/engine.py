"""
StrategyEngine — the brain of the bot.

Design rules (why this is sharper than the old version):
  * Uses ONLY closed candles. Nothing repaints, so live == backtest.
  * 15-min trend is built from completed 15-min bars only (no look-ahead).
  * A trade needs (1) a real entry SETUP and (2) enough CONFLUENCE score.
    Every point of the score is explained in plain words for the dashboard.
  * Stop-loss comes from market structure (the sweep / breakout candle),
    so position size can be calculated from actual risk.

Setups:
  smc_sweep  : liquidity grab below/above a fresh pool (PDH/PDL, IB, swing,
               equal highs/lows) + reclaim + displacement confirmation.
  vwap_trend : trend pullback into EMA21/VWAP and continuation candle.
  orb        : opening-range (09:15-09:30) breakout with body strength.
"""
import logging
from datetime import time as dtime

import numpy as np
import pandas as pd

from app.utils import indicators as ind

logger = logging.getLogger(__name__)

DELTA_BY_STRIKE = {"ITM2": 0.70, "ITM1": 0.60, "ATM": 0.50, "OTM1": 0.40, "OTM2": 0.30}
PIVOT_LEFT = 5
PIVOT_RIGHT = 3


def _t(s):
    hh, mm = s.split(":")
    return dtime(int(hh), int(mm))


class StrategyEngine:
    def __init__(self, settings):
        self.settings = settings

    # ==================================================================
    # 1) PREPARE — compute all causal features once for a candle frame
    # ==================================================================
    def prepare(self, df, bar_minutes=5):
        if df is None or len(df) < 40:
            return None
        d = df[["open", "high", "low", "close"] + (["volume"] if "volume" in df.columns else [])].copy()
        if "volume" not in d.columns:
            d["volume"] = 0.0
        d = d[~d.index.duplicated(keep="last")].sort_index()

        d["ema9"] = ind.ema(d["close"], 9)
        d["ema21"] = ind.ema(d["close"], 21)
        d["vwap"] = ind.session_vwap(d)
        d["rsi"] = ind.rsi(d["close"], 14)
        _, _, d["macd_hist"] = ind.macd(d["close"])
        d["adx"], d["pdi"], d["mdi"] = ind.adx(d, 14)
        d["atr"] = ind.atr(d, 14)
        _, d["st_dir"] = ind.supertrend(d, 10, 3.0)
        d["date"] = d.index.date
        d["tod"] = d.index.time

        # ---- 15-min trend from COMPLETED 15m bars only ----
        h = ind.resample_ohlc(d[["open", "high", "low", "close", "volume"]], "15min")
        h["ema20"] = ind.ema(h["close"], 20)
        h["ema20_slope"] = h["ema20"].diff(2)
        h_close_time = h.index + pd.Timedelta(minutes=15)
        bar_close_time = d.index + pd.Timedelta(minutes=bar_minutes)
        pos = np.searchsorted(h_close_time.values, bar_close_time.values, side="right") - 1
        bias = np.array(["NEUTRAL"] * len(d), dtype=object)
        hc, he, hs = h["close"].values, h["ema20"].values, h["ema20_slope"].values
        for k, p in enumerate(pos):
            if p >= 20:
                if hc[p] > he[p] and hs[p] > 0:
                    bias[k] = "BULLISH"
                elif hc[p] < he[p] and hs[p] < 0:
                    bias[k] = "BEARISH"
        d["htf_bias"] = bias

        # ---- confirmed pivots (known PIVOT_RIGHT bars after they print) ----
        hi, lo = d["high"].values, d["low"].values
        n = len(d)
        piv_hi = np.full(n, np.nan)  # value stored at CONFIRMATION index
        piv_lo = np.full(n, np.nan)
        for j in range(PIVOT_LEFT, n - PIVOT_RIGHT):
            w_hi = hi[j - PIVOT_LEFT: j + PIVOT_RIGHT + 1]
            w_lo = lo[j - PIVOT_LEFT: j + PIVOT_RIGHT + 1]
            if hi[j] == w_hi.max():
                piv_hi[j + PIVOT_RIGHT] = hi[j]
            if lo[j] == w_lo.min():
                piv_lo[j + PIVOT_RIGHT] = lo[j]
        d["piv_hi_conf"] = piv_hi
        d["piv_lo_conf"] = piv_lo

        # ---- previous-day high/low, opening range, initial balance ----
        days = sorted(set(d["date"]))
        day_hi = d.groupby("date")["high"].max()
        day_lo = d.groupby("date")["low"].min()
        prev_map_hi, prev_map_lo = {}, {}
        for a, b in zip(days[:-1], days[1:]):
            prev_map_hi[b] = day_hi[a]
            prev_map_lo[b] = day_lo[a]
        d["pdh"] = d["date"].map(prev_map_hi)
        d["pdl"] = d["date"].map(prev_map_lo)

        or_mask = d["tod"] < dtime(9, 30)
        ib_mask = d["tod"] < dtime(10, 15)
        orh = d["high"].where(or_mask).groupby(d["date"]).transform("max")
        orl = d["low"].where(or_mask).groupby(d["date"]).transform("min")
        ibh = d["high"].where(ib_mask).groupby(d["date"]).transform("max")
        ibl = d["low"].where(ib_mask).groupby(d["date"]).transform("min")
        # only known after the window closes
        d["orh"] = orh.where(d["tod"] >= dtime(9, 30))
        d["orl"] = orl.where(d["tod"] >= dtime(9, 30))
        d["ibh"] = ibh.where(d["tod"] >= dtime(10, 15))
        d["ibl"] = ibl.where(d["tod"] >= dtime(10, 15))

        # ---- noise area (Zarattini, Aziz & Barbon 2024, "Beat the Market") ----
        # sigma(t) = mean over the previous 14 days of |close(t)/day_open - 1| at the same time of day.
        d["day_open"] = d.groupby("date")["open"].transform("first")
        day_close = d.groupby("date")["close"].last()
        prev_close = {b: day_close[a] for a, b in zip(days[:-1], days[1:])}
        d["prev_close"] = d["date"].map(prev_close)
        move = (d["close"] / d["day_open"] - 1).abs()
        grid = move.groupby([d["date"], d["tod"]]).first().unstack()
        sigma = grid.rolling(14, min_periods=10).mean().shift(1)  # strictly previous days
        key = pd.MultiIndex.from_arrays([d["date"], d["tod"]])
        d["noise_sigma"] = sigma.stack().reindex(key).values
        base_hi = np.maximum(d["day_open"], d["prev_close"].fillna(d["day_open"]))
        base_lo = np.minimum(d["day_open"], d["prev_close"].fillna(d["day_open"]))
        d["noise_ub"] = base_hi * (1 + d["noise_sigma"])
        d["noise_lb"] = base_lo * (1 - d["noise_sigma"])
        d.attrs["bar_minutes"] = bar_minutes
        return d

    # ==================================================================
    # 2) Liquidity pools visible at bar i (fresh = not yet taken)
    # ==================================================================
    def liquidity_pools(self, d, i, lookback_bars=150):
        start = max(0, i - lookback_bars)
        ph = d["piv_hi_conf"].values
        pl = d["piv_lo_conf"].values
        H = d["high"].values
        L = d["low"].values
        pools_hi, pools_lo = [], []
        for idx in range(start, i):
            if ph[idx] == ph[idx]:
                pools_hi.append(["Swing high", float(ph[idx]), idx - PIVOT_RIGHT, 0.65])
            if pl[idx] == pl[idx]:
                pools_lo.append(["Swing low", float(pl[idx]), idx - PIVOT_RIGHT, 0.65])

        row = d.iloc[i]
        dates = d["date"].values
        today = dates[i]
        first_today = int(np.argmax(dates == today))
        if not pd.isna(row["pdh"]):
            pools_hi.append(["Prev-day high", float(row["pdh"]), first_today, 1.0])
            pools_lo.append(["Prev-day low", float(row["pdl"]), first_today, 1.0])
        if not pd.isna(row["ibh"]):
            ib_end = first_today + int(((dates == today) & (d["tod"].values < dtime(10, 15))).sum())
            pools_hi.append(["IB high", float(row["ibh"]), ib_end, 0.85])
            pools_lo.append(["IB low", float(row["ibl"]), ib_end, 0.85])

        atr_v = float(d["atr"].values[i - 1]) if i > 0 else 0.0
        tol = 0.15 * atr_v

        def fresh(kind, level, formed_at):
            a = max(formed_at + 1, 0)
            b = i - 3  # leave last 3 bars so the sweep itself can be detected
            if b <= a:
                return True
            return (H[a:b].max() <= level) if kind == "hi" else (L[a:b].min() >= level)

        def equal_bonus(pools):
            for p in pools:
                if "Swing" in p[0] and any(q is not p and abs(q[1] - p[1]) <= tol for q in pools):
                    p[0], p[3] = "Equal highs/lows", min(1.0, p[3] + 0.2)
            return pools

        pools_hi = [tuple(p) for p in equal_bonus(pools_hi) if fresh("hi", p[1], p[2])]
        pools_lo = [tuple(p) for p in equal_bonus(pools_lo) if fresh("lo", p[1], p[2])]
        return pools_hi, pools_lo

    # ==================================================================
    # 3) SETUPS
    # ==================================================================
    def setup_smc_sweep(self, d, i):
        atr_v = float(d["atr"].iloc[i])
        if atr_v <= 0:
            return None
        pools_hi, pools_lo = self.liquidity_pools(d, i)
        best = None
        for s in range(max(1, i - 2), i + 1):  # sweep candle within last 3 closed bars
            o, h, l, c = (float(d[k].iloc[s]) for k in ("open", "high", "low", "close"))
            rng = max(h - l, 1e-9)
            # bullish: wick below pool, close back above
            for name, lvl, _, q in pools_lo:
                if l < lvl and c > lvl and (min(o, c) - l) / rng >= 0.35:
                    conf_ok, disp = self._confirm(d, s, i, "UP")
                    if not conf_ok:
                        continue
                    strength = min(1.0, 0.45 * q + 0.25 * min(1, (min(o, c) - l) / rng / 0.6) + 0.30 * disp)
                    cand = dict(direction="BUY_CE", setup="smc_sweep",
                                name=f"Sell-side liquidity sweep of {name} {lvl:.1f}",
                                strength=strength, sl_spot=min(l, float(d["low"].iloc[s:i + 1].min())) - 0.1 * atr_v,
                                level=lvl)
                    if best is None or cand["strength"] > best["strength"]:
                        best = cand
            for name, lvl, _, q in pools_hi:
                if h > lvl and c < lvl and (h - max(o, c)) / rng >= 0.35:
                    conf_ok, disp = self._confirm(d, s, i, "DOWN")
                    if not conf_ok:
                        continue
                    strength = min(1.0, 0.45 * q + 0.25 * min(1, (h - max(o, c)) / rng / 0.6) + 0.30 * disp)
                    cand = dict(direction="BUY_PE", setup="smc_sweep",
                                name=f"Buy-side liquidity sweep of {name} {lvl:.1f}",
                                strength=strength, sl_spot=max(h, float(d["high"].iloc[s:i + 1].max())) + 0.1 * atr_v,
                                level=lvl)
                    if best is None or cand["strength"] > best["strength"]:
                        best = cand
        return best

    def _confirm(self, d, s, i, way):
        """Confirmation: displacement candle closing beyond the sweep candle (or strong rejection on the same bar)."""
        atr_v = float(d["atr"].iloc[i]) or 1e-9
        o, c = float(d["open"].iloc[i]), float(d["close"].iloc[i])
        body = abs(c - o)
        disp = min(1.0, body / atr_v)
        if s == i:
            # same-bar: needs a strong close in the right direction
            h, l = float(d["high"].iloc[i]), float(d["low"].iloc[i])
            rng = max(h - l, 1e-9)
            if way == "UP":
                return (c > o and (c - l) / rng >= 0.65), disp * 0.8
            return (c < o and (h - c) / rng >= 0.65), disp * 0.8
        if way == "UP":
            return (c > o and c > float(d["high"].iloc[s])), disp
        return (c < o and c < float(d["low"].iloc[s])), disp

    def setup_vwap_trend(self, d, i):
        r, p = d.iloc[i], d.iloc[i - 1]
        atr_v = float(r["atr"])
        if atr_v <= 0 or i < 4:
            return None
        recent_lows = d["low"].iloc[i - 3:i + 1]
        recent_highs = d["high"].iloc[i - 3:i + 1]
        # Bullish continuation
        if r["ema9"] > r["ema21"] and r["close"] > r["vwap"] and r["htf_bias"] == "BULLISH":
            zone = max(r["ema21"], r["vwap"])
            touched = float(recent_lows.min()) <= zone + 0.25 * atr_v
            resume = r["close"] > r["open"] and r["close"] > r["ema9"] and r["close"] > p["high"]
            if touched and resume:
                strength = min(1.0, 0.5 + 0.5 * min(1, abs(r["close"] - r["open"]) / atr_v))
                return dict(direction="BUY_CE", setup="vwap_trend", name="Trend pullback to EMA21/VWAP + continuation",
                            strength=strength, sl_spot=float(recent_lows.min()) - 0.15 * atr_v, level=float(zone))
        if r["ema9"] < r["ema21"] and r["close"] < r["vwap"] and r["htf_bias"] == "BEARISH":
            zone = min(r["ema21"], r["vwap"])
            touched = float(recent_highs.max()) >= zone - 0.25 * atr_v
            resume = r["close"] < r["open"] and r["close"] < r["ema9"] and r["close"] < p["low"]
            if touched and resume:
                strength = min(1.0, 0.5 + 0.5 * min(1, abs(r["close"] - r["open"]) / atr_v))
                return dict(direction="BUY_PE", setup="vwap_trend", name="Trend pullback to EMA21/VWAP + continuation",
                            strength=strength, sl_spot=float(recent_highs.max()) + 0.15 * atr_v, level=float(zone))
        return None

    def setup_orb(self, d, i):
        r, p = d.iloc[i], d.iloc[i - 1]
        if pd.isna(r["orh"]) or r["tod"] > dtime(11, 30):
            return None
        atr_v = float(r["atr"])
        width = float(r["orh"] - r["orl"])
        if atr_v <= 0 or width <= 0 or width > 4.0 * atr_v:  # too-wide opening range = poor R:R
            return None
        today = d["date"] == r["date"]
        before = d.iloc[:i][today.iloc[:i].values & (d["tod"].iloc[:i] >= dtime(9, 30)).values]
        body = abs(r["close"] - r["open"])
        if r["close"] > r["orh"] and p["close"] <= r["orh"] and r["close"] > r["open"] and body >= 0.5 * atr_v:
            if len(before) and (before["close"] > r["orh"]).any():
                return None  # only first breakout
            return dict(direction="BUY_CE", setup="orb", name=f"Opening-range breakout above {r['orh']:.1f}",
                        strength=min(1.0, 0.5 + 0.5 * body / atr_v),
                        sl_spot=max(float(r["low"]), float(r["orh"] - 0.5 * width)) - 0.1 * atr_v, level=float(r["orh"]))
        if r["close"] < r["orl"] and p["close"] >= r["orl"] and r["close"] < r["open"] and body >= 0.5 * atr_v:
            if len(before) and (before["close"] < r["orl"]).any():
                return None
            return dict(direction="BUY_PE", setup="orb", name=f"Opening-range breakdown below {r['orl']:.1f}",
                        strength=min(1.0, 0.5 + 0.5 * body / atr_v),
                        sl_spot=min(float(r["high"]), float(r["orl"] + 0.5 * width)) + 0.1 * atr_v, level=float(r["orl"]))
        return None

    def setup_noise_breakout(self, d, i):
        """
        Intraday momentum: price leaves the 'noise area' (avg move of last 14 days at this time of day).
        Checked only on bars closing at HH:00 / HH:30 (as in the paper) to avoid noise.
        Stop = max(upper boundary, VWAP) for longs (min(lower, VWAP) for shorts).
        """
        r = d.iloc[i]
        ub, lb, atr_v = r.get("noise_ub"), r.get("noise_lb"), float(r["atr"])
        if ub != ub or lb != lb or atr_v <= 0:
            return None
        bar_end = pd.Timestamp(d.index[i]) + pd.Timedelta(minutes=d.attrs.get("bar_minutes", 5))
        if bar_end.minute not in (0, 30) or bar_end.time() < dtime(10, 0):
            return None
        c = float(r["close"])
        vw = float(r["vwap"])
        if c > max(ub, vw):
            stop = max(ub, vw) - 0.25 * atr_v
            return dict(direction="BUY_CE", setup="noise_breakout", name=f"Momentum: broke above noise area {ub:.1f}",
                        strength=min(1.0, 0.55 + 0.45 * (c - ub) / atr_v), sl_spot=stop, level=float(ub))
        if c < min(lb, vw):
            stop = min(lb, vw) + 0.25 * atr_v
            return dict(direction="BUY_PE", setup="noise_breakout", name=f"Momentum: broke below noise area {lb:.1f}",
                        strength=min(1.0, 0.55 + 0.45 * (lb - c) / atr_v), sl_spot=stop, level=float(lb))
        return None

    # ==================================================================
    # 4) EVALUATE bar i  ->  decision + full explanation
    # ==================================================================
    def evaluate(self, d, i=None, option_ctx=None, is_expiry_day=False, extra_blocks=None, exchange="NSE"):
        S = self.settings
        if d is None:
            return self._hold("Not enough candle data")
        if i is None:
            i = len(d) - 1
        if i < 30:
            return self._hold("Warming up (need 30+ candles)")
        r = d.iloc[i]
        price = float(r["close"])
        atr_v = float(r["atr"])
        bar_end = (pd.Timestamp(d.index[i]) + pd.Timedelta(minutes=d.attrs.get("bar_minutes", 5))).time()

        # ---------- find setups ----------
        enabled = S.get("strategies_enabled") or []
        candidates = []
        if "smc_sweep" in enabled:
            c = self.setup_smc_sweep(d, i)
            if c:
                candidates.append(c)
        if "vwap_trend" in enabled:
            c = self.setup_vwap_trend(d, i)
            if c:
                candidates.append(c)
        if "orb" in enabled:
            c = self.setup_orb(d, i)
            if c:
                candidates.append(c)
        if "noise_breakout" in enabled:
            c = self.setup_noise_breakout(d, i)
            if c:
                candidates.append(c)

        base = dict(price=price, atr=atr_v, htf_bias=r["htf_bias"], adx=float(r["adx"]), rsi=float(r["rsi"]),
                    vwap=float(r["vwap"]), time=str(d.index[i]))
        if not candidates:
            out = self._hold("No entry setup on the last closed candle", **base)
            out["checks"] = self._context_checks(r)
            return out

        results = [self._score(d, i, c, option_ctx) for c in candidates]
        best = max(results, key=lambda x: x["score"])

        # ---------- hard filters ----------
        blocks = list(extra_blocks or [])
        if exchange == "MCX":  # commodities trade 09:00–23:30
            es, ee, start_s, end_s = dtime(9, 15), dtime(22, 45), "09:15", "22:45"
        else:
            es, ee, start_s, end_s = _t(S.get("entry_start")), _t(S.get("entry_end")), S.get("entry_start"), S.get("entry_end")
        if bar_end < es:
            blocks.append(f"Before first entry time {start_s}")
        if bar_end > ee:
            blocks.append(f"After last entry time {end_s}")
        if exchange != "MCX" and S.get("skip_lunch") and dtime(12, 0) <= bar_end <= dtime(13, 15):
            blocks.append("Lunch-time chop window (12:00-13:15)")
        min_score = S.get("min_score")
        if is_expiry_day:
            mode = S.get("expiry_day_mode")
            if mode == "skip":
                blocks.append("Expiry day — trading disabled in settings")
            elif mode == "careful":
                min_score = min(100, min_score + 10)
                if bar_end > dtime(14, 0):
                    blocks.append("Expiry day after 14:00 — gamma risk")
        if float(r["adx"]) < S.get("min_adx") and best["setup"] not in ("smc_sweep", "noise_breakout"):
            blocks.append(f"ADX {r['adx']:.1f} < {S.get('min_adx')} (sideways market)")
        if price and atr_v / price * 100 < S.get("min_atr_pct"):
            blocks.append(f"Volatility too low (ATR {atr_v / price * 100:.3f}% < {S.get('min_atr_pct')}%)")
        if S.get("block_against_htf"):
            if (best["direction"] == "BUY_CE" and r["htf_bias"] == "BEARISH") or \
               (best["direction"] == "BUY_PE" and r["htf_bias"] == "BULLISH"):
                blocks.append(f"Against 15-min trend ({r['htf_bias']})")
        if best["risk_spot"] <= 0 or best["risk_spot"] > 3.0 * atr_v:
            blocks.append(f"Stop too wide ({best['risk_spot']:.1f} pts > 3×ATR) — bad R:R")
        if best["score"] < min_score:
            blocks.append(f"Score {best['score']} < required {min_score}")

        best.update(base)
        best["min_score"] = min_score
        best["blocked_by"] = blocks
        best["signal"] = best["direction"] if not blocks else "HOLD"
        best["candidate_direction"] = best["direction"]
        best["all_setups"] = [dict(setup=x["setup"], direction=x["direction"], score=x["score"], name=x["name"]) for x in results]
        verdict = "TRADE" if not blocks else "WAIT"
        best["summary"] = (f"{verdict}: {best['direction']} via {best['name']} | score {best['score']}/{min_score}"
                           + (f" | blocked: {blocks[0]}" if blocks else ""))
        return best

    # ------------------------------------------------------------------
    def _score(self, d, i, c, option_ctx):
        S = self.settings
        r = d.iloc[i]
        bull = c["direction"] == "BUY_CE"
        checks = []
        W = dict(setup=S.get("w_setup"), htf=S.get("w_htf"), vwap=S.get("w_vwap"),
                 mom=S.get("w_momentum"), opt=S.get("w_options"), reg=S.get("w_regime"))
        total_w = max(1, sum(W.values()))
        pts = 0.0

        # setup quality
        p = W["setup"] * c["strength"]
        pts += p
        checks.append(dict(name="Entry setup", ok=True, pts=round(p, 1), max=W["setup"],
                           detail=f"{c['name']} (quality {c['strength'] * 100:.0f}%)"))

        # HTF
        want = "BULLISH" if bull else "BEARISH"
        if r["htf_bias"] == want:
            p, ok, det = W["htf"], True, f"15-min trend {r['htf_bias']} — same direction"
        elif r["htf_bias"] == "NEUTRAL":
            p, ok, det = W["htf"] * 0.4, None, "15-min trend neutral"
        else:
            p, ok, det = 0, False, f"15-min trend {r['htf_bias']} — against trade"
        pts += p
        checks.append(dict(name="15-min trend", ok=ok, pts=round(p, 1), max=W["htf"], detail=det))

        # VWAP
        above = r["close"] > r["vwap"]
        ok = above if bull else not above
        if c["setup"] == "smc_sweep" and not ok:
            p = W["vwap"] * 0.3  # reversal setups often start on the wrong side of VWAP
        else:
            p = W["vwap"] if ok else 0
        pts += p
        checks.append(dict(name="VWAP side", ok=ok, pts=round(p, 1), max=W["vwap"],
                           detail=f"Price {r['close']:.1f} {'above' if above else 'below'} VWAP {r['vwap']:.1f}"))

        # momentum
        votes = [
            (r["ema9"] > r["ema21"]) == bull,
            (r["st_dir"] == 1) == bull,
            (r["macd_hist"] > 0) == bull,
            (r["rsi"] > 50) == bull,
        ]
        frac = sum(votes) / 4.0
        p = W["mom"] * frac
        pts += p
        checks.append(dict(name="Momentum", ok=frac >= 0.75 if frac != 0.5 else None, pts=round(p, 1), max=W["mom"],
                           detail=f"{sum(votes)}/4 agree (EMA9/21, Supertrend, MACD, RSI {r['rsi']:.0f})"))

        # options
        p, ok, det = self._option_points(c, option_ctx, W["opt"], float(r["close"]))
        pts += p
        checks.append(dict(name="Option chain", ok=ok, pts=round(p, 1), max=W["opt"], detail=det))

        # regime
        adx_v = float(r["adx"])
        adx_f = float(np.clip((adx_v - 12) / 18, 0, 1))
        p = W["reg"] * adx_f
        pts += p
        checks.append(dict(name="Trend strength", ok=adx_v >= S.get("min_adx"), pts=round(p, 1), max=W["reg"],
                           detail=f"ADX {adx_v:.1f}"))

        score = int(round(100 * pts / total_w))

        # room to target: nearest opposite pool / OI wall
        entry = float(r["close"])
        risk = abs(entry - c["sl_spot"])
        target_spot = entry + S.get("reward_risk") * risk * (1 if bull else -1)
        pools_hi, pools_lo = self.liquidity_pools(d, i)
        obstacles = [lvl for _, lvl, _, _ in (pools_hi if bull else pools_lo)
                     if (lvl > entry if bull else lvl < entry)]
        if option_ctx and option_ctx.get("available"):
            wall = option_ctx.get("resistance_strike") if bull else option_ctx.get("support_strike")
            if wall:
                obstacles.append(float(wall))
        room_note = "Clear path to target"
        if obstacles:
            nearest = min(obstacles) if bull else max(obstacles)
            room = abs(nearest - entry)
            if risk > 0 and room < 1.0 * risk:
                score -= 12
                room_note = f"Obstacle {nearest:.1f} only {room / risk:.1f}R away (−12)"
            else:
                room_note = f"Nearest obstacle {nearest:.1f} ({room / risk:.1f}R away)" if risk else room_note
        checks.append(dict(name="Room to target", ok="−" not in room_note, pts=0, max=0, detail=room_note))

        score = int(np.clip(score, 0, 100))
        return dict(direction=c["direction"], setup=c["setup"], name=c["name"], strength=c["strength"],
                    score=score, sl_spot=round(c["sl_spot"], 2), entry_spot=round(entry, 2),
                    risk_spot=round(risk, 2), target_spot=round(target_spot, 2), key_level=c.get("level"),
                    checks=checks)

    def _option_points(self, c, oc, w, spot):
        if not oc or not oc.get("available"):
            return w * 0.5, None, "Live OI not available — neutral points"
        bull = c["direction"] == "BUY_CE"
        pcr = oc.get("pcr") or 1.0
        f = 0.0
        notes = [f"PCR {pcr:.2f}"]
        if bull:
            f += 0.5 if pcr >= 1.0 else (0.25 if pcr >= 0.8 else 0)
        else:
            f += 0.5 if pcr <= 1.0 else (0.25 if pcr <= 1.2 else 0)
        sup, res = oc.get("support_strike"), oc.get("resistance_strike")
        if sup and res:
            notes.append(f"PE wall {sup:.0f} / CE wall {res:.0f}")
            span = max(res - sup, 1)
            posn = (spot - sup) / span  # 0 at support, 1 at resistance
            if bull:
                f += 0.5 if posn <= 0.5 else 0.2 if posn <= 0.8 else 0
            else:
                f += 0.5 if posn >= 0.5 else 0.2 if posn >= 0.2 else 0
        chg = oc.get("oi_change_bias")
        if chg:
            notes.append(f"OI build-up {chg}")
            if (chg == "BULLISH") == bull:
                f = min(1.0, f + 0.15)
        f = min(1.0, f)
        return w * f, f >= 0.6, ", ".join(notes)

    def _context_checks(self, r):
        return [
            dict(name="15-min trend", ok=None, pts=0, max=0, detail=str(r["htf_bias"])),
            dict(name="VWAP", ok=None, pts=0, max=0, detail=f"{'Above' if r['close'] > r['vwap'] else 'Below'} VWAP {r['vwap']:.1f}"),
            dict(name="ADX", ok=None, pts=0, max=0, detail=f"{r['adx']:.1f}"),
            dict(name="RSI", ok=None, pts=0, max=0, detail=f"{r['rsi']:.1f}"),
        ]

    @staticmethod
    def _hold(reason, **extra):
        out = dict(signal="HOLD", direction=None, setup=None, name=None, score=0, checks=[], blocked_by=[reason],
                   summary=f"WAIT: {reason}")
        out.update(extra)
        return out

    # ==================================================================
    # Helpers for execution layer
    # ==================================================================
    def premium_plan(self, signal, premium, strike_mode=None):
        """Translate spot SL/target into option premium SL/target using an approximate delta."""
        S = self.settings
        delta = DELTA_BY_STRIKE.get(strike_mode or S.get("strike_selection"), 0.5)
        cap = premium * S.get("sl_premium_pct") / 100.0
        if S.get("sl_mode") == "spot_structure" and signal.get("risk_spot"):
            prem_risk = min(signal["risk_spot"] * delta * 1.1, cap)  # 10% buffer for gamma/spread
            prem_risk = max(prem_risk, premium * 0.06)  # never absurdly tight
        else:
            prem_risk = cap
        sl = round(max(0.5, premium - prem_risk), 2)
        target = round(premium + S.get("reward_risk") * prem_risk, 2)
        return dict(delta=delta, premium_risk=round(prem_risk, 2), sl=sl, target=target)
