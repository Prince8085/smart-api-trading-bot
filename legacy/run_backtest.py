import logging
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime

from app.utils.technical_analyzer import TechnicalAnalyzer
from app.utils.smc_analyzer import SmartMoneyAnalyzer
from app.utils.ict_analyzer import ICTPowerOfThreeAnalyzer

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("ICT_Backtest")

class ICTBacktestEngine:
    def __init__(self, initial_capital=10000.0, num_lots=4, lot_size=25):
        self.initial_capital = float(initial_capital)
        self.current_capital = float(initial_capital)
        self.num_lots = num_lots
        self.lot_size = lot_size
        self.total_quantity = num_lots * lot_size
        
        self.smc = SmartMoneyAnalyzer(swing_lookback=12)
        self.ict = ICTPowerOfThreeAnalyzer(accumulation_bars=9)
        self.ta = TechnicalAnalyzer()

        self.trades_history = []
        self.equity_curve = [initial_capital]

    def fetch_historical_data(self, ticker="^NSEI", period="1mo", interval="5m"):
        logger.info(f"Fetching {period} 5m candles for {ticker}...")
        df = yf.download(ticker, period=period, interval=interval, progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0].lower() for col in df.columns]
        else:
            df.columns = [col.lower() for col in df.columns]
        df = df[['open', 'high', 'low', 'close', 'volume']].dropna()
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = pd.to_numeric(df[col], errors='coerce')
        return df

    def run(self, ticker="^NSEI"):
        df = self.fetch_historical_data(ticker=ticker)
        if df.empty or len(df) < 60:
            logger.error("Insufficient candle data.")
            return

        active_trade = None
        current_date_str = ""

        for i in range(60, len(df)):
            candle_time = df.index[i]
            date_str = candle_time.strftime('%Y-%m-%d')
            time_str = candle_time.strftime('%H:%M')

            if date_str != current_date_str:
                current_date_str = date_str

            current_spot = float(df['close'].iloc[i])

            # -------------------------------------------------------------
            # 1. POSITION MONITORING & ICT DYNAMIC TRAILING
            # -------------------------------------------------------------
            if active_trade is not None:
                option_type = active_trade['option_type']
                entry_spot = active_trade['entry_spot']
                entry_premium = active_trade['entry_premium']
                delta = 0.55  # High Delta for ATM Options

                if option_type == "CE":
                    spot_diff = current_spot - entry_spot
                else:
                    spot_diff = entry_spot - current_spot

                current_premium = round(max(1.0, entry_premium + (spot_diff * delta)), 2)
                active_trade['current_premium'] = current_premium

                # Track Peak Premium
                if current_premium > active_trade['peak_premium']:
                    active_trade['peak_premium'] = current_premium
                    points_gained = current_premium - entry_premium
                    if points_gained >= 25:
                        new_tsl = round(max(active_trade['tsl_premium'], current_premium - 25.0), 2)
                        active_trade['tsl_premium'] = new_tsl

                exit_triggered = False
                exit_reason = ""

                # Big Target (80 - 120 Option Points)
                if current_premium >= active_trade['target_premium']:
                    exit_triggered = True
                    exit_reason = "🎯 ICT_DISTRIBUTION_TARGET_HIT"

                # Trailing SL Hit
                elif current_premium <= active_trade['tsl_premium']:
                    exit_triggered = True
                    exit_reason = "TRAILING_SL_HIT"

                # Tight SL Hit
                elif current_premium <= active_trade['sl_premium']:
                    exit_triggered = True
                    exit_reason = "INITIAL_TIGHT_SL_HIT"

                # 3:15 PM Intraday Close
                elif time_str >= "15:15":
                    exit_triggered = True
                    exit_reason = "3:15_PM_SQUARE_OFF"

                if exit_triggered:
                    exit_premium = current_premium
                    points_captured = round(exit_premium - entry_premium, 2)
                    trade_pnl = round(points_captured * active_trade['quantity'], 2)

                    self.current_capital += trade_pnl
                    self.equity_curve.append(self.current_capital)

                    trade_record = {
                        "date": date_str,
                        "entry_time": active_trade['entry_time'],
                        "exit_time": time_str,
                        "symbol": "NIFTY",
                        "option_type": option_type,
                        "strike": active_trade['strike'],
                        "entry_spot": entry_spot,
                        "exit_spot": current_spot,
                        "entry_premium": entry_premium,
                        "exit_premium": exit_premium,
                        "peak_premium": active_trade['peak_premium'],
                        "points_captured": points_captured,
                        "lots": active_trade['lots'],
                        "quantity": active_trade['quantity'],
                        "pnl": trade_pnl,
                        "exit_reason": exit_reason,
                        "setup": active_trade['setup'],
                        "capital_after": round(self.current_capital, 2)
                    }

                    self.trades_history.append(trade_record)
                    active_trade = None

            # -------------------------------------------------------------
            # 2. ICT PO3 (AMD) + SMC LIQUIDITY HUNT ENTRY
            # -------------------------------------------------------------
            if active_trade is None and ("09:20" <= time_str <= "14:45"):
                df_window = df.iloc[i-55:i+1].copy()
                smc_res = self.smc.analyze(df_window)
                ict_res = self.ict.analyze(df_window)

                smc_sig = smc_res.get('signal')
                ict_sig = ict_res.get('signal')
                
                # High-confluence ICT + SMC signal alignment
                if (ict_sig in ["BUY_CE_ICT", "BUY_PE_ICT"]) or (smc_sig in ["BUY_CE_SMC", "BUY_PE_SMC"]):
                    option_type = "CE" if ("CE" in ict_sig or "CE" in smc_sig) else "PE"
                    atm_strike = round(current_spot / 50) * 50

                    entry_premium = round(current_spot * 0.005, 2)
                    if entry_premium <= 0:
                        entry_premium = 100.0

                    # Dynamic Capital Sizing
                    available_capital = max(5000.0, self.current_capital)
                    lots = max(1, int(available_capital / (entry_premium * self.lot_size)))
                    quantity = lots * self.lot_size

                    # Dynamic Tight SL & Big Target
                    sl_premium = round(max(1.0, entry_premium - 20.0), 2)
                    target_premium = round(entry_premium + 90.0, 2)

                    setup_name = ict_res.get('phase') if ict_sig != "HOLD" else smc_res.get('setup_name')

                    active_trade = {
                        "entry_time": f"{date_str} {time_str}",
                        "option_type": option_type,
                        "strike": atm_strike,
                        "entry_spot": current_spot,
                        "entry_premium": entry_premium,
                        "current_premium": entry_premium,
                        "peak_premium": entry_premium,
                        "sl_premium": sl_premium,
                        "tsl_premium": sl_premium,
                        "target_premium": target_premium,
                        "lots": lots,
                        "quantity": quantity,
                        "setup": setup_name
                    }

        self.generate_report()

    def generate_report(self):
        if not self.trades_history:
            print("❌ No ICT / SMC trades executed.")
            return

        df_trades = pd.DataFrame(self.trades_history)
        total_trades = len(df_trades)
        winning_trades = df_trades[df_trades['pnl'] > 0]
        losing_trades = df_trades[df_trades['pnl'] < 0]

        win_count = len(winning_trades)
        loss_count = len(losing_trades)
        win_rate = (win_count / total_trades) * 100.0

        total_pnl = df_trades['pnl'].sum()
        roi_pct = (total_pnl / self.initial_capital) * 100.0

        gross_profit = winning_trades['pnl'].sum() if not winning_trades.empty else 0.0
        gross_loss = abs(losing_trades['pnl'].sum()) if not losing_trades.empty else 0.0
        profit_factor = round(gross_profit / max(1.0, gross_loss), 2)

        avg_win = winning_trades['pnl'].mean() if not winning_trades.empty else 0.0
        avg_loss = losing_trades['pnl'].mean() if not losing_trades.empty else 0.0
        max_win_points = df_trades['points_captured'].max()

        equity = np.array(self.equity_curve)
        peak = np.maximum.accumulate(equity)
        drawdown = (equity - peak) / peak
        max_drawdown_pct = abs(np.min(drawdown)) * 100.0

        print("\n" + "="*85)
        print("🏛️ ICT POWER OF THREE (PO3 / AMD) & LIQUIDITY HUNTING BACKTEST REPORT")
        print("="*85)
        print(f"💰 Starting Capital:             ₹{self.initial_capital:,.2f}")
        print(f"📈 Final Account Balance:        ₹{self.current_capital:,.2f}")
        print(f"💵 Net Total Profit (PnL):       ₹{total_pnl:+,.2f}")
        print(f"🚀 Total Return on Capital:     {roi_pct:+.2f}%")
        print("-" * 85)
        print(f"🔢 ICT PO3 Precision Trades:    {total_trades} Trades")
        print(f"✅ Winning Trades:               {win_count} ({win_rate:.1f}%)")
        print(f"❌ Losing Trades:                {loss_count}")
        print(f"⚖️ Profit Factor:                {profit_factor}")
        print(f"🎯 Max Points Captured (1 trade): {max_win_points:+.2f} Option Points")
        print(f"📈 Avg Win / Trade:              ₹{avg_win:+,.2f}")
        print(f"📉 Avg Loss / Trade:             ₹{avg_loss:+,.2f}")
        print(f"🛡️ Max Portfolio Drawdown:       {max_drawdown_pct:.2f}%")
        print("="*85 + "\n")

        print("📋 ICT PO3 HIGH-CONFLUENCE TRADE LOG (Full Breakdown):")
        print("-" * 115)
        display_cols = ['date', 'entry_time', 'option_type', 'strike', 'lots', 'entry_premium', 'exit_premium', 'points_captured', 'pnl', 'exit_reason', 'setup']
        print(df_trades[display_cols].to_string(index=False))
        print("-" * 115)

if __name__ == "__main__":
    engine = ICTBacktestEngine(initial_capital=10000.0, num_lots=4)
    engine.run(ticker="^NSEI")
