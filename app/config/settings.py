"""
Central, persistent, dashboard-editable settings for the bot.

Every knob the strategy / risk engine uses lives here so the dashboard can
change it live without touching code. Values are saved to state/settings.json.
"""
import copy
import json
import logging
import os
import threading

logger = logging.getLogger(__name__)

STATE_DIR = os.environ.get("BOT_STATE_DIR", "state")
SETTINGS_FILE = os.path.join(STATE_DIR, "settings.json")

# ---------------------------------------------------------------------------
# Defaults. Each entry: value, type, group, label (shown in UI), help, [min,max | options]
# ---------------------------------------------------------------------------
SCHEMA = {
    # ---------------- Capital & Risk ----------------
    "capital": dict(value=10000.0, type="float", group="Capital & Risk", label="Trading capital (₹)",
                    help="Kitna paisa bot use kar sakta hai.", min=1000, max=10000000),
    "risk_per_trade_pct": dict(value=2.0, type="float", group="Capital & Risk", label="Risk per trade (% of capital)",
                               help="Ek trade mein SL lagne par max kitna loss. 1-2% safe hai.", min=0.25, max=10),
    "max_capital_per_trade_pct": dict(value=95.0, type="float", group="Capital & Risk", label="Max capital per trade (%)",
                                      help="Ek trade mein premium par max kitna capital lagega.", min=5, max=100),
    "one_lot_max_risk_pct": dict(value=12.0, type="float", group="Capital & Risk", label="Small-account: allow 1 lot if its risk ≤ (%)",
                                 help="₹10k jaise chhote capital mein 2% risk se 1 lot bhi nahi banta (NIFTY lot = 65 qty). Ye limit tak 1 lot allow hoga. 0 = strict.", min=0, max=50),
    "max_lots": dict(value=2, type="int", group="Capital & Risk", label="Max lots per trade",
                     help="Kitne bhi signal strong ho, isse zyada lots nahi.", min=1, max=50),
    "max_daily_loss_pct": dict(value=10.0, type="float", group="Capital & Risk", label="Daily loss limit (%)",
                               help="Itna loss hote hi bot aaj ke liye band.", min=0.5, max=50),
    "daily_profit_lock_pct": dict(value=8.0, type="float", group="Capital & Risk", label="Daily profit lock (%)",
                                  help="Itna profit hote hi naye trade band (0 = off).", min=0, max=100),
    "max_trades_per_day": dict(value=4, type="int", group="Capital & Risk", label="Max trades per day",
                               help="Overtrading se bachne ke liye.", min=1, max=50),
    "max_consecutive_losses": dict(value=2, type="int", group="Capital & Risk", label="Stop after N losses in a row",
                                   help="Itne loss lagatar → aaj ke liye band.", min=1, max=20),
    "cooldown_after_loss_min": dict(value=15, type="int", group="Capital & Risk", label="Cooldown after a loss (min)",
                                    help="Loss ke baad revenge trade nahi — itne minute wait.", min=0, max=240),

    # ---------------- Exits ----------------
    "sl_mode": dict(value="spot_structure", type="choice", group="Stop-loss & Target", label="Stop-loss method",
                    help="spot_structure = sweep candle ke neeche/upar (smart). premium_pct = premium ka fixed %.",
                    options=["spot_structure", "premium_pct"]),
    "sl_premium_pct": dict(value=20.0, type="float", group="Stop-loss & Target", label="Premium SL % (premium_pct mode / max cap)",
                           help="Premium itna % girte hi exit. Structure mode mein bhi max cap yahi.", min=3, max=60),
    "reward_risk": dict(value=4.0, type="float", group="Stop-loss & Target", label="Target = Risk × (R:R)",
                        help="Backtest (1 saal): option buying mein chhota target (2R) + jaldi breakeven = loss. 4R + winners ko chalne do = profit.", min=0.5, max=10),
    "breakeven_at_r": dict(value=0.0, type="float", group="Stop-loss & Target", label="Move SL to cost at (R)",
                           help="0 = off (recommended: 1R par breakeven karne se zyada trades cost par kat jaate the).", min=0, max=5),
    "partial_exit_at_r": dict(value=0.0, type="float", group="Stop-loss & Target", label="Book 50% at (R)",
                              help="Aadha quantity yahan book (0 = off). 2+ lots chahiye.", min=0, max=5),
    "trail_mode": dict(value="off", type="choice", group="Stop-loss & Target", label="Trailing method",
                       help="atr = premium-ATR se trail, pct = peak se %, off = no trailing.",
                       options=["atr", "pct", "off"]),
    "trail_pct": dict(value=15.0, type="float", group="Stop-loss & Target", label="Trail % from peak (pct mode)",
                      help="", min=2, max=60),
    "trail_atr_mult": dict(value=1.5, type="float", group="Stop-loss & Target", label="Trail × premium-ATR (atr mode)",
                           help="", min=0.5, max=6),
    "max_hold_minutes": dict(value=375, type="int", group="Stop-loss & Target", label="Max holding time (min)",
                             help="Itne time mein 0.5R bhi nahi chala to exit. 375 = off (backtest mein time-stop se loss hua).", min=5, max=900),
    "broker_sl": dict(value=True, type="bool", group="Stop-loss & Target", label="LIVE: place SL order at broker",
                      help="Entry ke turant baad Angel One par SL-LIMIT order lagta hai — app/PC/internet band ho jaye tab bhi SL exchange par rahega. (NSE options mein SL-M allowed nahi.)"),
    "sl_limit_buffer_pct": dict(value=4.0, type="float", group="Stop-loss & Target", label="SL-LIMIT buffer below trigger (%)",
                                help="Trigger ke itne % neeche limit price — fast fall mein bhi fill ho.", min=0.5, max=15),

    # ---------------- Timing ----------------
    "entry_start": dict(value="09:30", type="time", group="Timing", label="First entry time",
                        help="9:15-9:30 ka chaos skip.", ),
    "entry_end": dict(value="14:45", type="time", group="Timing", label="Last entry time", help=""),
    "square_off_time": dict(value="15:15", type="time", group="Timing", label="Auto square-off", help=""),
    "skip_lunch": dict(value=True, type="bool", group="Timing", label="Skip lunch chop (12:00-13:15)",
                       help="Dopahar ka sideways market avoid."),
    "expiry_day_mode": dict(value="careful", type="choice", group="Timing", label="Expiry day behaviour",
                            help="careful = higher score chahiye + 14:00 ke baad no entry. normal = same. skip = expiry par no trade.",
                            options=["careful", "normal", "skip"]),

    # ---------------- Instruments ----------------
    "watchlist": dict(value=["NIFTY", "BANKNIFTY"], type="list", group="Instruments", label="Watchlist (auto-trade)",
                      help="Koi bhi index / F&O stock / MCX commodity (jaise NIFTY, RELIANCE, GOLDM, CRUDEOIL). Sirf backtest-proven symbols auto-trade karein.",
                      options=["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"]),
    "strike_selection": dict(value="SMART", type="choice", group="Instruments", label="Strike selection",
                             help="SMART = har strike ko live IV se reprice karke wo chuno jo target par risk ke mukable sabse zyada badhe. Baaki = fixed offset.",
                             options=["SMART", "ITM2", "ITM1", "ATM", "OTM1", "OTM2"]),
    "min_delta": dict(value=0.35, type="float", group="Instruments", label="SMART: min delta",
                      help="Isse kam delta = lottery ticket (research: deep OTM average mein paisa gawata hai).", min=0.05, max=0.9),
    "max_delta": dict(value=0.70, type="float", group="Instruments", label="SMART: max delta",
                      help="Isse zyada = mehenga, leverage kam.", min=0.2, max=1.0),
    "min_oi": dict(value=50000.0, type="float", group="Instruments", label="SMART: min open interest",
                   help="Kam OI = illiquid, exit mein slippage. Stock/MCX options ke liye kam rakhein.", min=0, max=1e9),
    "strike_scan_width": dict(value=8, type="int", group="Instruments", label="SMART: strikes each side of ATM",
                              help="", min=2, max=20),
    "expected_hold_min": dict(value=90, type="int", group="Instruments", label="SMART: expected holding (min)",
                              help="Theta kitna khayega, iska andaza.", min=5, max=600),
    "avoid_expiry_day_contract": dict(value=True, type="bool", group="Instruments", label="SMART: skip 0-DTE contract",
                                      help="Expiry ke din wala contract (gamma/theta bahut tez) chhod kar agla expiry lo.",),
    "assumed_win_rate": dict(value=33.0, type="float", group="Instruments", label="SMART: setup win-rate (%)",
                             help="Backtest se: noise_breakout ~31-36% win, avg win ~3-4R.", min=5, max=90),
    "min_premium": dict(value=20.0, type="float", group="Instruments", label="Min option premium (₹)",
                        help="Bahut saste option avoid (theta/spread trap).", min=0, max=20000),
    "max_premium": dict(value=1200.0, type="float", group="Instruments", label="Max option premium (₹)", help="", min=1, max=50000),
    "max_spread_pct": dict(value=2.0, type="float", group="Instruments", label="Max bid-ask spread (%)",
                           help="Spread zyada = slippage. Live mein check hota hai.", min=0.2, max=20),
    "timeframe": dict(value="FIVE_MINUTE", type="choice", group="Instruments", label="Signal timeframe",
                      help="", options=["THREE_MINUTE", "FIVE_MINUTE", "FIFTEEN_MINUTE"]),

    # ---------------- Strategy ----------------
    "min_score": dict(value=80, type="int", group="Strategy", label="Min confluence score to trade (0-100)",
                      help="Zyada = kam trades but better quality. 65-80 recommended.", min=30, max=100),
    "strategies_enabled": dict(value=["noise_breakout"], type="list", group="Strategy",
                               label="Entry setups enabled",
                               help="noise_breakout = intraday momentum (Zarattini-Aziz-Barbon 2024) — 1 saal backtest mein NIFTY+BANKNIFTY dono halves profit. "
                                    "smc_sweep / vwap_trend / orb = EXPERIMENTAL: 1 saal backtest mein loss, isliye default OFF.",
                               options=["smc_sweep", "vwap_trend", "orb", "noise_breakout"]),
    "w_setup": dict(value=30, type="int", group="Strategy", label="Weight: entry setup", help="", min=0, max=60),
    "w_htf": dict(value=15, type="int", group="Strategy", label="Weight: 15-min trend agrees", help="", min=0, max=40),
    "w_vwap": dict(value=10, type="int", group="Strategy", label="Weight: VWAP side", help="", min=0, max=40),
    "w_momentum": dict(value=15, type="int", group="Strategy", label="Weight: momentum (RSI/MACD/Supertrend)", help="", min=0, max=40),
    "w_options": dict(value=15, type="int", group="Strategy", label="Weight: option chain OI/PCR", help="", min=0, max=40),
    "w_regime": dict(value=15, type="int", group="Strategy", label="Weight: trend strength (ADX) & volatility", help="", min=0, max=40),
    "min_adx": dict(value=18.0, type="float", group="Strategy", label="Min ADX (trendiness)", help="Isse kam = sideways, skip.", min=0, max=50),
    "min_atr_pct": dict(value=0.04, type="float", group="Strategy", label="Min candle ATR (% of spot)",
                        help="Market bilkul dead ho to option buying = theta loss.", min=0, max=1),
    "block_against_htf": dict(value=True, type="bool", group="Strategy", label="Never trade against 15-min trend",
                              help="Hard filter: counter-trend trade blocked."),


    # ---------------- Mode ----------------
    "auto_trade": dict(value=False, type="bool", group="Mode", label="Auto-execute signals",
                       help="OFF = bot sirf signal dikhayega, trade aap karoge."),
    "scan_interval_sec": dict(value=20, type="int", group="Mode", label="Scan every (sec)", help="", min=5, max=300),
    "use_llm_commentary": dict(value=False, type="bool", group="Mode", label="AI (Groq) commentary",
                               help="Sirf explanation; trade decision par asar nahi. Valid GROQ_API_KEY chahiye."),
    "scanner_enabled": dict(value=True, type="bool", group="Scanner & Alerts", label="Market scanner agent",
                            help="Saare F&O stocks + MCX commodities scan karke movers / OI build-up / stocks-in-play dikhata hai."),
    "scanner_interval_sec": dict(value=60, type="int", group="Scanner & Alerts", label="Scanner refresh (sec)", help="", min=15, max=900),
    "shadow_trading": dict(value=True, type="bool", group="Data & Research", label="Shadow book (paper-trade every signal)",
                           help="Market khula ho to bot start ho ya na ho, har valid signal asli quotes par alag paper book mein trade hota hai. 2–4 hafte mein asli performance dikhti hai."),
    "shadow_capital": dict(value=200000.0, type="float", group="Data & Research", label="Shadow book capital (₹)",
                           help="Shadow book strategy ko is notional capital par measure karta hai (aapke asli capital se alag).", min=10000, max=1e8),
    "recorder_enabled": dict(value=True, type="bool", group="Data & Research", label="Record real option candles daily",
                             help="Market band hone ke baad ATM ke aaspaas ke strikes ke 1-min candles data/ folder mein save. Angel expired contracts ka data nahi deta, isliye roz save karna zaroori."),
    "recorder_symbols": dict(value=["NIFTY", "BANKNIFTY"], type="list", group="Data & Research", label="Record these",
                             help="", options=["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"]),
    "recorder_backfill_days": dict(value=10, type="int", group="Data & Research", label="Backfill last N trading days",
                                   help="Pehli baar chalne par pichhle din bhi save (sirf jo contracts abhi expire nahi hue).", min=1, max=25),
    "recorder_strikes_each_side": dict(value=8, type="int", group="Data & Research", label="Strikes beyond the day's range",
                                       help="", min=2, max=20),
    "telegram_alerts": dict(value=True, type="bool", group="Scanner & Alerts", label="Telegram alerts",
                            help=".env mein TELEGRAM_BOT_TOKEN aur TELEGRAM_CHAT_ID chahiye."),
}

SCHEMA_VERSION = 2
# Keys whose defaults changed because of the 1-year walk-forward backtest (v2).
# Old saved values for these are replaced once, everything else (capital, limits...) is kept.
RESEARCH_KEYS = {"reward_risk", "breakeven_at_r", "partial_exit_at_r", "trail_mode", "max_hold_minutes",
                 "strategies_enabled", "strike_selection", "min_premium", "min_score"}

_lock = threading.RLock()


class Settings:
    def __init__(self, path=SETTINGS_FILE):
        self.path = path
        self._values = {k: copy.deepcopy(v["value"]) for k, v in SCHEMA.items()}
        self._load()

    # ------------------------------------------------------------------
    def _load(self):
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                migrate = saved.get("_version", 1) < SCHEMA_VERSION
                for k, v in saved.items():
                    if migrate and k in RESEARCH_KEYS:
                        continue
                    if k in SCHEMA:
                        try:
                            self._values[k] = self._coerce(k, v)
                        except ValueError as e:
                            logger.warning(f"Ignoring saved setting {k}: {e}")
                if migrate:
                    logger.info("Settings migrated to v2 (research-backed strategy defaults)")
                    self._save()
        except Exception as e:
            logger.error(f"Could not load settings: {e}")

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(self._values, _version=SCHEMA_VERSION), f, indent=2)
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------
    @staticmethod
    def _coerce(key, value):
        spec = SCHEMA[key]
        t = spec["type"]
        if t == "float":
            v = float(value)
        elif t == "int":
            v = int(float(value))
        elif t == "bool":
            if isinstance(value, str):
                v = value.strip().lower() in ("1", "true", "yes", "on")
            else:
                v = bool(value)
        elif t == "time":
            s = str(value).strip()
            hh, mm = s.split(":")[:2]
            hh, mm = int(hh), int(mm)
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                raise ValueError("bad time")
            v = f"{hh:02d}:{mm:02d}"
        elif t == "choice":
            v = str(value)
            if v not in spec["options"]:
                raise ValueError(f"must be one of {spec['options']}")
        elif t == "list":
            if isinstance(value, str):
                value = [x for x in value.replace(";", ",").split(",")]
            v = [str(x).strip().upper() if key == "watchlist" else str(x).strip() for x in value if str(x).strip()]
            if "options" in spec and key != "watchlist":
                v = [x for x in v if x in spec["options"]]
        else:
            v = value
        if t in ("float", "int"):
            lo, hi = spec.get("min"), spec.get("max")
            if lo is not None and v < lo:
                raise ValueError(f"min {lo}")
            if hi is not None and v > hi:
                raise ValueError(f"max {hi}")
        return v

    # ------------------------------------------------------------------
    def get(self, key, default=None):
        with _lock:
            return copy.deepcopy(self._values.get(key, default))

    def __getitem__(self, key):
        return self.get(key)

    def all(self):
        with _lock:
            return copy.deepcopy(self._values)

    def update(self, changes):
        """Validate & apply a dict of changes. Returns (applied, errors)."""
        applied, errors = {}, {}
        with _lock:
            for k, v in (changes or {}).items():
                if k not in SCHEMA:
                    errors[k] = "unknown setting"
                    continue
                try:
                    self._values[k] = self._coerce(k, v)
                    applied[k] = self._values[k]
                except (ValueError, TypeError) as e:
                    errors[k] = str(e)
            if applied:
                self._save()
        return applied, errors

    def reset(self):
        with _lock:
            self._values = {k: copy.deepcopy(v["value"]) for k, v in SCHEMA.items()}
            self._save()

    @staticmethod
    def schema():
        out = []
        for k, spec in SCHEMA.items():
            d = {kk: vv for kk, vv in spec.items() if kk != "value"}
            d["key"] = k
            d["default"] = spec["value"]
            out.append(d)
        return out
