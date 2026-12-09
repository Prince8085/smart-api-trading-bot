"""
Chart decoder: turns the candle frame into plain-language market commentary.

Everything here is arithmetic on closed candles, so it is instant and never invents a number.
The "what to do" card repeats the StrategyEngine's decision (the backtested rules) and nothing else;
the mood meter only describes the chart and is not a trade signal.
"""
from datetime import timedelta, time as dtime

import pandas as pd

from app.analysis.chart_signals import merge_levels
from app.analysis.structure import timeframe_views
from app.utils import clock


def _t(s):
    hh, mm = s.split(":")
    return dtime(int(hh), int(mm))


def _fmt(v):
    return f"{v:,.1f}"


def next_check_time(now, settings, exchange="NSE"):
    """Next half-hour candle close at which the momentum setup is allowed to fire today."""
    start = max(_t("09:15" if exchange == "MCX" else settings.get("entry_start")), dtime(10, 0))
    end = _t("22:45" if exchange == "MCX" else settings.get("entry_end"))
    t = now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0) + timedelta(minutes=30)
    while t.date() == now.date() and t.time() <= end:
        lunch = exchange != "MCX" and settings.get("skip_lunch") and dtime(12, 0) <= t.time() <= dtime(13, 15)
        if t.time() >= start and not lunch:
            return t.strftime("%H:%M")
        t += timedelta(minutes=30)
    return None


def _factor(name, side, text, weight=0):
    return dict(name=name, side=side, text=text, weight=weight)


def _factors(r, price, oc):
    out = []
    htf = r["htf_bias"]
    side = "up" if htf == "BULLISH" else "down" if htf == "BEARISH" else "flat"
    out.append(_factor("15-min trend", side, {"up": "Bada trend upar ki taraf hai", "down": "Bada trend neeche ki taraf hai",
                                              "flat": "Bada trend saaf nahi hai"}[side], 30))
    vw = float(r["vwap"])
    up = price > vw
    out.append(_factor("VWAP", "up" if up else "down",
                       f"Price din ke average {_fmt(vw)} ke {'upar — buyers aage' if up else 'neeche — sellers aage'}", 20))
    up = r["ema9"] > r["ema21"]
    out.append(_factor("EMA 9/21", "up" if up else "down",
                       f"Short-term average {'lambe wale ke upar' if up else 'lambe wale ke neeche'}", 15))
    up = r["st_dir"] == 1
    out.append(_factor("Supertrend", "up" if up else "down", "Hara (buy side)" if up else "Laal (sell side)", 15))
    up = r["macd_hist"] > 0
    out.append(_factor("MACD", "up" if up else "down", "Momentum upar ki taraf" if up else "Momentum neeche ki taraf", 10))
    rsi = float(r["rsi"])
    note = ("overbought — upar thakaan aa sakti hai" if rsi >= 70 else "oversold — neeche se bounce aa sakta hai"
            if rsi <= 30 else "buyers mazboot" if rsi > 55 else "sellers mazboot" if rsi < 45 else "beech mein")
    out.append(_factor("RSI", "up" if rsi > 55 else "down" if rsi < 45 else "flat", f"{rsi:.0f} — {note}", 10))
    adx = float(r["adx"])
    out.append(_factor("Trend ki taakat", "flat",
                       f"ADX {adx:.0f} — {'mazboot trend' if adx >= 25 else 'trend ban raha hai' if adx >= 18 else 'sideways / chop'}"))
    atr = float(r["atr"])
    out.append(_factor("Volatility", "flat", f"Ek candle ausatan {_fmt(atr)} point hilti hai"))
    if oc and oc.get("available"):
        pcr = oc.get("pcr")
        side = "up" if pcr >= 1.2 else "down" if pcr <= 0.8 else "flat"
        out.append(_factor("Option chain", side,
                           f"PCR {pcr:.2f} · PE wall {oc.get('support_strike'):.0f} · CE wall "
                           f"{oc.get('resistance_strike'):.0f} · max pain {oc.get('max_pain'):.0f}"
                           if oc.get("support_strike") and oc.get("resistance_strike") else f"PCR {pcr:.2f}"))
    return out


def _bias(factors):
    total = sum(f["weight"] for f in factors) or 1
    score = round(100 * sum(f["weight"] * {"up": 1, "down": -1, "flat": 0}[f["side"]] for f in factors) / total)
    label = ("Tezi (strong bullish)" if score >= 50 else "Halki tezi" if score >= 15 else
             "Mandi (strong bearish)" if score <= -50 else "Halki mandi" if score <= -15 else "Sideways / mixed")
    return dict(score=score, label=label)


def _candle(r, prev):
    o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
    rng = max(h - l, 1e-9)
    body, upper, lower = abs(c - o) / rng, (h - max(o, c)) / rng, (min(o, c) - l) / rng
    po, pc = float(prev["open"]), float(prev["close"])
    if c > o and pc < po and c >= po and o <= pc:
        return dict(name="Bullish engulfing", side="up", text="Buyers ne pichli laal candle poori nigal li")
    if c < o and pc > po and c <= po and o >= pc:
        return dict(name="Bearish engulfing", side="down", text="Sellers ne pichli hari candle poori nigal li")
    if lower >= 0.55 and body <= 0.35:
        return dict(name="Lambi neeche wick", side="up", text="Neeche se tez kharidari aayi (rejection)")
    if upper >= 0.55 and body <= 0.35:
        return dict(name="Lambi upar wick", side="down", text="Upar se tez bikwali aayi (rejection)")
    if body <= 0.15:
        return dict(name="Doji", side="flat", text="Buyers-sellers barabar, faisla nahi hua")
    if body >= 0.65:
        side = "up" if c > o else "down"
        return dict(name="Mazboot hari candle" if side == "up" else "Mazboot laal candle", side=side,
                    text="Ek taraf ka saaf dabav")
    return dict(name="Aam candle", side="up" if c > o else "down" if c < o else "flat", text="Koi khaas ishara nahi")


def _levels(frame, price, oc, prev_close):
    r = frame.iloc[-1]
    today = frame[frame["date"] == r["date"]]
    raw = [("Aaj ka high", float(today["high"].max())), ("Aaj ka low", float(today["low"].min())),
           ("VWAP", r.get("vwap")), ("Kal ka high", r.get("pdh")), ("Kal ka low", r.get("pdl")),
           ("Kal ka close", prev_close), ("Opening range high", r.get("orh")),
           ("Opening range low", r.get("orl")), ("Noise top", r.get("noise_ub")), ("Noise bottom", r.get("noise_lb"))]
    if oc and oc.get("available"):
        raw += [("CE wall (OI)", oc.get("resistance_strike")), ("PE wall (OI)", oc.get("support_strike")),
                ("Max pain", oc.get("max_pain"))]
    rows = merge_levels([dict(name=n, price=round(float(v), 2)) for n, v in raw if v is not None and v == v])
    for x in rows:
        x["kind"] = "resistance" if x["price"] > price else "support"
    return rows


def _story(frame, price, pc):
    r = frame.iloc[-1]
    today = frame[frame["date"] == r["date"]]
    day_open, hi, lo = float(today["open"].iloc[0]), float(today["high"].max()), float(today["low"].min())
    out = []
    if pc is not None and pc == pc:
        gap = day_open - float(pc)
        kind = "gap-up" if gap > 0.001 * pc else "gap-down" if gap < -0.001 * pc else "flat"
        out.append(f"Market {kind} khula {_fmt(day_open)} par ({gap:+,.1f} point).")
    out.append(f"Din ka high {_fmt(hi)} ({today['high'].idxmax():%H:%M}), low {_fmt(lo)} ({today['low'].idxmin():%H:%M}).")
    pos = (price - lo) / max(hi - lo, 1e-9)
    where = "high ke paas" if pos >= 0.75 else "low ke paas" if pos <= 0.25 else "range ke beech mein"
    out.append(f"Abhi {_fmt(price)} — din ki {where}, open se {price - day_open:+,.1f} point.")
    last = today.tail(6)
    if len(last) >= 3:
        move = float(last["close"].iloc[-1] - last["open"].iloc[0])
        mins = len(last) * frame.attrs.get("bar_minutes", 5)
        out.append(f"Pichle {mins} minute mein {move:+,.1f} point.")
    return out


def _action(result, now, settings, market_open, exchange):
    nxt = next_check_time(now, settings, exchange) if market_open else None
    base = dict(next_check=nxt, score=result.get("score") or 0, setup=result.get("name"))
    if not market_open:
        return dict(base, verdict="CLOSED", title="Market band hai", why=["Naya trade market khulne par hi."])
    signal = result.get("signal")
    if signal in ("BUY_CE", "BUY_PE"):
        verdict = "CALL" if signal == "BUY_CE" else "PUT"
        why = [f"{result.get('name')} · score {result.get('score')}/100"]
        if result.get("sl_spot"):
            why.append(f"Index stop {_fmt(result['sl_spot'])}, target {_fmt(result['target_spot'])}")
        return dict(base, verdict=verdict, title=f"Bot rule: {verdict} signal bana hai", why=why)
    why = list(result.get("blocked_by") or ["Koi saaf setup nahi hai."])
    if nxt:
        why.append(f"Agla check {nxt} wali candle band hone par.")
    elif now.time() > _t(settings.get("entry_end")) and exchange != "MCX":
        why.append(f"Aaj nayi entry ka time ({settings.get('entry_end')}) nikal chuka hai.")
    return dict(base, verdict="WAIT", title="Ruko — abhi trade nahi", why=why)


def _scenarios(frame, price, levels, entry_open):
    r = frame.iloc[-1]
    ub, lb, vw = r.get("noise_ub"), r.get("noise_lb"), float(r["vwap"])
    out = []
    if not entry_open:
        out.append(dict(side="flat", when="Bot ke liye aaj ka mauka khatam",
                        then="Nayi entry band hai. Neeche ke levels sirf chart samajhne ke liye hain."))
    elif ub == ub and lb == lb:
        out.append(dict(side="up", when=f"Half-hour candle {_fmt(max(ub, vw))} ke upar band ho",
                        then="Bot CALL setup check karega (score aur 15-min trend bhi pass hone chahiye)."))
        out.append(dict(side="down", when=f"Half-hour candle {_fmt(min(lb, vw))} ke neeche band ho",
                        then="Bot PUT setup check karega (score aur 15-min trend bhi pass hone chahiye)."))
    above = [x for x in levels if x["price"] > price]
    below = [x for x in levels if x["price"] < price]
    if above:
        x = above[-1]
        out.append(dict(side="up", when=f"{x['name']} {_fmt(x['price'])} toote",
                        then=f"Agla rasta {_fmt(above[-2]['price'])} ({above[-2]['name']}) tak khulta hai."
                        if len(above) > 1 else "Upar koi nazdeeki rukawat nahi bachti."))
    if below:
        x = below[0]
        out.append(dict(side="down", when=f"{x['name']} {_fmt(x['price'])} toote",
                        then=f"Agla support {_fmt(below[1]['price'])} ({below[1]['name']})."
                        if len(below) > 1 else "Neeche koi nazdeeki support nahi bachta."))
    return out


def decode(symbol, frame, price, result, option_ctx, settings, market_open, exchange="NSE", official_close=None, signals=None):
    """frame = StrategyEngine.prepare() of CLOSED candles; price = latest traded price.
    signals = the chart's calculated markers / swing / trigger numbers (chart_signals), handed over so nothing is guessed."""
    r, prev = frame.iloc[-1], frame.iloc[-2]
    price = float(price or r["close"])
    now = clock.now()
    factors = _factors(r, price, option_ctx)
    bias = _bias(factors)
    # the exchange's previous close differs from the last candle's close; other sites use the former
    pc = official_close or r.get("prev_close")
    levels = _levels(frame, price, option_ctx, pc)
    action = _action(result, now, settings, market_open, exchange)
    change = price - float(pc) if pc is not None and pc == pc else None
    above = next((x for x in reversed(levels) if x["price"] > price), None)
    below = next((x for x in levels if x["price"] < price), None)
    headline = f"{symbol}: {bias['label']}."
    if above and below:
        headline += f" {_fmt(below['price'])} ({below['name']}) aur {_fmt(above['price'])} ({above['name']}) ke beech."
    return dict(symbol=symbol, price=round(price, 2), change=None if change is None else round(change, 2),
                change_pct=None if change is None else round(100 * change / float(pc), 2),
                candle_time=pd.Timestamp(frame.index[-1]).strftime("%H:%M"), updated=now.strftime("%H:%M:%S"),
                headline=headline, bias=bias, factors=factors,
                structure=timeframe_views(frame, frame.attrs.get("bar_minutes", 5)), candle=_candle(r, prev), levels=levels,
                story=_story(frame, price, pc), action=action, scenarios=_scenarios(frame, price, levels, action["next_check"] is not None),
                signals=signals)
