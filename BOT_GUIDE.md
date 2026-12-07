# Options Desk — Multi-agent Options Bot (v3)

## Chalana kaise hai

```bash
pip install -r requirements.txt
python run.py
```
Then open **http://127.0.0.1:5000**.

- `.env` mein Angel One keys (`API_KEY`, `CLIENT_CODE`, `PIN`, `TOTP_SECRET`). Raat/weekend practice: `DATA_MODE=sim`.
- Telegram alerts (optional): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (steps `.env.example` mein).
- Bot **hamesha PAPER mode** mein start hota hai. LIVE ke liye dashboard mein Live dabao aur `LIVE` type karo.

## Agents (har ek alag thread, alag speed)

| Agent | Kaam | Kitni der mein |
|---|---|---|
| market_data | Angel WebSocket V2 ticks → in-memory price cache (socket down ho to REST fallback) | 2 s |
| signals | Watchlist par backtested strategy chalata hai, trade propose karta hai | 20 s |
| strike_selector | Har strike ko live IV se reprice karke best payoff-per-₹-risk strike chunta hai | on demand |
| risk_guardian | Open position: SL, target, spot-invalidation, broker SL sync, square-off | 1 s |
| scanner | 218 F&O stocks + indices + MCX: movers, stocks-in-play, gaps, 52w, OI build-up | 60 s |
| notifier | Telegram alerts (queue, trading ko slow nahi karta) | 1 s |

Trade decisions **rules hain jo backtest hue hain**, LLM nahi. LLM 1–5 s leta hai aur same input par alag jawab de sakta hai — order ke liye theek nahi.

## Kya trade ho sakta hai (Angel One API se)

- 1.66 lakh instruments: **2,826 NSE stocks** (218 ke options), **8 indices** (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, NIFTYNXT50, SENSEX, BANKEX, India VIX), **31 MCX commodities** (GOLD, GOLDM, SILVER, SILVERM, CRUDEOIL, NATURALGAS, COPPER, ZINC… — 11 ke options), currency.
- Angel endpoints jo use hote hain: candles (NSE/NFO/BSE/MCX), FULL quotes (50 per call, depth + OI), Gainers/Losers, OI Build-up, WebSocket V2, orders (NORMAL + STOPLOSS).
- Option Greeks API market band hone par data nahi deta — isliye bot IV/Greeks khud nikalta hai.
- **LIVE MCX orders abhi band hain** (MCX quantity/price-multiplier har commodity mein alag; verify hone tak sirf PAPER).

## Strategy — research + 1 saal backtest ka nateeja

Data: Angel One 5-min, Nov-2025 → Dec-2026 (~268 din), do halves mein (walk-forward), option price Black-Scholes + **India VIX** daily IV, charges + slippage ke saath.

| Setup | NIFTY | BANKNIFTY | Faisla |
|---|---|---|---|
| **noise_breakout** (Zarattini-Aziz-Barbon 2024 intraday momentum) | dono halves profit | dono halves profit | **ON (default)** |
| vwap_trend | loss (1 saal) | bada loss | OFF |
| orb | ek half profit, ek bada loss | loss | OFF |
| smc_sweep | loss (bahut kam trades) | loss | OFF |

Exits bhi research se badle: **target 4R, breakeven/partial/trailing/time-stop OFF** (option buying mein winners ko chalne dena zaroori; jaldi breakeven se profit katta tha). Min score 80. FINNIFTY ek half mein loss → watchlist mein nahi.

Strike: OTM1/OTM2 (sasta premium) unstable/loss; ATM/ITM1 stable. **SMART selector** (default) ne 1 saal mein ATM ko haraya (NIFTY ₹27.8k vs ₹25.6k, BANKNIFTY ₹63k vs ₹46k per lot).

Final (app backtest, 365 din, default settings):
- ₹2,00,000 capital: NIFTY +₹55k (PF 1.45, max DD 12%), BANKNIFTY +₹71k (PF 1.45, max DD 25%).
- ₹10,000 capital: NIFTY +₹12.8k par **max DD 72%**; BANKNIFTY loss. ₹10k mein 1 lot ka risk capital ka 12%+ hota hai — ye trading nahi, jua hai.

## Zaroori sach

- Backtest ka option price model hai (asli bid/ask/IV smile nahi). Strategy chunne mein bhi yahi data use hua — thoda selection-bias hai. Asli proof = **2–4 hafte paper trading**.
- SEBI FY26 study: ~90% option buyers loss mein. Koi bot guarantee nahi deta.
- LIVE se pehle: paper journal mein 30+ trades, PF > 1.3. Phir 1 lot se shuru. Broker SL (SL-LIMIT) ON rakhein.

## Files
- `app/bot.py` — agents ka orchestrator
- `app/agents/` — market_data, scanner, strike_selector, notifier, base (framework)
- `app/market/universe.py` — saare instruments (stocks / indices / MCX / options)
- `app/strategy/engine.py` — setups + scoring (noise_breakout yahan)
- `app/backtest/backtester.py` — same engine, VIX-based IV, SMART strikes
- `app/utils/position_manager.py` — risk, exits, broker-side SL-LIMIT
- `app/api/smart_api_wrapper.py` — Angel One (orders, SL orders, OI build-up, websocket creds)
- `legacy/` — purana v1 code jo ab use nahi hota (delete nahi kiya)

## Phone par chalana (same Wi-Fi)

Default OFF hai, kyunki dashboard se asli order lag sakte hain.

1. `.env` mein do line jodein: `HOST=0.0.0.0` aur `DASHBOARD_PASSWORD=<koi lamba password, 6+ characters>`
2. `python run.py` dobara chalayein. Terminal mein "On your phone → http://192.168.x.x:5000" dikhega. Windows Firewall pooche to sirf **Private network** allow karein.
3. Phone (usi Wi-Fi par) mein wahi address kholein, password daalein. Browser menu se "Add to Home screen" karke app jaisa icon bana sakte hain.

Router par port-forward **kabhi na karein** (HTTP encrypted nahi hai). Ghar ke bahar se chahiye to Tailscale jaisa private VPN lagayein aur address `ALLOWED_HOSTS` mein jodein agar IP ki jagah naam use ho.
Computer chalu aur bot running rehna zaroori hai — phone sirf remote control hai.
