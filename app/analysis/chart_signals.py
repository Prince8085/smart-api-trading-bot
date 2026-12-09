"""
Chart signals: what the chart marks, and exactly why. Chart and decoder only; the strategy is read, never changed.

Marker kinds
  confirmed  the existing StrategyEngine returned BUY_CE / BUY_PE for a CLOSED candle ("CALL setup" / "PUT setup").
             Nothing else makes one: not candle colour, not an EMA cross, not a touch of a level.
  watch      a sudden move inside one candle (>= WATCH_ATR x ATR from its open) or a wick through a strategy trigger.
             A watch is not a signal. On the forming candle it is live; once the candle closes it either became a
             confirmed setup (and is shown as that) or it is a rejected watch with the numbers of why.

Everything is computed from candles up to and including the bar itself, so a marker never changes later.
Times the system did not record are the string NOT_RECORDED, never a guess.
"""
from datetime import time as dtime

import numpy as np
import pandas as pd

from app.strategy.engine import PIVOT_RIGHT

WATCH_ATR = 2.0
FIB_DEFAULT = (0.382, 0.5, 0.618)
FIB_EXTRA = (0.236, 0.786)
FIB_LOOKBACK_BARS = 200
NOT_RECORDED = "Not recorded"
EQUAL_TICK = 0.05


def _f(v, d=1):
    return f"{float(v):,.{d}f}"


def _bm(d):
    return int(d.attrs.get("bar_minutes", 5))


def _hm(ts):
    return pd.Timestamp(ts).strftime("%H:%M")


def merge_levels(rows, tol=EQUAL_TICK):
    """Levels at the same price become one line: [{'name','price'}] -> names joined as 'ORL + IBL'."""
    out = []
    for r in sorted(rows, key=lambda x: -x["price"]):
        if out and abs(out[-1]["price"] - r["price"]) <= tol:
            out[-1]["names"].append(r["name"])
        else:
            out.append(dict(r, names=[r["name"]]))
    for o in out:
        o["name"] = " + ".join(o.pop("names"))
    return out


# ---------------------------------------------------------------- triggers and swings
def triggers(row):
    """The strategy's own entry lines: close above max(noise top, VWAP) = CALL side; below min(noise bottom, VWAP) = PUT."""
    ub, lb, vw = row.get("noise_ub"), row.get("noise_lb"), row.get("vwap")
    if ub != ub or lb != lb or vw != vw or ub is None or lb is None:
        return None, None
    return max(float(ub), float(vw)), min(float(lb), float(vw))


def _pivot(d, conf_j, kind):
    bm = _bm(d)
    cidx = conf_j - PIVOT_RIGHT
    price = float((d["piv_hi_conf"] if kind == "high" else d["piv_lo_conf"]).iloc[conf_j])
    return dict(kind=kind, price=price, index=cidx,
                candle_time=pd.Timestamp(d.index[cidx]).strftime("%H:%M"),
                candle_ts=pd.Timestamp(d.index[cidx]),
                candle_close=(pd.Timestamp(d.index[cidx]) + pd.Timedelta(minutes=bm)).strftime("%H:%M"),
                confirmed_time=(pd.Timestamp(d.index[conf_j]) + pd.Timedelta(minutes=bm)).strftime("%H:%M"),
                confirmed_after_bars=PIVOT_RIGHT)


def swing_pair(d, i, lookback=FIB_LOOKBACK_BARS):
    """
    The latest CONFIRMED swing pair known after bar i closed, or None. A swing candle is confirmed PIVOT_RIGHT bars
    after it printed, so only bars <= i are ever used and a pair, once shown, never moves because of later candles.
    """
    lo_i = max(0, i - lookback)
    hi = d["piv_hi_conf"].values[lo_i:i + 1]
    lo = d["piv_lo_conf"].values[lo_i:i + 1]
    pivots = [_pivot(d, lo_i + k, "high") for k in np.flatnonzero(~np.isnan(hi))] + \
             [_pivot(d, lo_i + k, "low") for k in np.flatnonzero(~np.isnan(lo))]
    pivots.sort(key=lambda p: (p["index"], p["kind"]))
    if len(pivots) < 2:
        return None
    p2 = pivots[-1]
    p1 = next((p for p in reversed(pivots[:-1]) if p["kind"] != p2["kind"] and p["index"] < p2["index"]), None)
    if p1 is None or p1["price"] == p2["price"]:
        return None
    up = p2["kind"] == "high"
    span = abs(p2["price"] - p1["price"])
    levels = []
    for r in sorted(FIB_DEFAULT + FIB_EXTRA):
        price = p2["price"] - r * span if up else p2["price"] + r * span
        levels.append(dict(ratio=r, label=f"{r * 100:.1f}%".replace(".0%", "%"), price=round(price, 2), default=r in FIB_DEFAULT))
    return dict(direction="up" if up else "down", p1=p1, p2=p2, span=round(span, 2), levels=levels,
                text=(f"{'Upar' if up else 'Neeche'} ka swing: {'low' if up else 'high'} {_f(p1['price'], 2)} ({p1['candle_time']}) -> "
                      f"{'high' if up else 'low'} {_f(p2['price'], 2)} ({p2['candle_time']}), confirm {p2['confirmed_time']}"))


def _public_pair(pair):
    if pair is None:
        return None
    out = dict(pair)
    for k in ("p1", "p2"):
        p = dict(pair[k])
        p["candle_ts"] = int(p["candle_ts"].timestamp())
        out[k] = p
    return out


# ---------------------------------------------------------------- explaining one bar
def _window(S, exchange="NSE"):
    return ("09:15", "22:45") if exchange == "MCX" else (S.get("entry_start"), S.get("entry_end"))


def _t(s):
    hh, mm = str(s).split(":")
    return dtime(int(hh), int(mm))


def checks_for(S, d, i, res, direction, exchange="NSE"):
    """Every rule the strategy applied to this bar, with the number and the limit. Pass/fail comes from the same inputs."""
    r = d.iloc[i]
    bm = _bm(d)
    end = pd.Timestamp(d.index[i]) + pd.Timedelta(minutes=bm)
    price, atr = float(r["close"]), float(r["atr"])
    up_t, dn_t = triggers(r)
    out = []

    def add(name, ok, value, rule):
        out.append(dict(name=name, ok=bool(ok), value=value, rule=rule))

    add("Half-hour close", end.minute in (0, 30) and end.time() >= dtime(10, 0),
        f"candle {end:%H:%M} par band hui", "HH:00 ya HH:30 par, 10:00 ke baad")
    if direction == "BUY_CE" and up_t is not None:
        add("Trigger (CALL)", price > up_t, f"close {_f(price, 2)}", f"close > {_f(up_t, 2)} = max(noise top {_f(r['noise_ub'], 2)}, VWAP {_f(r['vwap'], 2)})")
    elif direction == "BUY_PE" and dn_t is not None:
        add("Trigger (PUT)", price < dn_t, f"close {_f(price, 2)}", f"close < {_f(dn_t, 2)} = min(noise bottom {_f(r['noise_lb'], 2)}, VWAP {_f(r['vwap'], 2)})")
    es, ee = _window(S, exchange)
    add("Entry time", _t(es) <= end.time() <= _t(ee), f"{end:%H:%M}", f"{es} se {ee} ke beech")
    if exchange != "MCX" and S.get("skip_lunch"):
        add("Lunch window", not (dtime(12, 0) <= end.time() <= dtime(13, 15)), f"{end:%H:%M}", "12:00-13:15 mein entry nahi")
    atr_pct = atr / price * 100 if price else 0
    add("Volatility", atr_pct >= S.get("min_atr_pct"), f"ATR {atr_pct:.3f}%", f">= {S.get('min_atr_pct')}%")
    if S.get("block_against_htf") and direction:
        bias = r["htf_bias"]
        against = (direction == "BUY_CE" and bias == "BEARISH") or (direction == "BUY_PE" and bias == "BULLISH")
        add("15-min trend", not against, f"15-min trend {bias}", "trade 15-min trend ke khilaf nahi")
    if res.get("risk_spot") is not None and res.get("score") is not None:
        risk = float(res["risk_spot"])
        add("Stop distance", 0 < risk <= 3 * atr, f"stop {_f(risk)} pt, ATR {_f(atr)}", "stop <= 3 x ATR")
        add("Score", res["score"] >= res.get("min_score", S.get("min_score")), f"score {res['score']}", f">= {res.get('min_score', S.get('min_score'))}")
    return out


def watch_for(d, i):
    """Does bar i (open..close, all known once it closed) qualify as a watch? -> dict or None. ATR is the PREVIOUS bar's."""
    if i < 31:
        return None
    r = d.iloc[i]
    atr = float(d["atr"].iloc[i - 1])
    if not atr or atr != atr:
        return None
    o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
    up_t, dn_t = triggers(r)
    up_move, dn_move = h - o, o - l
    # a wick through the trigger only counts as a watch on candles the strategy actually judges (HH:00 / HH:30 close)
    end = pd.Timestamp(d.index[i]) + pd.Timedelta(minutes=_bm(d))
    judged = end.minute in (0, 30) and end.time() >= dtime(10, 0)
    cross_up = judged and up_t is not None and h > up_t
    cross_dn = judged and dn_t is not None and l < dn_t
    big_up, big_dn = up_move >= WATCH_ATR * atr, dn_move >= WATCH_ATR * atr
    up, dn = big_up or cross_up, big_dn or cross_dn
    if not (up or dn):
        return None
    side = "UP" if (up and (not dn or up_move >= dn_move)) else "DOWN"
    return dict(side=side, atr=atr, up_move=up_move, dn_move=dn_move, trigger_up=up_t, trigger_dn=dn_t,
                cross=("trigger" if (cross_up if side == "UP" else cross_dn) else None))


def watch_reasons(d, i, w, res):
    """Why a watch did not become a confirmed setup, in numbers."""
    r = d.iloc[i]
    bm = _bm(d)
    end = pd.Timestamp(d.index[i]) + pd.Timedelta(minutes=bm)
    c, h, l = float(r["close"]), float(r["high"]), float(r["low"])
    up = w["side"] == "UP"
    trig = w["trigger_up"] if up else w["trigger_dn"]
    out = []
    if not (end.minute in (0, 30) and end.time() >= dtime(10, 0)):
        out.append(f"Strategy sirf HH:00 / HH:30 par band hone wali candle (10:00 ke baad) check karti hai; ye candle {end:%H:%M} par band hui.")
    if trig is not None:
        inside = c <= trig if up else c >= trig
        if inside:
            if (up and h > trig) or (not up and l < trig):
                wick = h if up else l
                out.append(f"Wick {_f(wick, 2)} ne trigger {_f(trig, 2)} paar kiya, par candle {_f(c, 2)} par band hui "
                           f"(trigger se {_f(abs(trig - c), 1)} pt {'neeche' if up else 'upar'}). Close trigger ke bahar nahi hua.")
            else:
                move = w["up_move"] if up else w["dn_move"]
                out.append(f"Candle {_f(move, 1)} pt ({move / w['atr']:.1f} x ATR) {'upar' if up else 'neeche'} chali, par close {_f(c, 2)} "
                           f"trigger {_f(trig, 2)} se {_f(abs(trig - c), 1)} pt {'neeche' if up else 'upar'} raha.")
    blocked = list(res.get("blocked_by") or [])
    if blocked and res.get("candidate_direction") == ("BUY_CE" if up else "BUY_PE"):
        out.append("Candle trigger ke bahar band hui, par filter ne roka: " + "; ".join(blocked))
    if not out:
        out.append("Strategy ne is candle par signal nahi diya.")
    return out


def _event_base(d, i, kind, side):
    bm = _bm(d)
    r = d.iloc[i]
    start = pd.Timestamp(d.index[i])
    return dict(id=f"{kind}-{start:%Y%m%d%H%M}", kind=kind, side=side, bar_open=start.strftime("%H:%M"),
                bar_close=(start + pd.Timedelta(minutes=bm)).strftime("%H:%M"), date=start.strftime("%Y-%m-%d"),
                ts=int(start.timestamp()), bar_time=str(start),
                ohlc=dict(open=float(r["open"]), high=float(r["high"]), low=float(r["low"]), close=float(r["close"])))


def events_for_bar(engine, S, d, i, is_expiry=False, exchange="NSE"):
    """The marker (if any) for closed bar i. Uses data up to bar i only."""
    res = engine.evaluate(d, i, is_expiry_day=is_expiry, exchange=exchange)
    pair = _public_pair(swing_pair(d, i))
    r = d.iloc[i]
    up_t, dn_t = triggers(r)
    if res.get("signal") in ("BUY_CE", "BUY_PE"):
        call = res["signal"] == "BUY_CE"
        ev = _event_base(d, i, "confirmed", "CALL" if call else "PUT")
        trig = up_t if call else dn_t
        close = float(r["close"])
        ev.update(trigger=dict(level=trig, close=close, beyond=abs(close - trig) if trig else None),
                  score=res.get("score"), min_score=res.get("min_score"), name=res.get("name"),
                  sl_spot=res.get("sl_spot"), target_spot=res.get("target_spot"), swing=pair,
                  checks=checks_for(S, d, i, res, res["signal"], exchange), expiry_assumed=is_expiry,
                  summary=f"{'CALL' if call else 'PUT'} setup: close {_f(close, 2)} {'>' if call else '<'} trigger {_f(trig, 2)}, score {res.get('score')}/{res.get('min_score')}")
        ev["reasons"] = [f"{res.get('name')}", f"Candle {ev['bar_open']}-{ev['bar_close']} band hui: close {_f(close, 2)} trigger {_f(trig, 2)} ke "
                         f"{_f(abs(close - trig), 1)} pt {'upar' if call else 'neeche'}", f"Score {res.get('score')} (chahiye {res.get('min_score')})",
                         "Saare filter pass: " + ", ".join(c["name"] for c in ev["checks"] if c["ok"])]
        return ev
    w = watch_for(d, i)
    if w is None:
        return None
    ev = _event_base(d, i, "watch_rejected", w["side"])
    direction = "BUY_CE" if w["side"] == "UP" else "BUY_PE"
    ev.update(trigger=dict(level=w["trigger_up"] if w["side"] == "UP" else w["trigger_dn"], close=float(r["close"])), swing=pair,
              atr=w["atr"], checks=checks_for(S, d, i, res, direction, exchange), expiry_assumed=is_expiry)
    ev["reasons"] = watch_reasons(d, i, w, res)
    ev["summary"] = ("Upside watch" if w["side"] == "UP" else "Downside watch") + " (confirm nahi hua): " + ev["reasons"][0]
    return ev


def session_events(engine, S, d, start, end, is_expiry_for=lambda date: False, exchange="NSE"):
    """Events for closed bars start..end (inclusive index range)."""
    out = []
    for i in range(max(start, 31), end + 1):
        ev = events_for_bar(engine, S, d, i, is_expiry_for(pd.Timestamp(d.index[i]).date()), exchange)
        if ev:
            out.append(ev)
    return out


def live_watch(d_forming, candle=None):
    """Watch on the FORMING candle (never a confirmation). d_forming is the prepared frame including the forming bar;
    candle (the backend's tick-built bar) overrides that bar's high / low / close when it is the same candle."""
    if d_forming is None or len(d_forming) < 33:
        return None
    if candle and int(pd.Timestamp(d_forming.index[-1]).timestamp()) == candle.get("time"):
        d_forming = d_forming.copy()
        for k in ("high", "low", "close"):
            d_forming.iloc[-1, d_forming.columns.get_loc(k)] = float(candle[k])
    i = len(d_forming) - 1
    w = watch_for(d_forming, i)
    if w is None:
        return None
    bm = _bm(d_forming)
    start = pd.Timestamp(d_forming.index[i])
    end = start + pd.Timedelta(minutes=bm)
    r = d_forming.iloc[i]
    up = w["side"] == "UP"
    trig = w["trigger_up"] if up else w["trigger_dn"]
    checkable = end.minute in (0, 30) and end.time() >= dtime(10, 0)
    move = w["up_move"] if up else w["dn_move"]
    lines = [f"Forming candle {start:%H:%M}-{end:%H:%M}: open se {_f(move, 1)} pt {'upar' if up else 'neeche'} ({move / w['atr']:.1f} x ATR)."]
    if trig is not None:
        lines.append(f"Trigger {_f(trig, 2)}; abhi price {_f(r['close'], 2)} (trigger se {_f(abs(float(r['close']) - trig), 1)} pt "
                     f"{'neeche' if (float(r['close']) <= trig) == up else 'bahar'}).")
    lines.append("Ye sirf watch hai, confirm nahi. " + (f"Strategy {end:%H:%M} par candle band hone ke baad check karegi."
                 if checkable else f"{end:%H:%M} wali candle par strategy check nahi karti (sirf HH:00 / HH:30)."))
    return dict(kind="watch_live", side=w["side"], bar_open=start.strftime("%H:%M"), bar_close=end.strftime("%H:%M"),
                ts=int(start.timestamp()), trigger=dict(level=trig), atr=w["atr"], reasons=lines,
                summary=("Upside watch" if up else "Downside watch") + f" ({move / w['atr']:.1f} x ATR) - confirm nahi")


def no_confirm_text(events, session_label="Is session"):
    if any(e["kind"] == "confirmed" for e in events):
        return None
    return f"{session_label} mein strategy ne koi confirm CALL/PUT setup nahi diya."


def verify_no_lookahead(engine, S, raw_closed, bar_minutes, events, is_expiry_for=lambda date: False, exchange="NSE"):
    """
    Repaint check. For every bar of the session the marker is recomputed from candles up to that bar ONLY (re-prepared
    from raw), and compared with what the full-day run shows. Any difference (a marker that appears, vanishes or
    changes side or trigger) is listed. An empty 'mismatches' list means nothing was decided with future candles.
    """
    day = pd.Timestamp(events[0]["bar_time"]).date() if events else None
    if day is None and len(raw_closed):
        day = raw_closed.index[-1].date()
    full = {e["bar_time"]: e for e in events}
    mismatches, checked = [], 0
    idx = [k for k, t in enumerate(raw_closed.index) if t.date() == day]
    for k in idx:
        if k < 31:
            continue
        pre = engine.prepare(raw_closed.iloc[:k + 1], bar_minutes=bar_minutes)
        ev = events_for_bar(engine, S, pre, len(pre) - 1, is_expiry_for(day), exchange)
        key = str(raw_closed.index[k])
        a, b = (ev["kind"], ev["side"]) if ev else None, (full[key]["kind"], full[key]["side"]) if key in full else None
        checked += 1
        if a != b:
            mismatches.append(dict(bar=key, prefix_only=a, full_day=b))
        elif ev and ev.get("trigger") and full[key].get("trigger") and ev["trigger"].get("level") != full[key]["trigger"].get("level"):
            mismatches.append(dict(bar=key, prefix_only=ev["trigger"], full_day=full[key]["trigger"]))
    return dict(bars_checked=checked, markers=len(events), confirmed=sum(e["kind"] == "confirmed" for e in events),
                mismatches=mismatches, repaint_free=not mismatches)
