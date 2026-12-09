"""
CALL vs PUT side by side. Display and guidance only: it reads the selector's two results and the option chain, scores a few
plain factors, and writes a hold-and-exit plan for each side. It places nothing and never overrides the strategy.
The bot still trades only when the strategy confirms a setup.
"""
from datetime import datetime, time as dtime, timedelta

from app.agents.strike_selector import bs_price

YEAR_S = 365 * 24 * 3600
DISCLAIMER = ("Ye option chain aur trend ka jhukav hai, signal nahi. Bot tabhi trade leta hai jab strategy confirm kare. "
              "Option prices model se nikle hain (andaza), guarantee nahi.")


def theta_cost(side_best, spot, days_to_expiry, hold_min, kind):
    """Premium lost to time alone if spot does not move, over the holding time (Black-Scholes with the strike's own IV)."""
    T0 = max(days_to_expiry / 365.0, 60 / YEAR_S)
    T1 = max(T0 - hold_min * 60 / YEAR_S, 30 / YEAR_S)
    iv = max(side_best["iv"] / 100.0, 0.01)
    now_p, later_p = bs_price(spot, side_best["strike"], T0, iv, kind), bs_price(spot, side_best["strike"], T1, iv, kind)
    return round(max(0.0, now_p - later_p), 2)


def hold_until(now, hold_min, square_off):
    t = now + timedelta(minutes=hold_min)
    sq = datetime.combine(now.date(), dtime(*map(int, square_off.split(":"))))
    return min(t, sq)


def side_plan(sel, direction, now, square_off, chain):
    if not sel.get("ok") or not sel.get("best"):
        return dict(ok=False, reason=sel.get("reason") or "Koi strike filter pass nahi kar paya")
    b, ce = sel["best"], direction == "BUY_CE"
    kind = "CE" if ce else "PE"
    until = hold_until(now, sel["hold_min"], square_off)
    decay = theta_cost(b, sel["spot"], sel["days_to_expiry"], sel["hold_min"], kind)
    sl, tgt = sel["sl_spot"], sel["target_spot"]
    wall = (chain or {}).get("resistance_strike" if ce else "support_strike")
    warns = list(b["warnings"])
    if wall and ((ce and tgt > wall) or (not ce and tgt < wall)):
        warns.append(f"Target {tgt:,.0f} {'resistance' if ce else 'support'} {wall} se aage hai: wahan price atak sakta hai")
    rules = [
        dict(kind="stop", text=f"Spot {sl:,.1f} {'ke neeche' if ce else 'ke upar'} jaaye to turant exit (option ≈ ₹{b['prem_at_sl']:.0f})."),
        dict(kind="target", text=f"Spot {tgt:,.1f} tak pahunche to profit book karo (option ≈ ₹{b['prem_at_target']:.0f})."),
        dict(kind="time", text=f"{until:%H:%M} tak na chale to exit: spot wahin rahe to premium time se ≈ ₹{decay:.1f} ghat jaata hai."),
        dict(kind="hard", text=f"Kuch bhi ho {square_off} par square-off."),
    ]
    return dict(ok=True, direction=direction, side="CALL" if ce else "PUT", contract=b["tradingsymbol"], strike=b["strike"], entry=b["entry"],
                grade=b["grade"], grade_text=b["grade_text"], rr=b["rr"], delta=b["delta"], spread_pct=b.get("spread_pct"),
                pct_gain=b["pct_gain"], pct_loss=b["pct_loss"], profit_lot=b["profit_at_target_lot"], loss_lot=b["loss_at_stop_lot"],
                breakeven_spot=b["breakeven_spot"], breakeven_move=b["breakeven_move"], sl_spot=sl, target_spot=tgt,
                hold_min=sel["hold_min"], hold_until=f"{until:%H:%M}", theta_cost=decay, warnings=warns, rules=rules)


def lean(call, put, chain, htf_bias, vwap_gap, spot):
    """Plain factors, each pointing to CALL, PUT or neither. Returns (factors, call_points, put_points)."""
    f = []

    def add(name, side, text):
        f.append(dict(name=name, side=side, text=text))
    add("15-min trend", "CALL" if htf_bias == "BULLISH" else "PUT" if htf_bias == "BEARISH" else None,
        f"15-min trend {htf_bias}: bot iske khilaf trade nahi leta." if htf_bias in ("BULLISH", "BEARISH") else "15-min trend neutral.")
    if vwap_gap is not None:
        add("Price vs VWAP", "CALL" if vwap_gap > 0 else "PUT", f"Price VWAP se {abs(vwap_gap):,.1f} pt {'upar' if vwap_gap > 0 else 'neeche'}: {'buyers' if vwap_gap > 0 else 'sellers'} aage.")
    ch = chain or {}
    if ch.get("available"):
        pcr, sent = ch.get("pcr"), ch.get("sentiment")
        add("PCR", "CALL" if sent == "BULLISH" else "PUT" if sent == "BEARISH" else None,
            f"PCR {pcr}: " + ("put zyada (put writers neeche sahara de rahe)" if sent == "BULLISH" else "call zyada (call writers upar rok rahe)" if sent == "BEARISH" else "put aur call lagbhag barabar"))
        ob = ch.get("oi_change_bias")
        add("OI badlav (live)", "CALL" if ob == "BULLISH" else "PUT" if ob == "BEARISH" else None,
            {"BULLISH": "Pichle snapshot se put OI zyada badha (put writing).", "BEARISH": "Pichle snapshot se call OI zyada badha (call writing).",
             "NEUTRAL": "OI badlav dono taraf lagbhag barabar."}.get(ob, "Abhi pehla snapshot hai, OI badlav ka data nahi."))
        sup, res = ch.get("support_strike"), ch.get("resistance_strike")
        if sup and res and spot:
            up, dn = res - spot, spot - sup
            if up > 0 and dn > 0:
                r = up / dn
                add("Dono taraf jagah", "CALL" if r > 1.5 else "PUT" if r < 0.67 else None,
                    f"Resistance {res} tak {up:,.0f} pt, support {sup} tak {dn:,.0f} pt: " + ("upar zyada jagah." if r > 1.5 else "neeche zyada jagah." if r < 0.67 else "dono taraf lagbhag barabar."))
            else:
                add("Dono taraf jagah", None, f"Price support {sup} / resistance {res} ke bahar hai: wall ka andaza kam bharose ka.")
    if call.get("ok") and put.get("ok"):
        a, b = call["rr"], put["rr"]
        add("Option ka reward/risk", "CALL" if a > b * 1.15 else "PUT" if b > a * 1.15 else None, f"CALL {a}R, PUT {b}R: " + ("CALL behtar." if a > b * 1.15 else "PUT behtar." if b > a * 1.15 else "lagbhag barabar."))
    c, p = sum(x["side"] == "CALL" for x in f), sum(x["side"] == "PUT" for x in f)
    return f, c, p


def compare(call_sel, put_sel, chain, htf_bias, vwap_gap, now, square_off, strategy_now=None):
    """call_sel / put_sel: explain_selection() results. Returns everything the card draws."""
    spot = call_sel.get("spot") or put_sel.get("spot")
    call = side_plan(call_sel, "BUY_CE", now, square_off, chain)
    put = side_plan(put_sel, "BUY_PE", now, square_off, chain)
    factors, c, p = lean(call, put, chain, htf_bias, vwap_gap, spot)
    n = sum(f["side"] is not None for f in factors)
    if c - p >= 2:
        verdict, side = f"CALL side thoda behtar ({c} me se {n} factor)", "CALL"
    elif p - c >= 2:
        verdict, side = f"PUT side thoda behtar ({p} me se {n} factor)", "PUT"
    else:
        verdict, side = "Dono taraf barabar: intezaar behtar", None
    return dict(spot=spot, call=call, put=put, factors=factors, call_points=c, put_points=p, verdict=verdict, lean=side,
                htf_bias=htf_bias, strategy_now=strategy_now, disclaimer=DISCLAIMER,
                chain=dict(available=bool((chain or {}).get("available")), pcr=(chain or {}).get("pcr"), support=(chain or {}).get("support_strike"),
                           resistance=(chain or {}).get("resistance_strike"), max_pain=(chain or {}).get("max_pain"), sentiment=(chain or {}).get("sentiment"),
                           expiry=(chain or {}).get("expiry"), reason=(chain or {}).get("reason")))
