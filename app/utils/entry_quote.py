"""
The price a PAPER entry is filled at.

A paper fill must come from the contract's own latest quote, read at the moment of entry, not from
the option price remembered when the trade plan was made (a scan can take 30-40 s, and an option can move
a lot in that time). If the quote is missing or too old, there is no fill: the entry is rejected with a
reason code so the journal can show exactly why.

Reason codes (locked, tests rely on them):
  quote_missing   no quote came back, or it carried no usable price
  quote_no_time   the quote carried no exchange feed time, so its age cannot be shown
  quote_stale     the exchange feed time is older than QUOTE_MAX_AGE_S
"""
from datetime import datetime

from app.utils import clock

QUOTE_MAX_AGE_S = 30
TIME_FIELDS = ("exchFeedTime", "exchTradeTime")  # Angel: "09-Dec-2026 11:47:47", naive IST


def _parse(value):
    for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(str(value).strip(), fmt)
        except (ValueError, TypeError):
            continue
    return None


def fresh_entry_quote(api, trade, max_age=QUOTE_MAX_AGE_S):
    """Latest quote of the trade's own contract. Returns a dict: ok, price, code, reason, quote_time, age_s."""
    exch = trade.get("exchange") or "NFO"
    token = str(trade["symbol_token"])
    name = trade.get("tradingsymbol") or token
    if getattr(api, "is_simulation", False):  # generated prices have no exchange feed to be late
        px = api.get_ltp(name, exch, token=token)
        if px and px > 0:
            return dict(ok=True, price=float(px), code="ok", reason="", quote_time=None, age_s=0.0)
        return _no("quote_missing", f"{name}: simulation price missing")
    try:
        q = api.get_quote(exch, token)
    except Exception as e:
        return _no("quote_missing", f"{name}: quote call failed ({type(e).__name__})")
    try:
        price = float((q or {}).get("ltp") or 0)
    except (TypeError, ValueError):
        price = 0.0
    if not q or price <= 0:
        return _no("quote_missing", f"{name}: no latest quote, entry not simulated")
    stamp = next((_parse(q[f]) for f in TIME_FIELDS if q.get(f) and _parse(q[f])), None)
    if stamp is None:
        return _no("quote_no_time", f"{name}: quote has no exchange time, cannot show it is fresh")
    age = (clock.now() - stamp).total_seconds()
    if age > max_age:
        return _no("quote_stale", f"{name}: quote is {age:.0f}s old (limit {max_age}s), entry not simulated",
                   quote_time=stamp.isoformat(timespec="seconds"), age_s=round(age, 1))
    return dict(ok=True, price=price, code="ok", reason="", quote_time=stamp.isoformat(timespec="seconds"),
                age_s=round(max(age, 0.0), 1))


def _no(code, reason, **extra):
    out = dict(ok=False, price=None, code=code, reason=reason, quote_time=None, age_s=None)
    out.update(extra)
    return out
