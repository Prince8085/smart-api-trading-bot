"""
NotifierAgent — sends alerts to your Telegram from a queue (never slows trading).

Setup (2 min):
  1. Telegram mein @BotFather → /newbot → token milega.
  2. Apne bot ko koi bhi message bhejo, phir https://api.telegram.org/bot<TOKEN>/getUpdates
     kholo → "chat":{"id": ...} wala number = chat id.
  3. .env mein:  TELEGRAM_BOT_TOKEN=...   TELEGRAM_CHAT_ID=...
"""
import logging
import os
import queue
import time

import requests

from app.agents.base import Agent

logger = logging.getLogger(__name__)

SEND_LEVELS = {"trade", "loss", "error", "signal"}


class NotifierAgent(Agent):
    name = "notifier"
    role = "Telegram alerts: signals, entries, exits, errors, daily summary"
    interval = 1.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self.q = queue.Queue(maxsize=200)
        self.sent = 0
        self.failed = 0
        self._summary_day = None
        ctx["pm"].listeners.append(self.on_event)

    def configured(self):
        return bool(self.token and self.chat_id)

    def enabled(self):
        return self.configured() and self.ctx["settings"].get("telegram_alerts")

    def on_event(self, level, msg):
        if level in SEND_LEVELS and self.enabled():
            icon = {"trade": "🟢", "loss": "🔴", "error": "⚠️", "signal": "📡"}.get(level, "ℹ️")
            mode = "PAPER" if self.ctx["pm"].paper_trading else "LIVE"
            self.send(f"{icon} [{mode}] {msg}")

    def send(self, text):
        try:
            self.q.put_nowait(text)
        except queue.Full:
            pass

    def tick(self):
        if not self.configured():
            self.note = "Not configured — add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to .env"
            return
        self._daily_summary()
        while not self.q.empty():
            text = self.q.get_nowait()
            try:
                r = requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                                  json={"chat_id": self.chat_id, "text": text[:3900]}, timeout=8)
                if r.status_code == 200:
                    self.sent += 1
                else:
                    self.failed += 1
                    self.note = f"Telegram error {r.status_code}"
                if r.status_code == 429:
                    time.sleep(3)
            except Exception as e:
                self.failed += 1
                self.note = f"Telegram unreachable: {e.__class__.__name__}"
        if not self.note.startswith("Telegram"):
            self.note = f"Ready · {self.sent} sent"

    def _daily_summary(self):
        from app.utils import clock
        now = clock.now()
        if now.weekday() >= 5 or now.strftime("%H:%M") < "15:35" or self._summary_day == now.date():
            return
        self._summary_day = now.date()
        s = self.ctx["pm"].summary()
        if s["trades_today"] or self.enabled():
            self.send(f"📊 Day summary {now:%d %b}: {s['trades_today']} trades, {s['wins_today']} won, "
                      f"net ₹{s['realized_pnl']:+,.0f}" + (f" · halted: {s['halted_reason']}" if s["halted_reason"] else ""))

    def test(self):
        if not self.configured():
            return False, "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing in .env"
        try:
            r = requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                              json={"chat_id": self.chat_id, "text": "✅ Options Desk bot connected"}, timeout=8)
            return r.status_code == 200, f"HTTP {r.status_code}"
        except Exception as e:
            return False, str(e)

    def status(self):
        s = super().status()
        s.update(configured=self.configured(), sent=self.sent, failed=self.failed)
        return s
