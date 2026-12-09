"""
MarketDataAgent — live tick feed over Angel One SmartWebSocketV2.

Every tick is written into the wrapper's price cache, so get_ltp() for a
subscribed token becomes an in-memory read (~0 ms) instead of a REST call
(~300–800 ms + rate limits). If the socket is down, everything silently
falls back to REST polling, so trading never depends on the socket.

Limits (Angel forum): 1,000 token subscriptions per session, 3 sockets per client.
"""
import logging
import threading
import time

from app.agents.base import Agent

logger = logging.getLogger(__name__)

EXCH_TYPE = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5, "CDS": 13}
TYPE_EXCH = {v: k for k, v in EXCH_TYPE.items()}
MAX_TOKENS = 900


class MarketDataAgent(Agent):
    name = "market_data"
    role = "Live ticks (websocket) → shared price cache"
    interval = 2.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.ws = None
        self.ws_thread = None
        self.connected = False
        self.subscribed = set()     # (exchange, token)
        self.ticks = 0
        self.last_tick = None
        self._connecting = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    def wanted(self):
        api, S, pm = self.ctx["api"], self.ctx["settings"], self.ctx["pm"]
        out = set()
        for sym in S.get("watchlist") or []:
            try:
                ex, tok = api.price_ref(sym)
                out.add((ex, tok))
            except Exception:
                pass
        for p in pm.positions:
            out.add((p.get("exchange") or "NFO", str(p["symbol_token"])))
        for extra in self.ctx.get("extra_ticks", set()):
            out.add(extra)
        return set(list(out)[:MAX_TOKENS])

    def tick(self):
        api = self.ctx["api"]
        if getattr(api, "is_simulation", False):
            self.note = "Simulation market — prices are generated in memory (no socket needed)"
            return
        if not self.market_open("NSE") and not self.market_open("MCX"):
            self.note = f"Market closed — socket idle ({self.ticks} ticks this session)"
            if self.connected:
                self._close()
            return
        if not self.connected and not self._connecting:
            self._connect()
            return
        if self.connected:
            new = self.wanted() - self.subscribed
            if new:
                self._subscribe(new)
            age = (time.time() - self.last_tick) if self.last_tick else None
            self.note = (f"LIVE socket · {len(self.subscribed)} tokens · {self.ticks:,} ticks"
                         + (f" · last {age:.1f}s ago" if age is not None else ""))

    # ------------------------------------------------------------------
    def _connect(self):
        api = self.ctx["api"]
        creds = api.feed_credentials() if hasattr(api, "feed_credentials") else None
        if not creds or not creds.get("feed_token"):
            self.note = "No feed token — using REST polling"
            return
        try:
            from SmartApi.smartWebSocketV2 import SmartWebSocketV2
        except Exception as e:
            self.note = f"websocket lib missing ({e}) — REST polling"
            return
        self._connecting = True
        ws = SmartWebSocketV2(creds["auth_token"], creds["api_key"], creds["client_code"], creds["feed_token"],
                              max_retry_attempt=3, retry_strategy=1, retry_delay=5)

        def on_open(wsapp):
            self.connected = True
            self._connecting = False
            self.subscribed = set()
            logger.info("Websocket connected")

        def on_data(wsapp, msg):
            try:
                ex = TYPE_EXCH.get(int(msg.get("exchange_type", 0)))
                tok = str(msg.get("token"))
                div = 1e7 if ex == "CDS" else 100.0
                ltp = float(msg.get("last_traded_price", 0)) / div
                if ex and ltp > 0:
                    api.push_ltp(ex, tok, ltp)
                    candles = self.ctx.get("live_candles")
                    if candles is not None:  # file the tick by its EXCHANGE time (late ticks go to their own candle)
                        candles.add(ex, tok, ltp, msg.get("exchange_timestamp"))
                    self.ticks += 1
                    self.last_tick = time.time()
            except Exception:
                pass

        def on_error(*a):
            self.connected = False
            self._connecting = False
            self.note = f"Socket error {a[-1] if a else ''} — REST fallback"

        def on_close(*a):
            self.connected = False
            self._connecting = False

        ws.on_open, ws.on_data, ws.on_error, ws.on_close = on_open, on_data, on_error, on_close
        self.ws = ws
        self.ws_thread = threading.Thread(target=self._run_ws, daemon=True, name="ws-feed")
        self.ws_thread.start()
        self.note = "Connecting websocket…"

    def _run_ws(self):
        try:
            self.ws.connect()
        except Exception as e:
            self.note = f"Socket failed ({e}) — REST fallback"
        finally:
            self.connected = False
            self._connecting = False

    def _subscribe(self, items):
        groups = {}
        for ex, tok in items:
            if ex in EXCH_TYPE:
                groups.setdefault(EXCH_TYPE[ex], []).append(tok)
        token_list = [{"exchangeType": k, "tokens": v} for k, v in groups.items()]
        if not token_list:
            return
        try:
            self.ws.subscribe("bot-ltp", 1, token_list)  # mode 1 = LTP
            self.subscribed |= set(items)
        except Exception as e:
            self.note = f"subscribe failed: {e}"

    def _close(self):
        try:
            if self.ws:
                self.ws.close_connection()
        except Exception:
            pass
        self.connected = False
        self.subscribed = set()

    def on_stop(self):
        self._close()

    def status(self):
        s = super().status()
        s.update(connected=self.connected, tokens=len(self.subscribed), ticks=self.ticks)
        return s
