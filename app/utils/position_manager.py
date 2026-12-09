"""
Position & risk manager.

What changed vs the old version (each one was a real money-losing bug):
  * Market-hours check was a no-op (`pass`) -> bot could enter at 3:25 PM or at night.
  * Daily P&L never reset -> after one bad day the bot stayed halted forever (or never halted).
  * Live SELL failure was ignored and the position was marked closed -> naked open position.
  * Fixed ATR=20 (spot points) was used as an *option premium* stop -> random stops.
  * No trade limits, no cooldown after loss, no persistence across restarts.
New: structure-based stops, breakeven, partial booking, trailing, time-stop,
spot-invalidation exit, daily limits, charges estimate, journal CSV, state file.
"""
import csv
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, time as dtime

from app.utils import clock
from app.utils.entry_quote import fresh_entry_quote

logger = logging.getLogger(__name__)

STATE_DIR = os.environ.get("BOT_STATE_DIR", "state")
STATE_FILE = os.path.join(STATE_DIR, "positions.json")
JOURNAL_FILE = os.path.join(STATE_DIR, "trade_journal.csv")
JOURNAL_COLS = ["date", "symbol", "tradingsymbol", "direction", "setup", "score", "qty", "entry_time", "entry",
                "exit_time", "exit", "gross_pnl", "charges", "net_pnl", "r_multiple", "exit_reason", "mode"]


def _t(s):
    hh, mm = s.split(":")
    return dtime(int(hh), int(mm))


def estimate_charges(buy_value, sell_value, orders=2):
    """Approx Indian option-buying charges (brokerage ₹20/order, STT 0.1% sell, exch 0.0353%, GST 18%, SEBI, stamp)."""
    brokerage = 20.0 * orders
    stt = 0.001 * sell_value
    exch = 0.000353 * (buy_value + sell_value)
    sebi = 0.000001 * (buy_value + sell_value)
    stamp = 0.00003 * buy_value
    gst = 0.18 * (brokerage + exch + sebi)
    return round(brokerage + stt + exch + sebi + stamp + gst, 2)


class PositionManager:
    def __init__(self, api, settings, paper_trading=True, state_dir=None, label=""):
        self.api = api
        self.label = label                     # e.g. "SHADOW" for the shadow book
        self.capital_override = None           # shadow book measures the strategy on a fixed notional capital
        self.state_dir = state_dir or STATE_DIR
        self.state_file = os.path.join(self.state_dir, "positions.json")
        self.journal_file = os.path.join(self.state_dir, "trade_journal.csv")
        self.settings = settings
        self.paper_trading = paper_trading
        self._lock = threading.RLock()
        self.positions = []
        self.closed_today = []
        self.day = None
        self.realized_pnl = 0.0
        self.consecutive_losses = 0
        self.last_loss_at = None
        self.halted_reason = None
        self.events = deque(maxlen=200)
        self.listeners = []          # e.g. Telegram notifier: fn(level, msg)
        self._last_sl_check = 0.0
        os.makedirs(self.state_dir, exist_ok=True)
        self._load()
        self._roll_day()

    # ------------------------------------------------------------ persistence
    def _load(self):
        try:
            if os.path.exists(self.state_file):
                with open(self.state_file, "r", encoding="utf-8") as f:
                    s = json.load(f)
                self.day = s.get("day")
                self.positions = s.get("positions", [])
                self.closed_today = s.get("closed_today", [])
                self.realized_pnl = float(s.get("realized_pnl", 0))
                self.consecutive_losses = int(s.get("consecutive_losses", 0))
                self.last_loss_at = s.get("last_loss_at")
                self.halted_reason = s.get("halted_reason")
                if self.positions:
                    self.event("warn", f"Restored {len(self.positions)} open position(s) from last run — verify with broker!")
        except Exception as e:
            logger.error(f"State load failed: {e}")

    def _save(self):
        try:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(day=self.day, positions=self.positions, closed_today=self.closed_today,
                               realized_pnl=self.realized_pnl, consecutive_losses=self.consecutive_losses,
                               last_loss_at=self.last_loss_at, halted_reason=self.halted_reason), f, indent=1, default=str)
            os.replace(tmp, self.state_file)
        except Exception as e:
            logger.error(f"State save failed: {e}")

    def _journal(self, rec):
        new = not os.path.exists(self.journal_file)
        with open(self.journal_file, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=JOURNAL_COLS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(rec)

    def read_journal(self, limit=500):
        if not os.path.exists(self.journal_file):
            return []
        with open(self.journal_file, "r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        return rows[-limit:]

    def event(self, level, msg):
        if self.label:
            msg = f"[{self.label}] {msg}"
        self.events.appendleft({"t": clock.now().strftime("%H:%M:%S"), "level": level, "msg": msg})
        getattr(logger, {"warn": "warning", "error": "error"}.get(level, "info"))(msg)
        for fn in list(self.listeners):
            try:
                fn(level, msg)
            except Exception:
                logger.exception("event listener failed")

    # ------------------------------------------------------------ day roll
    def _roll_day(self):
        today = clock.now().date().isoformat()
        if self.day != today:
            if self.positions:
                self.event("warn", "New day but positions still open from previous day — check broker!")
            self.day = today
            self.closed_today = []
            self.realized_pnl = 0.0
            self.consecutive_losses = 0
            self.last_loss_at = None
            self.halted_reason = None
            self._save()

    # ------------------------------------------------------------ gates
    def square_off_for(self, exchange):
        from app.market.universe import SESSIONS
        if exchange == "MCX":
            hh, mm = map(int, SESSIONS["MCX"][1].split(":"))
            return dtime(hh - 1 if mm < 30 else hh, (mm + 30) % 60)  # 30 min before MCX close
        return _t(self.settings.get("square_off_time"))

    def is_trading_allowed(self, exchange="NSE"):
        from app.market.universe import SESSIONS
        S = self.settings
        with self._lock:
            self._roll_day()
            now = clock.now()
            cap = self.capital_override or S.get("capital")
            if self.halted_reason:
                return False, self.halted_reason
            if now.weekday() >= 5:
                return False, "Weekend — market closed"
            a, b = SESSIONS.get(exchange, SESSIONS["NSE"])
            if not (_t(a) <= now.time() <= _t(b)):
                return False, f"{exchange} market closed ({a}–{b})"
            if now.time() >= self.square_off_for(exchange):
                return False, "After square-off time"
            if self.positions:
                return False, "A position is already open (1 at a time)"
            if len(self.closed_today) >= S.get("max_trades_per_day"):
                return False, f"Max {S.get('max_trades_per_day')} trades/day reached"
            if self.realized_pnl <= -cap * S.get("max_daily_loss_pct") / 100:
                self.halted_reason = f"Daily loss limit hit (₹{self.realized_pnl:,.0f}) — done for today"
                self._save()
                return False, self.halted_reason
            lock = S.get("daily_profit_lock_pct")
            if lock and self.realized_pnl >= cap * lock / 100:
                return False, f"Daily profit target locked (₹{self.realized_pnl:,.0f}) — protect gains"
            if self.consecutive_losses >= S.get("max_consecutive_losses"):
                self.halted_reason = f"{self.consecutive_losses} losses in a row — done for today"
                self._save()
                return False, self.halted_reason
            if self.last_loss_at and S.get("cooldown_after_loss_min"):
                mins = (now - datetime.fromisoformat(self.last_loss_at)).total_seconds() / 60
                if mins < S.get("cooldown_after_loss_min"):
                    return False, f"Cooldown after loss ({S.get('cooldown_after_loss_min') - mins:.0f} min left)"
            return True, "OK"

    # ------------------------------------------------------------ open
    def open_position(self, trade, signal=None, manual=False):
        with self._lock:
            exch = trade.get("exchange") or "NFO"
            und_exch = "MCX" if exch == "MCX" else "NSE"
            ok, reason = self.is_trading_allowed(und_exch)
            if not ok and not (manual and reason.startswith("Cooldown")):
                return {"status": "REJECTED", "reason": reason}
            if not trade.get("valid"):
                return {"status": "REJECTED", "reason": trade.get("reason")}
            if not self.paper_trading and exch == "MCX":
                return {"status": "REJECTED", "reason": "LIVE MCX orders are disabled: MCX lot/price-multiplier rules differ "
                                                        "per commodity and are not verified yet. Use PAPER for MCX."}
            qty = int(trade["quantity"])
            entry = float(trade["option_ltp"])
            order_id = None
            fill_info = {}
            if not self.paper_trading:
                res = self.api.place_order(trade["tradingsymbol"], trade["symbol_token"], "BUY", qty, exchange=exch,
                                           product="CARRYFORWARD" if exch == "MCX" else "INTRADAY")
                if res.get("status") != "SUCCESS":
                    self.event("error", f"BUY failed {trade['tradingsymbol']}: {res.get('message')}")
                    return {"status": "FAILED", "reason": res.get("message")}
                order_id = res["order_id"]
                fill = self._await_fill(order_id)
                if fill["filled_qty"] <= 0:
                    self.api.cancel_order(order_id)
                    self.event("warn", f"BUY not filled in time — cancelled ({fill['status']})")
                    return {"status": "FAILED", "reason": f"Order not filled ({fill['status']} {fill.get('text', '')})"}
                if fill["status"] != "complete":
                    self.api.cancel_order(order_id)  # cancel rest, keep partial
                qty = fill["filled_qty"]
                entry = fill["avg_price"] or entry
            else:
                # paper fill = the contract's latest quote read NOW, never the price remembered from plan time
                fq = fresh_entry_quote(self.api, trade)
                if not fq["ok"]:
                    self.event("warn", f"PAPER entry skipped: {fq['reason']}")
                    return {"status": "REJECTED", "reason": fq["reason"], "code": fq["code"]}
                plan_price = entry
                sl_p, tgt_p = trade.get("premium_sl"), trade.get("premium_target")
                if sl_p and fq["price"] <= float(sl_p):
                    msg = f"{trade['tradingsymbol']}: price ₹{fq['price']:.2f} is already at/below the plan SL ₹{float(sl_p):.2f}"
                    self.event("warn", f"PAPER entry skipped: {msg}")
                    return {"status": "REJECTED", "reason": msg, "code": "price_beyond_plan_sl"}
                if tgt_p and fq["price"] >= float(tgt_p):
                    msg = f"{trade['tradingsymbol']}: price ₹{fq['price']:.2f} is already at/above the plan target ₹{float(tgt_p):.2f}"
                    self.event("warn", f"PAPER entry skipped: {msg}")
                    return {"status": "REJECTED", "reason": msg, "code": "price_beyond_plan_target"}
                entry = round(fq["price"] * 1.003, 2)  # model slippage in paper mode
                fill_info = dict(plan_option_ltp=plan_price, quote_price=fq["price"], quote_time=fq["quote_time"],
                                 quote_age_s=fq["age_s"])

            r_unit = max(0.05, entry - float(trade["premium_sl"])) if trade.get("premium_sl") else entry * 0.2
            # SMART plans carry a repriced target (premium when spot hits target); fixed plans use R:R
            tgt = float(trade["premium_target"]) if trade.get("premium_target") and trade.get("selection") else \
                entry + self.settings.get("reward_risk") * r_unit
            tgt = max(tgt, entry + r_unit)
            sig = signal or {}
            pos = dict(
                id=f"{int(time.time() * 1000)}", symbol=trade["symbol"], direction=trade["direction"],
                option_type=trade["option_type"], strike=trade["strike"], tradingsymbol=trade["tradingsymbol"],
                symbol_token=trade["symbol_token"], lot_size=trade["lot_size"], quantity=qty, initial_qty=qty,
                exchange=exch, tick_size=float(trade.get("tick_size") or 0.05), spot_target=trade.get("spot_target"),
                sl_order_id=None, sl_order_trigger=None,
                entry_price=entry, current_price=entry, peak_price=entry, stop_loss=round(entry - r_unit, 2),
                initial_sl=round(entry - r_unit, 2), target_price=round(tgt, 2),
                r_unit=round(r_unit, 2), prem_atr=round(max(0.05, (sig.get("atr") or 0) * trade.get("delta", 0.5)), 2),
                spot_sl=trade.get("spot_sl"), entry_spot=trade.get("spot_price"),
                setup=sig.get("setup") or ("manual" if manual else ""), score=sig.get("score"),
                entry_time=clock.now().isoformat(timespec="seconds"), breakeven_done=False, partial_done=False,
                booked_pnl=0.0, booked_value=0.0, order_id=order_id, paper=self.paper_trading, exit_pending=False,
                **fill_info,
            )
            self.positions.append(pos)
            if not self.paper_trading and self.settings.get("broker_sl"):
                self._place_broker_sl(pos)
            self._save()
            if fill_info:
                self.event("info", f"{pos['tradingsymbol']}: plan price ₹{fill_info['plan_option_ltp']:.2f}, fresh quote "
                                   f"₹{fill_info['quote_price']:.2f} (feed {fill_info['quote_time']}, {fill_info['quote_age_s']}s old)")
            self.event("trade", f"{'PAPER' if self.paper_trading else 'LIVE'} BUY {pos['tradingsymbol']} x{qty} @ ₹{entry:.2f} | "
                                f"SL ₹{pos['stop_loss']:.2f} | TGT ₹{pos['target_price']:.2f} | {pos['setup']}"
                                + (" | broker SL ✓" if pos.get("sl_order_id") else ""))
            return {"status": "SUCCESS", "position": pos}

    # ------------------------------------------------------------ broker-side SL (LIVE only)
    def _product(self, pos):
        return "CARRYFORWARD" if pos.get("exchange") == "MCX" else "INTRADAY"

    def _place_broker_sl(self, pos):
        res = self.api.place_sl_order(pos["tradingsymbol"], pos["symbol_token"], pos["quantity"], pos["stop_loss"],
                                      exchange=pos.get("exchange", "NFO"), tick=pos.get("tick_size", 0.05),
                                      buffer_pct=self.settings.get("sl_limit_buffer_pct"), product=self._product(pos))
        if res.get("status") == "SUCCESS":
            pos["sl_order_id"] = res["order_id"]
            pos["sl_order_trigger"] = res.get("trigger")
        else:
            self.event("error", f"Broker SL NOT placed for {pos['tradingsymbol']}: {res.get('message')} — bot is watching SL itself")

    def _sync_broker_sl(self, pos):
        """Raise the resting SL order when our stop trails up (only on meaningful moves to save API calls)."""
        if not pos.get("sl_order_id"):
            return
        new, old = pos["stop_loss"], pos.get("sl_order_trigger") or 0
        if new <= old + max(pos.get("tick_size", 0.05), old * 0.01):
            return
        res = self.api.modify_sl_order(pos["sl_order_id"], pos["tradingsymbol"], pos["symbol_token"], pos["quantity"], new,
                                       exchange=pos.get("exchange", "NFO"), tick=pos.get("tick_size", 0.05),
                                       buffer_pct=self.settings.get("sl_limit_buffer_pct"), product=self._product(pos))
        if res.get("status") == "SUCCESS":
            pos["sl_order_trigger"] = res.get("trigger", new)
        else:
            self.event("warn", f"Broker SL modify failed ({res.get('message')}) — old SL {old} still resting")

    def _broker_sl_filled(self, pos):
        """True (and fill price) if the exchange already executed our resting SL order."""
        if not pos.get("sl_order_id"):
            return False, None
        st = self.api.order_status(pos["sl_order_id"])
        if st["status"] == "complete":
            return True, st.get("avg_price") or pos["stop_loss"]
        if st["status"] in ("rejected", "cancelled"):
            self.event("warn", f"Broker SL for {pos['tradingsymbol']} is {st['status']} ({st.get('text', '')}) — re-placing")
            pos["sl_order_id"] = None
            self._place_broker_sl(pos)
        return False, None

    def _cancel_broker_sl(self, pos):
        """Before a software exit: pull the resting SL so we don't double-sell. Returns fill price if it had already fired."""
        if not pos.get("sl_order_id"):
            return None
        filled, px = self._broker_sl_filled(pos)
        if filled:
            return px
        self.api.cancel_order(pos["sl_order_id"], variety="STOPLOSS")
        st = self.api.order_status(pos["sl_order_id"])  # race: it may have filled while cancelling
        if st["status"] == "complete":
            return st.get("avg_price") or pos["stop_loss"]
        pos["sl_order_id"] = None
        return None

    def _await_fill(self, order_id, timeout=10):
        t0 = time.time()
        st = {"status": "unknown", "filled_qty": 0, "avg_price": 0}
        while time.time() - t0 < timeout:
            st = self.api.order_status(order_id)
            if st["status"] in ("complete", "rejected", "cancelled"):
                return st
            time.sleep(1.0)
        return st

    # ------------------------------------------------------------ manage
    def update(self):
        """Call every few seconds. Manages SL/target/trailing/time exits."""
        out = []
        S = self.settings
        with self._lock:
            self._roll_day()
            now = clock.now()
            check_broker = (not self.paper_trading) and time.time() - self._last_sl_check >= 5
            if check_broker:
                self._last_sl_check = time.time()
            for pos in list(self.positions):
                exch = pos.get("exchange", "NFO")
                if check_broker and not pos.get("paper") and pos.get("sl_order_id"):
                    filled, px = self._broker_sl_filled(pos)
                    if filled:
                        out.append(self._record_broker_exit(pos, px))
                        continue
                ltp = self.api.get_ltp(pos["tradingsymbol"], exch, token=pos["symbol_token"]) or pos["current_price"]
                pos["current_price"] = ltp
                pos["peak_price"] = max(pos["peak_price"], ltp)
                R = pos["r_unit"]
                gain_r = (ltp - pos["entry_price"]) / R if R else 0
                pos["unrealized"] = round((ltp - pos["entry_price"]) * pos["quantity"], 2)
                pos["r_now"] = round(gain_r, 2)

                # breakeven
                be = S.get("breakeven_at_r")
                if be and not pos["breakeven_done"] and gain_r >= be:
                    pos["stop_loss"] = max(pos["stop_loss"], round(pos["entry_price"] * 1.005, 2))
                    pos["breakeven_done"] = True
                    self.event("info", f"{pos['tradingsymbol']}: SL moved to cost (+{be}R reached)")
                # partial booking
                pe = S.get("partial_exit_at_r")
                lots_now = pos["quantity"] // max(1, pos["lot_size"])
                if pe and not pos["partial_done"] and gain_r >= pe and lots_now >= 2:
                    half = (lots_now // 2) * pos["lot_size"]
                    if self._exit_qty(pos, half, ltp, f"Partial booking at {pe}R"):
                        pos["partial_done"] = True
                # trailing (only after breakeven)
                mode = S.get("trail_mode")
                if mode != "off" and pos["breakeven_done"]:
                    if mode == "pct":
                        tsl = pos["peak_price"] * (1 - S.get("trail_pct") / 100)
                    else:
                        tsl = pos["peak_price"] - S.get("trail_atr_mult") * max(pos["prem_atr"], R * 0.5)
                    tsl = round(tsl, 2)
                    if tsl > pos["stop_loss"]:
                        pos["stop_loss"] = tsl
                if not pos.get("paper"):
                    self._sync_broker_sl(pos)

                reason = None
                if ltp >= pos["target_price"]:
                    reason = f"Target hit ₹{ltp:.2f}"
                elif ltp <= pos["stop_loss"]:
                    reason = ("Trailing SL" if pos["breakeven_done"] else "Stop-loss") + f" hit ₹{ltp:.2f}"
                else:
                    spot_sl, spot_tgt = pos.get("spot_sl"), pos.get("spot_target")
                    if spot_sl or spot_tgt:
                        spot = self.api.get_ltp(pos["symbol"], "NSE")
                        ce = pos["option_type"] == "CE"
                        if spot and spot_sl and ((ce and spot < spot_sl) or (not ce and spot > spot_sl)):
                            reason = f"Setup invalidated (spot {spot:.1f} crossed {spot_sl:.1f})"
                        elif spot and spot_tgt and ((ce and spot >= spot_tgt) or (not ce and spot <= spot_tgt)):
                            reason = f"Spot target {spot_tgt:.1f} reached (option ₹{ltp:.2f})"
                    held = (now - datetime.fromisoformat(pos["entry_time"])).total_seconds() / 60
                    pos["held_min"] = round(held, 1)
                    if not reason and held >= S.get("max_hold_minutes") and gain_r < 0.5:
                        reason = f"Time stop ({S.get('max_hold_minutes')} min, not moving)"
                    if not reason and now.time() >= self.square_off_for("MCX" if exch == "MCX" else "NSE"):
                        reason = "Intraday square-off"
                if reason:
                    out.append(self.close_position(pos["id"], reason, ltp))
            self._save()
        return out

    def _exit_qty(self, pos, qty, ltp, reason):
        price = ltp
        if not pos.get("paper", self.paper_trading):
            fired = self._cancel_broker_sl(pos)
            if fired is not None:  # exchange SL already sold the full quantity
                qty = pos["quantity"]
                res = fired
                reason = f"Broker SL filled ₹{fired:.2f}"
            else:
                res = self._sell_with_retry(pos, qty)
            if not res:
                pos["exit_pending"] = True
                self.event("error", f"EXIT FAILED for {pos['tradingsymbol']} x{qty} — EXIT MANUALLY IN ANGEL ONE APP!")
                if self.settings.get("broker_sl") and not pos.get("sl_order_id"):
                    self._place_broker_sl(pos)  # keep protection while the human acts
                return False
            price = res
            if pos["quantity"] - qty > 0 and self.settings.get("broker_sl"):
                pos["quantity"] -= qty  # re-protect the remaining quantity
                self._place_broker_sl(pos)
                pos["quantity"] += qty
        else:
            price = round(ltp * 0.997, 2)
        pos["booked_pnl"] += (price - pos["entry_price"]) * qty
        pos["booked_value"] += price * qty
        pos["quantity"] -= qty
        self.event("trade" if price >= pos["entry_price"] else "loss", f"SELL {pos['tradingsymbol']} x{qty} @ ₹{price:.2f} — {reason}")
        return True

    def _sell_with_retry(self, pos, qty):
        for slip in (1.0, 2.5, 5.0):
            res = self.api.place_order(pos["tradingsymbol"], pos["symbol_token"], "SELL", qty, slippage_pct=slip,
                                       exchange=pos.get("exchange", "NFO"), product=self._product(pos))
            if res.get("status") == "SUCCESS":
                fill = self._await_fill(res["order_id"], timeout=8)
                if fill["status"] == "complete":
                    return fill["avg_price"] or res.get("price")
                self.api.cancel_order(res["order_id"])
            self.event("warn", f"SELL retry for {pos['tradingsymbol']} (slippage {slip}%)")
        return None

    def close_position(self, pos_id=None, reason="Manual exit", ltp=None):
        with self._lock:
            pos = next((p for p in self.positions if pos_id in (None, p["id"])), None)
            if not pos:
                return {"status": "NO_POSITION"}
            ltp = ltp or self.api.get_ltp(pos["tradingsymbol"], pos.get("exchange", "NFO"), token=pos["symbol_token"]) \
                or pos["current_price"]
            if pos["quantity"] > 0 and not self._exit_qty(pos, pos["quantity"], ltp, reason):
                self._save()
                return {"status": "EXIT_FAILED", "reason": "Broker exit failed — exit manually"}
            return self._finalize(pos, reason)

    def _record_broker_exit(self, pos, px):
        with self._lock:
            qty = pos["quantity"]
            pos["booked_pnl"] += (px - pos["entry_price"]) * qty
            pos["booked_value"] += px * qty
            pos["quantity"] = 0
            pos["sl_order_id"] = None
            self.event("loss" if px < pos["entry_price"] else "trade", f"Broker SL executed {pos['tradingsymbol']} x{qty} @ ₹{px:.2f}")
            return self._finalize(pos, f"Broker SL filled ₹{px:.2f}")

    def _finalize(self, pos, reason):
        with self._lock:
            buy_val = pos["entry_price"] * pos["initial_qty"]
            orders = 2 + (1 if pos["partial_done"] else 0)
            charges = estimate_charges(buy_val, pos["booked_value"], orders)
            gross = round(pos["booked_pnl"], 2)
            net = round(gross - charges, 2)
            exit_avg = pos["booked_value"] / max(1, pos["initial_qty"])
            r_mult = round(gross / (pos["r_unit"] * pos["initial_qty"]), 2) if pos["r_unit"] else 0
            rec = dict(date=self.day, symbol=pos["symbol"], tradingsymbol=pos["tradingsymbol"], direction=pos["direction"],
                       setup=pos["setup"], score=pos["score"], qty=pos["initial_qty"], entry_time=pos["entry_time"],
                       entry=pos["entry_price"], exit_time=clock.now().isoformat(timespec="seconds"), exit=round(exit_avg, 2),
                       gross_pnl=gross, charges=charges, net_pnl=net, r_multiple=r_mult, exit_reason=reason,
                       mode="PAPER" if pos["paper"] else "LIVE")
            self.positions.remove(pos)
            self.closed_today.append(rec)
            self.realized_pnl = round(self.realized_pnl + net, 2)
            if net < 0:
                self.consecutive_losses += 1
                self.last_loss_at = clock.now().isoformat(timespec="seconds")
            else:
                self.consecutive_losses = 0
            self._journal(rec)
            self._save()
            self.event("trade" if net >= 0 else "loss",
                       f"CLOSED {pos['tradingsymbol']} | {reason} | Net ₹{net:+,.2f} ({r_mult:+.2f}R) | Day ₹{self.realized_pnl:+,.2f}")
            return {"status": "CLOSED", "trade": rec}

    def close_all(self, reason="Emergency exit"):
        return [self.close_position(p["id"], reason) for p in list(self.positions)]

    def resume_trading(self):
        with self._lock:
            self.halted_reason = None
            self.consecutive_losses = 0
            self.last_loss_at = None
            self._save()
            self.event("info", "Trading manually resumed for today")

    def summary(self):
        with self._lock:
            self._roll_day()
            unreal = sum(p.get("unrealized", 0) for p in self.positions)
            wins = [t for t in self.closed_today if float(t["net_pnl"]) > 0]
            return dict(
                paper_trading=self.paper_trading, capital=self.capital_override or self.settings.get("capital"),
                realized_pnl=round(self.realized_pnl, 2), unrealized_pnl=round(unreal, 2),
                day_pnl=round(self.realized_pnl + unreal, 2), trades_today=len(self.closed_today),
                wins_today=len(wins), consecutive_losses=self.consecutive_losses, halted_reason=self.halted_reason,
                positions=self.positions, closed_today=self.closed_today[::-1], events=list(self.events)[:60],
            )
