import logging

import numpy as np
import pandas as pd

from app.utils import indicators as ind

logger = logging.getLogger(__name__)


class TechnicalAnalyzer:
    """
    Intraday momentum / trend context for index option buying.
    Returns a *feature set* (not a final trade decision) that the
    StrategyEngine scores. All values come from CLOSED candles only.
    """

    def compute(self, df):
        """Adds indicator columns to a copy of df and returns it."""
        d = df.copy()
        d["ema9"] = ind.ema(d["close"], 9)
        d["ema21"] = ind.ema(d["close"], 21)
        d["ema50"] = ind.ema(d["close"], 50)
        d["vwap"] = ind.session_vwap(d)
        d["rsi"] = ind.rsi(d["close"], 14)
        d["macd"], d["macd_sig"], d["macd_hist"] = ind.macd(d["close"])
        d["adx"], d["pdi"], d["mdi"] = ind.adx(d, 14)
        d["atr"] = ind.atr(d, 14)
        d["st"], d["st_dir"] = ind.supertrend(d, 10, 3.0)
        return d

    def analyze(self, data):
        try:
            if data is None or len(data) < 30:
                return self._empty()
            d = self.compute(data)
            last, prev = d.iloc[-1], d.iloc[-2]
            price = float(last["close"])

            bull_pts, bear_pts, notes = 0, 0, []
            if last["ema9"] > last["ema21"]:
                bull_pts += 1
            else:
                bear_pts += 1
            if last["st_dir"] == 1:
                bull_pts += 1
            else:
                bear_pts += 1
            if last["macd_hist"] > 0 and last["macd_hist"] >= prev["macd_hist"]:
                bull_pts += 1
            elif last["macd_hist"] < 0 and last["macd_hist"] <= prev["macd_hist"]:
                bear_pts += 1
            if last["rsi"] >= 55:
                bull_pts += 1
            elif last["rsi"] <= 45:
                bear_pts += 1

            momentum = "BULLISH" if bull_pts >= 3 else "BEARISH" if bear_pts >= 3 else "MIXED"
            vwap_side = "ABOVE" if price > last["vwap"] else "BELOW"

            # simple stand-alone TA signal (kept for backward compatibility / display)
            signal = "HOLD"
            if momentum == "BULLISH" and vwap_side == "ABOVE" and last["adx"] >= 20:
                signal = "BUY_CE"
            elif momentum == "BEARISH" and vwap_side == "BELOW" and last["adx"] >= 20:
                signal = "BUY_PE"

            return {
                "current_price": price,
                "ema_9": float(last["ema9"]),
                "ema_21": float(last["ema21"]),
                "ema_50": float(last["ema50"]),
                "vwap": float(last["vwap"]),
                "vwap_side": vwap_side,
                "rsi": float(last["rsi"]),
                "macd_hist": float(last["macd_hist"]),
                "adx": float(last["adx"]),
                "plus_di": float(last["pdi"]),
                "minus_di": float(last["mdi"]),
                "atr": float(last["atr"]),
                "atr_pct": float(last["atr"] / price * 100) if price else 0.0,
                "supertrend": float(last["st"]),
                "supertrend_dir": int(last["st_dir"]),
                "bull_points": bull_pts,
                "bear_points": bear_pts,
                "momentum": momentum,
                "is_trending": bool(last["adx"] >= 20),
                "signal": signal,
                "confidence": 0.5 + 0.1 * max(bull_pts, bear_pts) if signal != "HOLD" else 0.5,
                "summary": (f"Price {price:.2f} {vwap_side} VWAP {last['vwap']:.2f} | RSI {last['rsi']:.1f} | "
                            f"ADX {last['adx']:.1f} | ST {'Green' if last['st_dir'] == 1 else 'Red'} | Momentum {momentum}"),
            }
        except Exception as e:
            logger.exception(f"TechnicalAnalyzer error: {e}")
            return self._empty()

    @staticmethod
    def _empty():
        return {
            "current_price": 0.0, "ema_9": 0.0, "ema_21": 0.0, "ema_50": 0.0, "vwap": 0.0, "vwap_side": "NA",
            "rsi": 50.0, "macd_hist": 0.0, "adx": 0.0, "plus_di": 0.0, "minus_di": 0.0, "atr": 0.0, "atr_pct": 0.0,
            "supertrend": 0.0, "supertrend_dir": 0, "bull_points": 0, "bear_points": 0, "momentum": "NA",
            "is_trending": False, "signal": "HOLD", "confidence": 0.5, "summary": "Technical data unavailable",
        }
