"""
Agent framework.

Each agent is a small specialist running on its own thread with its own clock:
    MarketDataAgent  -> live ticks (websocket) into a shared in-memory price cache
    ScannerAgent     -> scans the whole F&O + commodity universe, ranks movers
    SignalAgent      -> runs the strategy engine on the watchlist, proposes trades
    StrikeSelector   -> (called by SignalAgent) picks the best option contract
    RiskGuardian     -> manages open positions every second (SL / target / trail / broker SL)
    NotifierAgent    -> Telegram alerts from a queue (never blocks trading)

Why not an LLM in every agent? LLM calls take 1–5 s and can give a different answer
for the same input. Trade decisions must be fast and repeatable, so they are rules
that were backtested. The optional AI analyst only explains, it never decides.
"""
import logging
import threading
import time
from collections import deque

from app.utils import clock

logger = logging.getLogger(__name__)


class Agent:
    name = "agent"
    role = ""
    interval = 5.0          # seconds between ticks
    market_hours_only = False

    def __init__(self, ctx):
        self.ctx = ctx      # dict of shared components (api, settings, pm, bus ...)
        self.running = False
        self._thread = None
        self.last_run = None
        self.last_ms = None
        self.avg_ms = None
        self.runs = 0
        self.errors = 0
        self.last_error = None
        self.note = ""

    # -- lifecycle ------------------------------------------------------
    def start(self):
        if self.running:
            return
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"agent-{self.name}")
        self._thread.start()

    def stop(self):
        self.running = False

    def _loop(self):
        self.on_start()
        while self.running:
            t0 = time.perf_counter()
            try:
                if not self.market_hours_only or self.market_open():
                    self.tick()
                    self.runs += 1
                    self.last_error = None
            except Exception as e:
                self.errors += 1
                self.last_error = str(e)
                logger.exception(f"agent {self.name} error")
            ms = (time.perf_counter() - t0) * 1000
            self.last_ms = round(ms, 1)
            self.avg_ms = round(ms if self.avg_ms is None else 0.8 * self.avg_ms + 0.2 * ms, 1)
            self.last_run = clock.now().strftime("%H:%M:%S")
            # sleep in small steps so stop() is quick
            end = time.time() + max(0.05, self.interval - ms / 1000)
            while self.running and time.time() < end:
                time.sleep(max(0.0, min(0.2, end - time.time())))
        self.on_stop()

    # -- hooks ----------------------------------------------------------
    def on_start(self):
        pass

    def on_stop(self):
        pass

    def tick(self):
        raise NotImplementedError

    # -- helpers --------------------------------------------------------
    def market_open(self, exchange="NSE"):
        from app.market.universe import SESSIONS
        now = clock.now()
        if now.weekday() >= 5:
            return False
        a, b = SESSIONS.get(exchange, SESSIONS["NSE"])
        t = now.strftime("%H:%M")
        return a <= t <= b

    def status(self):
        return dict(name=self.name, role=self.role, running=self.running, interval=self.interval,
                    last_run=self.last_run, last_ms=self.last_ms, avg_ms=self.avg_ms, runs=self.runs,
                    errors=self.errors, last_error=self.last_error, note=self.note)


class Bus:
    """Tiny pub/sub so agents talk without knowing each other."""

    def __init__(self):
        self._subs = {}
        self.history = deque(maxlen=300)
        self._lock = threading.Lock()

    def subscribe(self, topic, fn):
        with self._lock:
            self._subs.setdefault(topic, []).append(fn)

    def publish(self, topic, payload=None):
        self.history.appendleft(dict(t=clock.now().strftime("%H:%M:%S"), topic=topic))
        for fn in list(self._subs.get(topic, [])) + list(self._subs.get("*", [])):
            try:
                fn(topic, payload)
            except Exception:
                logger.exception(f"bus handler failed for {topic}")
