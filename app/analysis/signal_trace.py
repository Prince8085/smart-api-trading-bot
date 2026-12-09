"""
What the system actually recorded about a confirmed signal after it happened: when the scan finished, what the plan
priced the option at, and what the paper entry filled at. Read-only observer for the chart side panel.

Anything not seen here is shown as "Not recorded". Nothing is estimated.
"""
import json
import os
import threading

from app.analysis.chart_signals import NOT_RECORDED

FILE = os.path.join("logs", "signal_trace.jsonl")


class SignalTrace:
    def __init__(self, path=FILE):
        self.path = path
        self._rows = {}            # (symbol, bar_time) -> dict
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    r = json.loads(line)
                    self._rows[(r["symbol"], r["bar_time"])] = r
        except (OSError, ValueError, KeyError):
            pass

    def _save(self, row):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        except OSError:
            pass

    def observe(self, bot, pm_books):
        """Look at the bot's latest signals, scan timings and open/closed paper positions; remember what is new."""
        timing = (getattr(bot, "last_scan_timing", None) or {}).get("symbols", {})
        for sym, sig in list(bot.signals.items()):
            if sig.get("signal") not in ("BUY_CE", "BUY_PE") or not sig.get("bar_time"):
                continue
            key = (sym, sig["bar_time"])
            rec = timing.get(sym) or {}
            marks = rec.get("marks", {})
            plan = sig.get("trade_plan") or {}
            with self._lock:
                row = self._rows.get(key) or dict(symbol=sym, bar_time=sig["bar_time"], signal=sig["signal"])
                new = dict(row)
                if "scan_end" not in new and rec.get("end") and sig.get("scanned_at"):
                    new.update(scan_start=rec.get("start"), scan_end=rec.get("end"), scanned_at=sig.get("scanned_at"),
                               plan_ready=(marks.get("plan_ready") or {}).get("at"))
                if plan.get("valid") and "plan_option_ltp" not in new:
                    new.update(tradingsymbol=plan.get("tradingsymbol"), plan_option_ltp=plan.get("option_ltp"))
                for book, pm in pm_books:
                    for pos in list(getattr(pm, "positions", [])):
                        if pos.get("symbol") == sym and "entry_" + book not in new and pos.get("plan_option_ltp") is not None \
                                and str(pos.get("entry_time", ""))[:10] == str(sig["bar_time"])[:10]:
                            new["entry_" + book] = dict(time=pos.get("entry_time"), price=pos.get("entry_price"),
                                                        plan_option_ltp=pos.get("plan_option_ltp"), quote_price=pos.get("quote_price"),
                                                        quote_time=pos.get("quote_time"), quote_age_s=pos.get("quote_age_s"),
                                                        tradingsymbol=pos.get("tradingsymbol"))
                if new != row:
                    self._rows[key] = new
                    self._save(new)

    def lookup(self, symbol, bar_time):
        """Recorded facts for a marker as plain lines; every missing piece says NOT_RECORDED."""
        row = self._rows.get((symbol, str(bar_time)))
        out = dict(scan_end=NOT_RECORDED, scan_start=NOT_RECORDED, plan_price=NOT_RECORDED, entry=NOT_RECORDED, plan_to_entry=NOT_RECORDED)
        if not row:
            return out
        if row.get("scan_end"):
            out["scan_end"] = f"{row['scan_end']} (scan shuru {row.get('scan_start') or NOT_RECORDED}, plan taiyar {row.get('plan_ready') or NOT_RECORDED})"
            out["scan_start"] = row.get("scan_start") or NOT_RECORDED
        if row.get("plan_option_ltp") is not None:
            out["plan_price"] = f"{row.get('tradingsymbol')} plan me Rs {row['plan_option_ltp']:.2f}"
        for book in ("PAPER", "SHADOW"):
            e = row.get("entry_" + book)
            if e:
                chg = e["price"] - e["plan_option_ltp"]
                out["entry"] = (f"{book} entry {e['time']} par Rs {e['price']:.2f} (fresh quote Rs {e['quote_price']:.2f}, "
                                f"feed {e['quote_time'] or NOT_RECORDED}, {e['quote_age_s']}s purana)")
                out["plan_to_entry"] = f"plan Rs {e['plan_option_ltp']:.2f} -> entry Rs {e['price']:.2f}: {chg:+.2f} ({100 * chg / e['plan_option_ltp']:+.1f}%)"
                break
        return out
