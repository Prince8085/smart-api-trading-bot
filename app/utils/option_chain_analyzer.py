"""
REAL option-chain analysis from Angel One live quotes (open interest).

The old version computed "PCR" by *counting contracts in the scrip master*,
which has nothing to do with the market — it always returned ~1.0.
This version pulls live OI / volume / LTP for ±N strikes of the nearest
expiry using SmartAPI getMarketData("FULL") and computes:
  * PCR (OI based), PCR (volume based)
  * Max Pain (real payoff computation)
  * Support = strike with max PE OI, Resistance = strike with max CE OI
  * OI change bias vs. the previous snapshot of this session
"""
import logging
import time

logger = logging.getLogger(__name__)

STEP = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25}


class OptionChainAnalyzer:
    def __init__(self, api_wrapper, strikes_each_side=10, cache_seconds=45):
        self.api = api_wrapper
        self.n = strikes_each_side
        self.cache_seconds = cache_seconds
        self._cache = {}
        self._prev_oi = {}

    def analyze(self, symbol="NIFTY", spot=None):
        symbol = symbol.upper()
        now = time.time()
        c = self._cache.get(symbol)
        if c and now - c[0] < self.cache_seconds:
            return c[1]
        res = self._analyze(symbol, spot)
        self._cache[symbol] = (now, res)
        return res

    def _analyze(self, symbol, spot):
        step = (self.api.strike_step(symbol) if hasattr(self.api, "strike_step") else None) or STEP.get(symbol, 50)
        try:
            spot = spot or self.api.get_ltp(symbol, exchange="NSE")
            if not spot:
                return self._na(symbol, "Spot price unavailable")
            atm = round(spot / step) * step
            chain = self.api.get_option_chain_contracts(symbol, atm, self.n, step)
            if not chain:
                return self._na(symbol, "No option contracts for this instrument", spot, atm)

            quotes = self.api.get_market_quotes(chain[0].get("exchange", "NFO"), [c["token"] for c in chain])
            if not quotes:
                return self._na(symbol, "Live OI quotes unavailable (login / market closed?)", spot, atm, chain[0]["expiry"])

            rows = {}
            for ctr in chain:
                q = quotes.get(ctr["token"])
                if not q:
                    continue
                k = ctr["strike"]
                rows.setdefault(k, {"strike": k})
                t = ctr["option_type"]
                rows[k][f"{t}_oi"] = float(q.get("opnInterest") or 0)
                rows[k][f"{t}_vol"] = float(q.get("tradeVolume") or 0)
                rows[k][f"{t}_ltp"] = float(q.get("ltp") or 0)
                rows[k][f"{t}_token"] = ctr["token"]
                rows[k][f"{t}_symbol"] = ctr["tradingsymbol"]
                depth = q.get("depth") or {}
                try:
                    bid = float(depth["buy"][0]["price"])
                    ask = float(depth["sell"][0]["price"])
                    rows[k][f"{t}_spread_pct"] = round((ask - bid) / max(ask, 0.05) * 100, 2) if bid > 0 and ask > 0 else None
                except Exception:
                    rows[k][f"{t}_spread_pct"] = None
            strikes = sorted(rows)
            ce_oi = {k: rows[k].get("CE_oi", 0) for k in strikes}
            pe_oi = {k: rows[k].get("PE_oi", 0) for k in strikes}
            tot_ce, tot_pe = sum(ce_oi.values()), sum(pe_oi.values())
            if tot_ce + tot_pe <= 0:
                return self._na(symbol, "OI is zero (market closed / pre-open)", spot, atm, chain[0]["expiry"])
            pcr = tot_pe / max(tot_ce, 1)
            ce_vol = sum(rows[k].get("CE_vol", 0) for k in strikes)
            pe_vol = sum(rows[k].get("PE_vol", 0) for k in strikes)
            pcr_vol = pe_vol / max(ce_vol, 1)

            res_strike = max((k for k in strikes if k >= atm), key=lambda k: ce_oi[k], default=None)
            sup_strike = max((k for k in strikes if k <= atm), key=lambda k: pe_oi[k], default=None)

            # max pain: strike where option writers pay least
            def pain(x):
                return sum(ce_oi[k] * max(0, x - k) + pe_oi[k] * max(0, k - x) for k in strikes)
            max_pain = min(strikes, key=pain)

            # OI change vs previous snapshot
            prev = self._prev_oi.get(symbol)
            oi_bias, d_ce, d_pe = None, 0.0, 0.0
            if prev:
                d_ce = tot_ce - prev[0]
                d_pe = tot_pe - prev[1]
                if abs(d_ce) + abs(d_pe) > 0:
                    if d_pe > d_ce * 1.2 and d_pe > 0:
                        oi_bias = "BULLISH"  # put writing > call writing
                    elif d_ce > d_pe * 1.2 and d_ce > 0:
                        oi_bias = "BEARISH"
                    else:
                        oi_bias = "NEUTRAL"
            self._prev_oi[symbol] = (tot_ce, tot_pe)

            sentiment = "BULLISH" if pcr >= 1.2 else "BEARISH" if pcr <= 0.8 else "NEUTRAL"
            return {
                "available": True,
                "symbol": symbol,
                "spot_price": round(spot, 2),
                "atm_strike": atm,
                "expiry": chain[0]["expiry"],
                "pcr": round(pcr, 2),
                "put_call_ratio": round(pcr, 2),
                "pcr_volume": round(pcr_vol, 2),
                "sentiment": sentiment,
                "max_pain": max_pain,
                "support_strike": sup_strike,
                "resistance_strike": res_strike,
                "oi_change_bias": oi_bias,
                "delta_ce_oi": d_ce,
                "delta_pe_oi": d_pe,
                "total_ce_oi": tot_ce,
                "total_pe_oi": tot_pe,
                "chain": [rows[k] for k in strikes],
                "summary": (f"{symbol} spot {spot:.1f} | PCR {pcr:.2f} ({sentiment}) | Support (PE wall) {sup_strike} | "
                            f"Resistance (CE wall) {res_strike} | Max pain {max_pain}"),
            }
        except Exception as e:
            logger.exception(f"Option chain error for {symbol}: {e}")
            return self._na(symbol, str(e))

    @staticmethod
    def _na(symbol, reason, spot=None, atm=None, expiry=None):
        return {
            "available": False, "symbol": symbol, "reason": reason, "spot_price": spot, "atm_strike": atm,
            "expiry": expiry, "pcr": None, "put_call_ratio": None, "sentiment": "UNKNOWN", "max_pain": None,
            "support_strike": None, "resistance_strike": None, "oi_change_bias": None, "chain": [],
            "summary": f"Option chain unavailable: {reason}",
        }
