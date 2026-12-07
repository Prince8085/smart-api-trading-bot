import logging
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime

from app.utils.technical_analyzer import TechnicalAnalyzer
from app.utils.smc_analyzer import SmartMoneyAnalyzer

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("3M_Compounding_Backtest")

class CompoundingBacktestEngine:
    def __init__(self, initial_capital=10000.0, capital_allocation_pct=0.60, lot_size=25):
        self.initial_capital = float(initial_capital)
        self.current_capital = float(initial_capital)
        self.capital_allocation_pct = capital_allocation_pct  # 60% of equity per trade
        self.lot_size = lot_size
        
        self.smc = SmartMoneyAnalyzer(swing_lookback=12)
        self.ta = TechnicalAnalyzer()

        self.trades_history = []
        self.equity_curve = [initial_capital]
        self.lot_scaling_history = []

    def run_backtest(self, ticker="^NSEI", period="60d", interval="5m"):
        logger.info(f"Fetching {period} ({interval}) intraday candles for {ticker}...")
        df = yf.download(ticker, period=period, interval=interval, progress=False)

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0].lower() for col in df.columns]
        else:
            df.columns = [col.lower() for col in df.columns]

        df = df[['open', 'high', 'low', 'close', 'volume']].dropna()
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = pd.to_numeric(df[col], errors='coerce')

        logger.info(f"Loaded {len(df)} candles for timeframe {interval} ({df.index[0]} to {df.index[-1]})")

        active_trade = None
        current_date_str = ""

        # Loop through candles after warm-up
        warmup = 60 if interval == "5m" else 120
        for i in range(warmup, len(df)):
            candle_time = df.index[i]
            date_str = candle_time.strftime('%Y-%m-%d')
            time_str = candle_time.strftime('%H:%M')

            if date_str != current_date_str:
                current_date_str = date_str

            current_spot = float(df['close'].iloc[i])

            # -------------------------------------------------------------
            # 1. POSITION MONITORING & DYNAMIC TRAILING
            # -------------------------------------------------------------
            if active_trade is not None:
                option_type = active_trade['option_type']
                entry_spot = active_trade['entry_spot']
                entry_premium = active_trade['entry_premium']
                delta = 0.55  # ATM Option Delta

                if option_type == "CE":
                    spot_diff = current_spot - entry_spot
                else:
                    spot_diff = entry_spot - current_spot

                current_premium = round(max(1.0, entry_premium + (spot_diff * delta)), 2)
                active_trade['current_premium'] = current_premium

                # Track Peak Premium for Trailing Stop-Loss
                if current_premium > active_trade['peak_premium']:
                    active_trade['peak_premium'] = current_premium
                    points_gained = current_premium - entry_premium
                    if points_gained >= 25:
                        new_tsl = round(max(active_trade['tsl_premium'], current_premium - 25.0), 2)
                        active_trade['tsl_premium'] = new_tsl

                exit_triggered = False
                exit_reason = ""

                # Big Target (80 - 120 Option Points Target)
                if current_premium >= active_trade['target_premium']:
                    exit_triggered = True
                    exit_reason = "🎯 BIG_TARGET_80_100_PTS_HIT"

                # Trailing SL Hit
                elif current_premium <= active_trade['tsl_premium']:
                    exit_triggered = True
                    exit_reason = "TRAILING_SL_HIT"

                # Tight Initial SL Hit (15-20 Option Points)
                elif current_premium <= active_trade['sl_premium']:
                    exit_triggered = True
                    exit_reason = "INITIAL_TIGHT_SL_HIT"

                # 3:15 PM Intraday Auto Square-Off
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
                        "capital_after": round(self.current_capital, 2)
                    }

                    self.trades_history.append(trade_record)
                    self.lot_scaling_history.append({
                        "trade_no": len(self.trades_history),
                        "date": date_str,
                        "capital_before": round(self.current_capital - trade_pnl, 2),
                        "lots": active_trade['lots'],
                        "trade_pnl": trade_pnl,
                        "capital_after": round(self.current_capital, 2)
                    })

                    active_trade = None

            # -------------------------------------------------------------
            # 2. SMC LIQUIDITY HUNT & COMPOUNDING LOT SIZE SELECTION
            # -------------------------------------------------------------
            if active_trade is None and ("09:20" <= time_str <= "14:45"):
                df_window = df.iloc[i-55:i+1].copy()
                smc_res = self.smc.analyze(df_window)

                smc_signal = smc_res.get('signal')
                conf = smc_res.get('confidence', 0.5)

                if smc_signal in ["BUY_CE_SMC", "BUY_PE_SMC"] and conf >= 0.85:
                    option_type = "CE" if "CE" in smc_signal else "PE"
                    atm_strike = round(current_spot / 50) * 50

                    entry_premium = round(current_spot * 0.005, 2)
                    if entry_premium <= 0:
                        entry_premium = 100.0

                    # Dynamic Capital Compounding Sizing
                    # As capital increases, lot size increases proportionally!
                    trade_allocation = self.current_capital * self.capital_allocation_pct
                    margin_per_lot = entry_premium * self.lot_size
                    
                    lots = max(1, int(trade_allocation / max(1.0, margin_per_lot)))
                    quantity = int(lots * self.lot_size)

                    # Dynamic SL & Target
                    sl_premium = round(max(1.0, entry_premium - 20.0), 2)
                    target_premium = round(entry_premium + 90.0, 2)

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
                        "quantity": quantity
                    }

        return self.print_report(interval=interval)

    def print_report(self, interval="5m"):
        if not self.trades_history:
            print(f"❌ No trades executed for timeframe {interval}.")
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

        min_lots = df_trades['lots'].min()
        max_lots = df_trades['lots'].max()

        print("\n" + "="*85)
        print(f"🚀 COMPOUNDING F&O OPTION BUYING BACKTEST ({interval.upper()} CANDLES - REAL DATA)")
        print("="*85)
        print(f"💰 Starting Capital:             ₹{self.initial_capital:,.2f}")
        print(f"📈 Final Account Balance:        ₹{self.current_capital:,.2f}")
        print(f"💵 Net Total Profit (PnL):       ₹{total_pnl:+,.2f}")
        print(f"🔥 Compounded Return (ROI %):    {roi_pct:+.2f}%")
        print("-" * 85)
        print(f"🔢 Total Precision SMC Trades:  {total_trades} Trades")
        print(f"✅ Winning Trades:               {win_count} ({win_rate:.1f}%)")
        print(f"❌ Losing Trades:                {loss_count}")
        print(f"⚖️ Profit Factor:                {profit_factor}")
        print(f"📦 Lot Size Scaling Range:      {min_lots} Lots  -->  {max_lots} Lots (Dynamic Growth)")
        print(f"🎯 Max Points Captured (1 trade): {max_win_points:+.2f} Option Points")
        print(f"📈 Avg Win / Trade:              ₹{avg_win:+,.2f}")
        print(f"📉 Avg Loss / Trade:             ₹{avg_loss:+,.2f}")
        print(f"🛡️ Max Portfolio Drawdown:       {max_drawdown_pct:.2f}%")
        print("="*85 + "\n")

        print("📊 DYNAMIC LOT SCALING PROGRESSION (Capital Growth Journey):")
        print("-" * 90)
        df_lots = pd.DataFrame(self.lot_scaling_history)
        print(df_lots[['trade_no', 'date', 'capital_before', 'lots', 'trade_pnl', 'capital_after']].to_string(index=False))
        print("-" * 90)

if __name__ == "__main__":
    print("\n=========================================================================")
    print("🔥 RUNNING 3-MONTH INTRADAY COMPOUNDING BACKTEST (5-MIN CANDLES)")
    print("=========================================================================")
    engine_5m = CompoundingBacktestEngine(initial_capital=10000.0)
    engine_5m.run_backtest(period="60d", interval="5m")

    print("\n=========================================================================")
    print("⚡ RUNNING HIGH-FREQUENCY COMPOUNDING BACKTEST (1-MIN CANDLES)")
    print("=========================================================================")
    engine_1m = CompoundingBacktestEngine(initial_capital=10000.0)
    engine_1m.run_backtest(period="7d", interval="1m")
