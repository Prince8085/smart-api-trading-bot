"""
Plain-language layer over the strike selector's result. Display only: it reads the ranked candidates and adds
rupee figures, a break-even, a grade, warnings and a one-line reason. It never re-ranks or filters anything.
"""

GOOD, OK, RISKY = "good", "ok", "risky"
GRADE_TEXT = {GOOD: "Achha", OK: "Theek", RISKY: "Risky"}


def _inr(v):
    return f"₹{v:,.0f}"


def warnings_for(c, days_to_expiry):
    w = []
    sp = c.get("spread_pct")
    if sp is not None and sp > 1.5:
        w.append(f"Spread {sp}% chauda hai: buy aur sell price me fark zyada, fill kharab mil sakta hai")
    if sp is None:
        w.append("Bid/ask nahi mila, spread andaza hai")
    if days_to_expiry is not None and days_to_expiry <= 2:
        w.append(f"Expiry {days_to_expiry:g} din door: time value tezi se ghatega (theta)")
    if abs(c.get("delta", 0)) < 0.3:
        w.append(f"Delta {abs(c['delta'])}: door ka strike, spot ko zyada chalna padega")
    if c.get("small_account"):
        w.append("1 lot ka risk budget se thoda zyada hai, chhote account ki chhoot di gayi")
    if c.get("rr", 0) < 1.2:
        w.append(f"Reward/Risk sirf {c.get('rr')}R: kamayi risk se bahut zyada nahi")
    return w


def grade_for(c, warns):
    delta = abs(c.get("delta", 0))
    sp = c.get("spread_pct")
    if c.get("rr", 0) < 1.2 or (sp is not None and sp > 3) or delta < 0.3:
        return RISKY
    if c.get("rr", 0) >= 2 and 0.3 <= delta <= 0.6 and not warns:
        return GOOD
    return OK


def explain_row(c, direction, spot, days_to_expiry):
    """Adds display fields to one candidate (a copy)."""
    r = dict(c)
    lot = int(c.get("lot") or 1)
    ce = direction == "BUY_CE"
    entry = float(c["entry"])
    r["profit_at_target_lot"] = round(float(c["gain"]) * lot, 2)
    r["loss_at_stop_lot"] = round(float(c["loss"]) * lot, 2)
    r["breakeven_spot"] = round(float(c["strike"]) + entry if ce else float(c["strike"]) - entry, 2)
    r["breakeven_move"] = round(r["breakeven_spot"] - spot if ce else spot - r["breakeven_spot"], 2)
    r["distance_from_spot"] = round(float(c["strike"]) - spot, 2)
    r["warnings"] = warnings_for(c, days_to_expiry)
    r["grade"] = grade_for(c, r["warnings"])
    r["grade_text"] = GRADE_TEXT[r["grade"]]
    return r


def why_line(best, spot, sl_spot, target_spot, n_candidates, direction):
    """One sentence: why this strike won."""
    side = "CALL" if direction == "BUY_CE" else "PUT"
    return (f"Ye isliye chuna: {n_candidates} liquid strikes me iska reward/risk sabse achha hai ({best['rr']}R). "
            f"Target par 1 lot me lagbhag {_inr(best['profit_at_target_lot'])} kamayi, stop par {_inr(best['loss_at_stop_lot'])} nuksaan. "
            f"Delta {abs(best['delta'])} ({side} spot ke saath itna chalta hai), spread {best.get('spread_pct', '—')}%, "
            f"aur aapke capital me {best['lots']} lot aata hai.")


def compare_rows(sel, direction, spot):
    """ATM, one step out-of-the-money and the best strike, side by side. Rows come from what the selector already priced."""
    pool = {c["strike"]: c for c in (sel.get("candidates") or [])}
    for c in sel.get("rejected") or []:
        if c.get("entry") is not None and c.get("gain") is not None and c["strike"] not in pool:
            pool[c["strike"]] = c
    if not pool:
        return []
    strikes = sorted(pool)
    atm = min(strikes, key=lambda k: abs(k - spot))
    ce = direction == "BUY_CE"
    otm = [k for k in strikes if (k > atm if ce else k < atm)]
    otm1 = (min(otm) if ce else max(otm)) if otm else None
    best = sel["best"]["strike"] if sel.get("best") else None
    out, seen = [], set()
    for label, k in (("ATM (spot ke sabse paas)", atm), ("1 step OTM (thoda door)", otm1), ("Best (bot ka pick)", best)):
        if k is None or k not in pool:
            continue
        if k in seen:  # same strike under two names: say so on the first row
            out[[o["strike"] for o in out].index(k)]["label"] += " + " + label.split(" (")[0]
            continue
        seen.add(k)
        out.append(dict(label=label, strike=k, passed=bool(pool[k].get("score") is not None), why=pool[k].get("why"), row=pool[k]))
    return out


def explain_selection(sel, direction):
    """Returns the selector result with plain-language fields added. The ranking itself is untouched."""
    sel = dict(sel)
    spot = sel.get("spot")
    days = sel.get("days_to_expiry")
    if spot is None:
        return sel
    sel["candidates"] = [explain_row(c, direction, spot, days) for c in sel.get("candidates") or []]
    if sel.get("best"):
        sel["best"] = sel["candidates"][0]
        sel["why_line"] = why_line(sel["best"], spot, sel["sl_spot"], sel["target_spot"], len(sel["candidates"]), direction)
    comp = compare_rows(sel, direction, spot)
    for c in comp:
        row = c["row"]
        if row.get("gain") is not None and row.get("entry") is not None:
            c["row"] = explain_row(row, direction, spot, days)
    sel["compare"] = comp
    sel["r_hint"] = "1R = jitna stop par khoyenge. 6R matlab target par stop ke nuksaan ka 6 guna kamayenge."
    return sel
