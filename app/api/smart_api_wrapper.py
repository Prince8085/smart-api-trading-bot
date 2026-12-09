"""
Angel One SmartAPI wrapper — hardened.

Fixes vs old version:
  * Secrets no longer dumped to logs (SmartApi's logzero logged JWT + API key on every error).
  * Candle timestamps converted to naive IST (were tz-aware -> date/time math bugs).
  * Lot sizes / tokens always from scrip master (old hard-coded 25/15 lots were wrong; NIFTY=65, BANKNIFTY=30 now).
  * No fake fallback prices (old code used ₹25,000 spot / mock "99999" token — dangerous in live mode).
  * Batched live quotes (OI, depth) for option chain; LTP cache to avoid rate limits.
  * Auto re-login when session expires; order status check after placing orders.
"""
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timedelta

import pandas as pd
import pyotp
import requests

from app.utils import scan_timing

logger = logging.getLogger(__name__)

# --- silence SmartApi's internal logger which prints Authorization headers & API key ---
try:
    import logzero
    logzero.loglevel(logging.CRITICAL)
except Exception:
    pass

from SmartApi import SmartConnect  # noqa: E402

SCRIP_MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
SCRIP_MASTER_FILE = "scrip_master.json"
INDEX_TOKENS = {
    "NIFTY": ("99926000", "Nifty 50"),
    "BANKNIFTY": ("99926009", "Nifty Bank"),
    "FINNIFTY": ("99926037", "Nifty Fin Service"),
    "MIDCPNIFTY": ("99926074", "NIFTY MID SELECT"),
}
MAX_DAYS = {"ONE_MINUTE": 30, "THREE_MINUTE": 60, "FIVE_MINUTE": 100, "TEN_MINUTE": 100,
            "FIFTEEN_MINUTE": 200, "THIRTY_MINUTE": 200, "ONE_HOUR": 400, "ONE_DAY": 2000}
BAR_MINUTES = {"ONE_MINUTE": 1, "THREE_MINUTE": 3, "FIVE_MINUTE": 5, "TEN_MINUTE": 10,
               "FIFTEEN_MINUTE": 15, "THIRTY_MINUTE": 30, "ONE_HOUR": 60}


def round_tick(x, tick=0.05):
    return round(round(x / tick) * tick, 2)


def _used_by_bot(r):
    """Scrip master has ~2 lakh rows; keep only what the bot trades (Render free has 512 MB)."""
    seg = r.get("exch_seg")
    if seg == "NSE":
        return str(r.get("symbol", "")).endswith("-EQ")
    if seg == "CDS":
        return r.get("instrumenttype") == "FUTCUR"
    return seg in ("NFO", "BFO", "MCX")


class SmartAPIWrapper:
    is_simulation = False

    def __init__(self, api_key, secret_key, client_code, password=None, totp_secret=None, totp=None):
        self.api_key = api_key
        self.client_code = client_code
        self.password = password
        self.totp_secret = totp_secret
        self.static_totp = totp
        # library default is 7 s; Angel's TLS handshake alone has been seen to take longer
        self.smart_api = SmartConnect(api_key=api_key, timeout=12) if api_key else None
        self.session_token = None
        self.refresh_token = None
        self.feed_token = None
        self.user_name = None
        self.login_day = None
        self.last_error = None
        self._lock = threading.RLock()
        self._sm = None  # scrip master DataFrame
        self._opt = None  # NFO options subset
        self._ltp_cache = {}
        self._last_call = 0.0
        self._rate_lock = threading.Lock()
        if self.configured():
            self.login()
        else:
            self.last_error = "Angel One credentials missing in .env"
            logger.warning(self.last_error)

    # ------------------------------------------------------------------ auth
    def configured(self):
        dummy = {"", "angleone", "angelone", "your_client_code", "client_code", "clientcode"}
        return bool(self.api_key and self.client_code and self.client_code.lower() not in dummy and self.password)

    def connected(self):
        return self.session_token is not None

    def login(self):
        with self._lock:
            try:
                totp = pyotp.TOTP(self.totp_secret).now() if self.totp_secret else self.static_totp
                if not totp:
                    self.last_error = "TOTP_SECRET missing in .env"
                    logger.error(self.last_error)
                    return False
                data = self.smart_api.generateSession(self.client_code, self.password, totp)
                if data and data.get("status"):
                    self.session_token = data["data"]["jwtToken"]
                    self.refresh_token = data["data"]["refreshToken"]
                    self.feed_token = self.smart_api.getfeedToken()
                    prof = self.smart_api.getProfile(self.refresh_token) or {}
                    self.user_name = (prof.get("data") or {}).get("name", "User")
                    self.login_day = datetime.now().date()
                    self.last_error = None
                    logger.info(f"Angel One login OK ({self.user_name})")
                    return True
                self.last_error = f"Login failed: {(data or {}).get('message', 'no response')}"
                logger.error(self.last_error)
            except Exception as e:
                self.last_error = f"Login exception: {e}"
                logger.error(self.last_error)
            self.session_token = None
            return False

    def ensure_session(self):
        if not self.configured():
            return False
        if self.session_token is None or self.login_day != datetime.now().date():
            return self.login()
        return True

    def _throttle(self, gap=0.4):
        # many agent threads share one Angel rate limit: space calls under a lock
        waited_from = time.perf_counter()
        with self._rate_lock:
            dt = time.time() - self._last_call
            if dt < gap:
                time.sleep(gap - dt)
            self._last_call = time.time()
        scan_timing.add("throttle_wait_s", time.perf_counter() - waited_from)

    def _call(self, fn, *a, retries=3, retry_network=False, **kw):
        """Call a SmartConnect method with rate-limit + expired-session handling."""
        for attempt in range(retries):
            self._throttle()
            scan_timing.add("rest_calls")
            scan_timing.tally(getattr(fn, "__name__", "call"))
            if attempt:
                scan_timing.add("rest_call_retries")
            began = time.perf_counter()
            try:
                resp = fn(*a, **kw)
                scan_timing.add("rest_s", time.perf_counter() - began)
            except Exception as e:
                scan_timing.add("rest_s", time.perf_counter() - began)
                msg = str(e)
                if "access rate" in msg.lower() or "too many" in msg.lower():
                    scan_timing.tally(getattr(fn, "__name__", "call") + ":RATE_LIMITED", rate_limited=True)
                    scan_timing.add("rate_limit_sleep_s", 1.0 + attempt)
                    time.sleep(1.0 + attempt)
                    continue
                # only read-only calls ask for this: retrying an order could place it twice
                if retry_network and attempt < retries - 1 and \
                        isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
                    continue
                raise
            if isinstance(resp, dict) and not resp.get("status"):
                code = str(resp.get("errorcode") or resp.get("errorCode") or "")
                if code in ("AG8001", "AG8002", "AB1010") and attempt < retries - 1:  # invalid / expired token
                    logger.warning("Session expired — re-login")
                    self.login()
                    continue
            if isinstance(resp, (bytes, str)) and "access rate" in str(resp).lower():
                scan_timing.tally(getattr(fn, "__name__", "call") + ":RATE_LIMITED", rate_limited=True)
                scan_timing.add("rate_limit_sleep_s", 1.0 + attempt)
                time.sleep(1.0 + attempt)
                continue
            return resp
        return None

    # ------------------------------------------------------------------ scrip master
    def get_scrip_master(self, force=False):
        if self._sm is not None and not force:
            return self._sm
        with self._lock:
            try:
                need = force or not os.path.exists(SCRIP_MASTER_FILE) or \
                    (time.time() - os.path.getmtime(SCRIP_MASTER_FILE) > 18 * 3600)
                if need:
                    try:
                        logger.info("Downloading Angel One scrip master…")
                        r = requests.get(SCRIP_MASTER_URL, timeout=60)
                        if r.status_code == 200 and len(r.content) > 1_000_000:
                            with open(SCRIP_MASTER_FILE, "wb") as f:
                                f.write(r.content)
                    except Exception as e:
                        logger.warning(f"Scrip master download failed ({e}); using local copy if present")
                if not os.path.exists(SCRIP_MASTER_FILE):
                    return pd.DataFrame()
                with open(SCRIP_MASTER_FILE, "r") as f:
                    rows = json.load(f, object_hook=lambda r: r if _used_by_bot(r) else None)
                df = pd.DataFrame([r for r in rows if r is not None])
                del rows
                self._sm = df
                self._opt = None
                return df
            except Exception as e:
                logger.error(f"Scrip master load error: {e}")
                return pd.DataFrame()

    def options_df(self):
        """NIFTY-family index options. Built only when asked, to save memory."""
        if self._opt is None:
            df = self.get_scrip_master()
            if df.empty:
                return df
            opt = df[(df["exch_seg"] == "NFO") & (df["instrumenttype"] == "OPTIDX")].copy()
            opt["strike_num"] = pd.to_numeric(opt["strike"], errors="coerce") / 100.0
            opt["expiry_dt"] = pd.to_datetime(opt["expiry"], format="%d%b%Y", errors="coerce")
            opt["lotsize"] = pd.to_numeric(opt["lotsize"], errors="coerce").fillna(1).astype(int)
            opt["option_type"] = opt["symbol"].str[-2:]
            self._opt = opt
        return self._opt

    def _oex(self, symbol):
        r = self.resolve(symbol)
        return (r or {}).get("options_exchange")

    def nearest_expiry(self, symbol):
        sym = symbol.upper()
        oex = self._oex(sym)
        if not oex:
            return None
        ex = self.universe.expiries(sym, oex)
        return pd.Timestamp(ex[0]) if ex else None

    def is_expiry_day(self, symbol):
        ex = self.nearest_expiry(symbol)
        return bool(ex is not None and ex.date() == datetime.now().date())

    def lot_size(self, symbol):
        r = self.resolve(symbol)
        if r and r.get("lot"):
            return int(r["lot"])
        return None

    # ------------------------------------------------------------------ universe (any stock / index / commodity)
    @property
    def universe(self):
        if getattr(self, "_universe", None) is None:
            from app.market.universe import Universe
            self._universe = Universe(self)
        return self._universe

    def resolve(self, name):
        return self.universe.resolve(name)

    def price_ref(self, name):
        """(exchange, token) where the underlying's price comes from."""
        r = self.resolve(name)
        if not r:
            raise ValueError(f"Unknown instrument {name}")
        return r["exchange"], str(r["token"])

    def get_token(self, symbol, exchange="NSE"):
        symbol = symbol.upper()
        if exchange == "NSE" and symbol in INDEX_TOKENS:
            tok, ts = INDEX_TOKENS[symbol]
            return tok, 1, ts
        if exchange in ("BSE", "MCX", "CDS") or (exchange == "NSE" and symbol not in INDEX_TOKENS):
            r = self.resolve(symbol)
            if r and r["exchange"] == exchange:
                return str(r["token"]), int(r.get("lot") or 1), str(r["symbol"])
        df = self.get_scrip_master()
        if not df.empty:
            m = df[(df["exch_seg"] == exchange) & ((df["symbol"] == symbol) | (df["symbol"] == f"{symbol}-EQ"))]
            if m.empty and exchange == "NSE":
                m = df[(df["exch_seg"] == exchange) & (df["name"] == symbol) & (df["symbol"].str.endswith("-EQ"))]
            if not m.empty:
                row = m.iloc[0]
                return str(row["token"]), int(float(row.get("lotsize", 1) or 1)), str(row["symbol"])
        raise ValueError(f"Token not found for {symbol} on {exchange}")

    def get_option_chain_contracts(self, symbol, atm, n, step=None, expiry=None):
        """Contracts for ±n strikes around atm (works for index, stock and MCX commodity options)."""
        sym = symbol.upper()
        oex = self._oex(sym)
        if not oex:
            return []
        return self.universe.chain(sym, oex, expiry=expiry, center=atm, n=n)

    def get_option_contract(self, symbol, strike, option_type, expiry=None):
        ch = [c for c in self.get_option_chain_contracts(symbol, strike, 2, expiry=expiry)
              if c["option_type"] == option_type.upper()]
        if not ch:
            return None
        return min(ch, key=lambda c: abs(c["strike"] - float(strike)))

    def strike_step(self, symbol):
        oex = self._oex(symbol.upper())
        return self.universe.strike_step(symbol.upper(), oex) if oex else None

    # ------------------------------------------------------------------ market data
    def get_market_quotes(self, exchange, tokens, mode="FULL"):
        """Returns {token: quote_dict}. Batches 50 tokens per request."""
        if not self.ensure_session():
            return {}
        out = {}
        tokens = [str(t) for t in tokens]
        for i in range(0, len(tokens), 50):
            resp = self._call(self.smart_api.getMarketData, mode, {exchange: tokens[i:i + 50]})
            if resp and resp.get("status") and resp.get("data"):
                for q in resp["data"].get("fetched", []):
                    out[str(q.get("symbolToken"))] = q
                    if q.get("ltp"):
                        self._ltp_cache[(exchange, str(q.get("symbolToken")))] = (time.time(), float(q["ltp"]))
        return out

    def _route(self, symbol, exchange):
        """Callers pass exchange='NSE' for underlyings; send commodities/BSE indices to the right exchange."""
        if exchange == "NSE" and symbol.upper() not in INDEX_TOKENS:
            r = self.resolve(symbol)
            if r and r["exchange"] != "NSE":
                return r["exchange"]
        return exchange

    def get_ltp(self, symbol, exchange="NSE", token=None, max_age=2.0):
        try:
            if token is None:
                exchange = self._route(symbol, exchange)
                token, _, _ = self.get_token(symbol, exchange)
            c = self._ltp_cache.get((exchange, str(token)))
            if c and time.time() - c[0] <= max_age:
                return c[1]
            q = self.get_market_quotes(exchange, [token], mode="LTP")
            if str(token) in q:
                return float(q[str(token)]["ltp"])
        except Exception as e:
            logger.warning(f"LTP error {symbol}: {e}")
        return None

    def get_quote(self, exchange, token):
        q = self.get_market_quotes(exchange, [token], mode="FULL")
        return q.get(str(token))

    def get_historical_data(self, symbol, exchange="NSE", interval="FIVE_MINUTE", days=5):
        if self.ensure_session():
            try:
                exchange = self._route(symbol, exchange)
                token, _, _ = self.get_token(symbol, exchange)
                frames = []
                end = datetime.now()
                remaining = days
                chunk = MAX_DAYS.get(interval, 30)
                truncated = False
                while remaining > 0:
                    span = min(chunk, remaining)
                    start = end - timedelta(days=span)
                    resp = self._candle_chunk(exchange, token, interval, start, end)
                    if resp is None:
                        truncated = True  # keep the newest unbroken stretch: never leave a hole in the middle
                        logger.warning(f"{symbol}: candles before {end:%d-%b-%Y} did not arrive; history is shorter than asked")
                        break
                    if resp.get("data"):
                        frames.append(pd.DataFrame(resp["data"], columns=["timestamp", "open", "high", "low", "close", "volume"]))
                    remaining -= span
                    end = start
                if frames:
                    df = pd.concat(frames)
                    ts = pd.to_datetime(df["timestamp"])
                    if getattr(ts.dt, "tz", None) is not None:
                        ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
                    df["timestamp"] = ts
                    df = df.set_index("timestamp").sort_index()
                    df = df[~df.index.duplicated(keep="last")]
                    for c in ["open", "high", "low", "close", "volume"]:
                        df[c] = pd.to_numeric(df[c], errors="coerce")
                    df = df.dropna(subset=["close"])
                    df.attrs["source"] = "angel"
                    df.attrs["truncated"] = truncated
                    return df
            except Exception as e:
                logger.warning(f"getCandleData failed for {symbol}: {e}")
        if self._route(symbol, exchange) != "NSE":
            return pd.DataFrame()  # no free fallback for MCX/BSE
        df = self._yf_fallback(symbol, interval, days)
        df.attrs["source"] = "yahoo"  # delayed and priced differently: callers must not treat it as live
        return df

    def _candle_chunk(self, exchange, token, interval, start, end, tries=3):
        """One chunk of history. None means it could not be fetched (not that there is none)."""
        params = {"exchange": exchange, "symboltoken": token, "interval": interval,
                  "fromdate": start.strftime("%Y-%m-%d %H:%M"), "todate": end.strftime("%Y-%m-%d %H:%M")}
        for attempt in range(tries):
            scan_timing.add("history_requests")
            try:
                resp = self._call(self.smart_api.getCandleData, params, retry_network=True)
            except Exception as e:  # network retries are already used up inside _call
                logger.warning(f"candle chunk failed: {type(e).__name__}")
                return None
            if resp and resp.get("status"):
                return resp
            if attempt < tries - 1:
                scan_timing.add("history_retries")
                scan_timing.add("history_retry_sleep_s", 1.5 * (attempt + 1))
                time.sleep(1.5 * (attempt + 1))  # usually Angel's rate limit
        return None

    def get_candles_token(self, exchange, token, interval, start, end):
        """Raw candles for any token (e.g. an option contract) between two datetimes. Naive-IST index."""
        if not self.ensure_session():
            return pd.DataFrame()
        params = {"exchange": exchange, "symboltoken": str(token), "interval": interval,
                  "fromdate": start.strftime("%Y-%m-%d %H:%M"), "todate": end.strftime("%Y-%m-%d %H:%M")}
        resp = None
        for attempt in range(3):
            resp = self._call(self.smart_api.getCandleData, params)
            if resp and resp.get("status"):
                break
            logger.warning(f"candles {exchange}:{token} failed: {(resp or {}).get('message', 'no response')}")
            time.sleep(1.5 * (attempt + 1))  # usually Angel's rate limit
        if not (resp and resp.get("status") and resp.get("data")):
            return pd.DataFrame()
        df = pd.DataFrame(resp["data"], columns=["timestamp", "open", "high", "low", "close", "volume"])
        ts = pd.to_datetime(df["timestamp"])
        if getattr(ts.dt, "tz", None) is not None:
            ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        df["timestamp"] = ts
        return df.set_index("timestamp").sort_index()

    def _yf_fallback(self, symbol, interval, days):
        # never substitute a different candle size (daily requests once silently got 5-minute bars)
        yi = {"ONE_MINUTE": "1m", "FIVE_MINUTE": "5m", "FIFTEEN_MINUTE": "15m"}.get(interval)
        if not yi:
            return pd.DataFrame()
        try:
            import yfinance as yf
            tick = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "FINNIFTY": "NIFTY_FIN_SERVICE.NS"}.get(symbol.upper(), f"{symbol.upper()}.NS")
            df = yf.download(tick, period=f"{min(max(days, 1), 59)}d", interval=yi, progress=False, auto_adjust=False)
            if df is None or df.empty:
                return pd.DataFrame()
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0].lower() for c in df.columns]
            else:
                df.columns = [c.lower() for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert("Asia/Kolkata").tz_localize(None)
            df.index.name = "timestamp"
            return df[["open", "high", "low", "close", "volume"]].dropna()
        except Exception as e:
            logger.error(f"yfinance fallback failed for {symbol}: {e}")
            return pd.DataFrame()

    # ------------------------------------------------------------------ orders
    def place_order(self, tradingsymbol, token, side, quantity, exchange="NFO", product="INTRADAY",
                    order_type="LIMIT", price=None, slippage_pct=1.0):
        """
        Marketable-LIMIT order (protects from slippage on illiquid strikes).
        Returns dict(status=SUCCESS/FAILED, order_id, price).
        """
        if not self.ensure_session():
            return {"status": "FAILED", "message": "Not logged in to Angel One"}
        try:
            if price is None:
                ltp = self.get_ltp(tradingsymbol, exchange, token=token, max_age=0)
                if not ltp:
                    return {"status": "FAILED", "message": "No LTP for order"}
                buf = max(0.5, ltp * slippage_pct / 100.0)
                price = ltp + buf if side.upper() == "BUY" else max(0.05, ltp - buf)
            params = {
                "variety": "NORMAL", "tradingsymbol": tradingsymbol, "symboltoken": str(token),
                "transactiontype": side.upper(), "exchange": exchange, "ordertype": order_type,
                "producttype": product, "duration": "DAY", "price": str(round_tick(price)),
                "squareoff": "0", "stoploss": "0", "quantity": str(int(quantity)),
            }
            logger.info(f"ORDER → {side} {quantity} {tradingsymbol} @ {params['price']}")
            self._throttle()
            resp = self.smart_api.placeOrderFullResponse(params) if hasattr(self.smart_api, "placeOrderFullResponse") \
                else self.smart_api.placeOrder(params)
            if isinstance(resp, dict):
                if resp.get("status") and resp.get("data"):
                    return {"status": "SUCCESS", "order_id": resp["data"].get("orderid"), "price": float(params["price"])}
                return {"status": "FAILED", "message": resp.get("message", "order rejected")}
            if resp:  # older SDKs return order id string
                return {"status": "SUCCESS", "order_id": str(resp), "price": float(params["price"])}
            return {"status": "FAILED", "message": "No response"}
        except Exception as e:
            logger.error(f"Order exception: {e}")
            return {"status": "FAILED", "message": str(e)}

    def order_status(self, order_id):
        """Returns dict(status='complete'|'open'|'rejected'|'cancelled'|..., avg_price, filled_qty)."""
        try:
            book = self._call(self.smart_api.orderBook)
            for o in (book or {}).get("data") or []:
                if str(o.get("orderid")) == str(order_id):
                    return {"status": str(o.get("orderstatus", "")).lower(),
                            "avg_price": float(o.get("averageprice") or 0),
                            "filled_qty": int(float(o.get("filledshares") or 0)),
                            "text": o.get("text", "")}
        except Exception as e:
            logger.warning(f"orderBook error: {e}")
        return {"status": "unknown", "avg_price": 0.0, "filled_qty": 0}

    def cancel_order(self, order_id, variety="NORMAL"):
        try:
            return self._call(self.smart_api.cancelOrder, order_id, variety)
        except Exception as e:
            logger.warning(f"cancel error: {e}")

    # ------------------------------------------------------------------ broker-side stop-loss
    # NSE blocks SL-M (stop-loss MARKET) for options since Sep-2021 -> we use SL-LIMIT:
    # trigger = our stop, limit = a few % below so it still fills in a fast fall.
    @staticmethod
    def _sl_limit(trigger, tick, buffer_pct):
        lim = trigger * (1 - buffer_pct / 100.0)
        lim = max(tick, math.floor(lim / tick) * tick)
        return round(lim, 2)

    def place_sl_order(self, tradingsymbol, token, quantity, trigger, exchange="NFO", tick=0.05, buffer_pct=4.0,
                       product="INTRADAY"):
        """SELL SL-LIMIT order resting at the exchange. Protects the position even if this app/PC/internet dies."""
        if not self.ensure_session():
            return {"status": "FAILED", "message": "Not logged in"}
        trigger = round_tick(trigger, tick)
        params = {
            "variety": "STOPLOSS", "tradingsymbol": tradingsymbol, "symboltoken": str(token), "transactiontype": "SELL",
            "exchange": exchange, "ordertype": "STOPLOSS_LIMIT", "producttype": product, "duration": "DAY",
            "triggerprice": str(trigger), "price": str(self._sl_limit(trigger, tick, buffer_pct)),
            "squareoff": "0", "stoploss": "0", "quantity": str(int(quantity)),
        }
        try:
            self._throttle()
            resp = self.smart_api.placeOrderFullResponse(params)
            if isinstance(resp, dict) and resp.get("status") and resp.get("data"):
                logger.info(f"SL order placed {tradingsymbol} trig {trigger}")
                return {"status": "SUCCESS", "order_id": resp["data"].get("orderid"), "trigger": trigger}
            return {"status": "FAILED", "message": (resp or {}).get("message", "SL order rejected")}
        except Exception as e:
            return {"status": "FAILED", "message": str(e)}

    def modify_sl_order(self, order_id, tradingsymbol, token, quantity, trigger, exchange="NFO", tick=0.05,
                        buffer_pct=4.0, product="INTRADAY"):
        trigger = round_tick(trigger, tick)
        params = {
            "variety": "STOPLOSS", "orderid": str(order_id), "tradingsymbol": tradingsymbol, "symboltoken": str(token),
            "exchange": exchange, "ordertype": "STOPLOSS_LIMIT", "producttype": product, "duration": "DAY",
            "triggerprice": str(trigger), "price": str(self._sl_limit(trigger, tick, buffer_pct)),
            "quantity": str(int(quantity)),
        }
        try:
            resp = self._call(self.smart_api.modifyOrder, params)
            ok = isinstance(resp, dict) and resp.get("status")
            return {"status": "SUCCESS" if ok else "FAILED", "message": (resp or {}).get("message"), "trigger": trigger}
        except Exception as e:
            return {"status": "FAILED", "message": str(e)}

    # ------------------------------------------------------------------ Angel market-intelligence endpoints
    def _md(self, fn, *a):
        if not self.ensure_session():
            return []
        try:
            r = self._call(fn, *a)
            return (r or {}).get("data") or [] if isinstance(r, dict) and r.get("status") else []
        except Exception as e:
            logger.warning(f"market-data endpoint failed: {e}")
            return []

    def gainers_losers(self, datatype="PercPriceGainers", expirytype="NEAR"):
        """datatype: PercPriceGainers | PercPriceLosers | PercOIGainers | PercOILosers (F&O futures)."""
        return self._md(self.smart_api.gainersLosers, {"datatype": datatype, "expirytype": expirytype})

    def oi_buildup(self, datatype="Long Built Up", expirytype="NEAR"):
        """datatype: Long Built Up | Short Built Up | Short Covering | Long Unwinding."""
        return self._md(self.smart_api.oIBuildup, {"datatype": datatype, "expirytype": expirytype})

    def option_greeks(self, name, expiry):
        return self._md(self.smart_api.optionGreek, {"name": name, "expirydate": expiry})

    # ------------------------------------------------------------------ websocket (live ticks)
    def feed_credentials(self):
        if not self.ensure_session():
            return None
        return dict(auth_token=self.session_token, api_key=self.api_key, client_code=self.client_code,
                    feed_token=self.feed_token)

    def push_ltp(self, exchange, token, ltp):
        """Called by the websocket agent: makes every get_ltp() an in-memory read (no REST call)."""
        self._ltp_cache[(exchange, str(token))] = (time.time(), float(ltp))

    def get_positions(self):
        try:
            r = self._call(self.smart_api.position)
            return (r or {}).get("data") or []
        except Exception:
            return []

    def get_funds(self):
        try:
            r = self._call(self.smart_api.rmsLimit)
            d = (r or {}).get("data") or {}
            return {"available_cash": float(d.get("availablecash") or 0), "net": float(d.get("net") or 0)}
        except Exception:
            return {}
