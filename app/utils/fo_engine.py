"""
F&O contract selection + RISK-BASED position sizing.

strike_selection = SMART (default): StrikeSelector reprices every strike near ATM with
its live implied volatility and picks the best payoff per rupee risked (see
app/agents/strike_selector.py). Premium SL / target come from that repricing, i.e.
"what will this option be worth when spot hits the stop / the target".

Fixed modes (ITM2..OTM2) are kept for comparison. Works for index options (NFO/BFO),
stock options (NFO) and MCX commodity options.
"""
import logging
import math

from app.agents.strike_selector import StrikeSelector

logger = logging.getLogger(__name__)

STRIKE_OFFSET = {"ITM2": -2, "ITM1": -1, "ATM": 0, "OTM1": 1, "OTM2": 2}


class FOEngine:
    def __init__(self, api, settings, engine):
        self.api = api
        self.settings = settings
        self.engine = engine
        self.selector = StrikeSelector(api, settings)

    def prepare_option_trade(self, symbol, signal, capital_override=None, require_live_contract=True):
        S = self.settings
        if isinstance(signal, str):
            signal = {"direction": signal, "risk_spot": None}
        direction = signal.get("direction") or signal.get("candidate_direction")
        if direction not in ("BUY_CE", "BUY_PE"):
            return {"valid": False, "reason": f"Invalid direction {direction}"}
        symbol = symbol.upper()
        if S.get("strike_selection") == "SMART":
            return self._smart(symbol, direction, signal, capital_override)
        return self._fixed(symbol, direction, signal, capital_override)

    # ------------------------------------------------------------------ SMART
    def _smart(self, symbol, direction, signal, capital_override):
        sel = self.selector.select(symbol, direction, signal, capital=capital_override)
        if not sel.get("ok"):
            return {"valid": False, "reason": sel.get("reason"), "selection": sel}
        b = sel["best"]
        capital = float(capital_override or self.settings.get("capital"))
        lots, lot = int(b["lots"]), int(b["lot"])
        prem_sl = round(max(b.get("tick_size", 0.05), b["entry"] - b["loss"]), 2)
        # target: what the option is worth when spot reaches the signal target (net of spread)
        prem_tgt = round(b["entry"] + b["gain"], 2)
        return {
            "valid": True, "symbol": symbol, "direction": direction, "spot_price": sel["spot"],
            "strike": b["strike"], "option_type": b["kind"], "tradingsymbol": b["tradingsymbol"],
            "symbol_token": b["token"], "expiry": b["expiry"], "exchange": b["exchange"], "tick_size": b.get("tick_size", 0.05),
            "lot_size": lot, "num_lots": lots, "quantity": lots * lot, "option_ltp": b["entry"],
            "spread_pct": b["spread_pct"], "total_cost": round(b["entry"] * lots * lot, 2),
            "premium_sl": prem_sl, "premium_target": prem_tgt, "premium_risk": b["loss"], "delta": abs(b["delta"]),
            "iv": b["iv"], "expected_pct_gain": b["pct_gain"], "rr": b["rr"],
            "max_loss": round(b["loss"] * lots * lot, 2), "max_profit_at_target": round(b["gain"] * lots * lot, 2),
            "spot_sl": signal.get("sl_spot") or sel["sl_spot"], "spot_target": signal.get("target_spot") or sel["target_spot"],
            "risk_pct_of_capital": round(100 * b["loss"] * lots * lot / capital, 2),
            "small_account_override": b["small_account"], "selection": sel,
            "why": (f"{b['tradingsymbol']}: IV {b['iv']}%, delta {abs(b['delta']):.2f}. Spot target par premium "
                    f"₹{b['entry']:.1f} → ₹{b['prem_at_target']:.1f} (+{b['pct_gain']}%), SL par −{b['pct_loss']}% "
                    f"⇒ {b['rr']}R. Best of {len(sel['candidates'])} liquid strikes."),
        }

    # ------------------------------------------------------------------ fixed offset (legacy / comparison)
    def _fixed(self, symbol, direction, signal, capital_override):
        S = self.settings
        ot = "CE" if direction == "BUY_CE" else "PE"
        spot = self.api.get_ltp(symbol, "NSE")
        if not spot:
            return {"valid": False, "reason": "Spot LTP unavailable"}
        step = self.api.strike_step(symbol) if hasattr(self.api, "strike_step") else None
        step = step or {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25}.get(symbol, 50)
        atm = round(spot / step) * step
        off = STRIKE_OFFSET.get(S.get("strike_selection"), 0)
        strike = atm + off * step if ot == "CE" else atm - off * step
        ctr = self.api.get_option_contract(symbol, strike, ot)
        if not ctr:
            return {"valid": False, "reason": f"Contract {symbol} {strike} {ot} not found"}
        exch = ctr.get("exchange", "NFO")
        lot = int(ctr.get("lotsize") or self.api.lot_size(symbol) or 0)
        if lot <= 0:
            return {"valid": False, "reason": "Lot size unknown"}
        q = self.api.get_quote(exch, ctr["token"]) or {}
        prem = float(q.get("ltp") or 0) or (self.api.get_ltp(ctr["tradingsymbol"], exch, token=ctr["token"]) or 0)
        if prem <= 0:
            return {"valid": False, "reason": "Option LTP unavailable"}
        spread_pct = None
        try:
            bid = float(q["depth"]["buy"][0]["price"])
            ask = float(q["depth"]["sell"][0]["price"])
            if bid > 0 and ask > 0:
                spread_pct = (ask - bid) / ask * 100
        except Exception:
            pass
        if prem < S.get("min_premium"):
            return {"valid": False, "reason": f"Premium ₹{prem:.1f} < min ₹{S.get('min_premium')}"}
        if prem > S.get("max_premium"):
            return {"valid": False, "reason": f"Premium ₹{prem:.1f} > max ₹{S.get('max_premium')}"}
        if spread_pct is not None and spread_pct > S.get("max_spread_pct"):
            return {"valid": False, "reason": f"Bid-ask spread {spread_pct:.1f}% too wide"}

        plan = self.engine.premium_plan(signal, prem, strike_mode=S.get("strike_selection"))
        capital = float(capital_override or S.get("capital"))
        risk_budget = capital * S.get("risk_per_trade_pct") / 100.0
        cap_budget = capital * S.get("max_capital_per_trade_pct") / 100.0
        risk_per_lot = plan["premium_risk"] * lot
        cost_per_lot = prem * lot
        lots_by_risk = math.floor(risk_budget / risk_per_lot) if risk_per_lot > 0 else 0
        lots_by_cap = math.floor(cap_budget / cost_per_lot) if cost_per_lot > 0 else 0
        lots = min(lots_by_risk, lots_by_cap, int(S.get("max_lots")))
        small_acct = False
        if lots < 1 and lots_by_cap >= 1 and S.get("one_lot_max_risk_pct") and \
                risk_per_lot <= capital * S.get("one_lot_max_risk_pct") / 100.0:
            lots, small_acct = 1, True
        if lots < 1:
            why = []
            if lots_by_cap < 1:
                why.append(f"1 lot costs ₹{cost_per_lot:,.0f} > {S.get('max_capital_per_trade_pct')}% of capital (₹{cap_budget:,.0f})")
            if lots_by_risk < 1:
                why.append(f"1-lot risk ₹{risk_per_lot:,.0f} > risk budget ₹{risk_budget:,.0f}")
            return {"valid": False, "reason": "; ".join(why) or "Position size < 1 lot",
                    "premium": prem, "lot_size": lot, "cost_per_lot": cost_per_lot, "risk_per_lot": risk_per_lot}

        return {
            "valid": True, "symbol": symbol, "direction": direction, "spot_price": round(spot, 2),
            "atm_strike": atm, "strike": ctr["strike"], "option_type": ot, "tradingsymbol": ctr["tradingsymbol"],
            "symbol_token": ctr["token"], "expiry": ctr.get("expiry"), "exchange": exch, "tick_size": ctr.get("tick_size", 0.05),
            "lot_size": lot, "num_lots": lots, "quantity": lots * lot, "option_ltp": round(prem, 2), "spread_pct": spread_pct,
            "total_cost": round(prem * lots * lot, 2), "premium_sl": plan["sl"], "premium_target": plan["target"],
            "premium_risk": plan["premium_risk"], "delta": plan["delta"],
            "max_loss": round(plan["premium_risk"] * lots * lot, 2),
            "max_profit_at_target": round((plan["target"] - prem) * lots * lot, 2),
            "spot_sl": signal.get("sl_spot"), "spot_target": signal.get("target_spot"),
            "risk_pct_of_capital": round(100 * plan["premium_risk"] * lots * lot / capital, 2),
            "small_account_override": small_acct,
        }
