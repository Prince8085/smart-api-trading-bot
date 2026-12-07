import logging
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)

class SmartMoneyAnalyzer:
    """
    Advanced Institutional Smart Money Concepts (SMC) & Liquidity Hunting Engine.
    Features:
    1. Multi-Timeframe Confluence (15-Min HTF Bias + 5-Min Liquidity Sweep)
    2. Initial Balance (IBH / IBL) Stop Loss Hunt Detection (9:15 - 10:15 AM range)
    3. Liquidity Sweeps (Equal Highs/Lows, BSL, SSL)
    4. Fair Value Gaps (FVG) & Order Blocks (OB)
    """
    def __init__(self, swing_lookback=12):
        self.swing_lookback = swing_lookback

    def calculate_initial_balance(self, df):
        """Calculate Initial Balance High (IBH) and Low (IBL) from 9:15 to 10:15 AM"""
        try:
            if df.empty:
                return None, None
            
            # Filter candles between 09:15 and 10:15 AM
            df_time = df.copy()
            if hasattr(df_time.index, 'time'):
                ib_candles = df_time.between_time('09:15', '10:15')
                if not ib_candles.empty:
                    return float(ib_candles['high'].max()), float(ib_candles['low'].min())
            
            # Fallback if timeframe index doesn't have time attribute
            return float(df['high'].iloc[:12].max()), float(df['low'].iloc[:12].min())
        except Exception as e:
            logger.error(f"Error calculating Initial Balance: {str(e)}")
            return None, None

    def find_swing_levels(self, df):
        """Identify Buy-Side Liquidity (BSL) and Sell-Side Liquidity (SSL) pools"""
        highs = df['high'].values
        lows = df['low'].values
        
        swing_highs = []
        swing_lows = []
        
        for i in range(self.swing_lookback, len(df) - self.swing_lookback):
            if highs[i] == max(highs[i - self.swing_lookback : i + self.swing_lookback + 1]):
                swing_highs.append((df.index[i], highs[i]))
            if lows[i] == min(lows[i - self.swing_lookback : i + self.swing_lookback + 1]):
                swing_lows.append((df.index[i], lows[i]))
                
        return swing_highs, swing_lows

    def detect_fair_value_gaps(self, df):
        """Detect Bullish and Bearish Fair Value Gaps (FVG)"""
        fvgs = []
        highs = df['high'].values
        lows = df['low'].values
        closes = df['close'].values
        
        for i in range(2, len(df)):
            # Bullish FVG
            if lows[i] > highs[i - 2]:
                fvg_size = lows[i] - highs[i - 2]
                if fvg_size > (closes[i] * 0.0008):
                    fvgs.append({
                        'type': 'BULLISH_FVG',
                        'index': df.index[i],
                        'top': lows[i],
                        'bottom': highs[i - 2],
                        'size': fvg_size
                    })
            # Bearish FVG
            elif highs[i] < lows[i - 2]:
                fvg_size = lows[i - 2] - highs[i]
                if fvg_size > (closes[i] * 0.0008):
                    fvgs.append({
                        'type': 'BEARISH_FVG',
                        'index': df.index[i],
                        'top': lows[i - 2],
                        'bottom': highs[i],
                        'size': fvg_size
                    })
        return fvgs

    def analyze(self, data, htf_data=None):
        """
        Multi-Timeframe SMC & Liquidity Hunt Analysis.
        Args:
            data (DataFrame): 5-Min / 1-Min Intraday Candles
            htf_data (DataFrame, optional): 15-Min High-Timeframe Candles for Macro Bias
        """
        try:
            if data is None or data.empty or len(data) < 30:
                return self._empty_result()

            df = data.copy()
            ibh, ibl = self.calculate_initial_balance(df)
            swing_highs, swing_lows = self.find_swing_levels(df)
            fvgs = self.detect_fair_value_gaps(df)

            if not swing_highs or not swing_lows:
                return self._empty_result()

            recent_bsl = max([sh[1] for sh in swing_highs[-3:]]) if swing_highs else df['high'].max()
            recent_ssl = min([sl[1] for sl in swing_lows[-3:]]) if swing_lows else df['low'].min()

            latest = df.iloc[-1]
            prev = df.iloc[-2]

            current_close = float(latest['close'])
            current_high = float(latest['high'])
            current_low = float(latest['low'])
            prev_high = float(prev['high'])
            prev_low = float(prev['low'])

            # High Timeframe (15-Min) Trend Bias Check
            htf_bias = "NEUTRAL"
            if htf_data is not None and not htf_data.empty and len(htf_data) >= 20:
                htf_close = float(htf_data['close'].iloc[-1])
                htf_ema50 = float(htf_data['close'].ewm(span=50, adjust=False).mean().iloc[-1])
                htf_bias = "BULLISH" if htf_close > htf_ema50 else "BEARISH"

            # Liquidity Sweep Detections
            bullish_sweep = (current_low < recent_ssl or prev_low < recent_ssl) and (current_close > recent_ssl)
            bearish_sweep = (current_high > recent_bsl or prev_high > recent_bsl) and (current_close < recent_bsl)

            # Initial Balance (IB) Sweeps
            ib_bullish_sweep = False
            ib_bearish_sweep = False
            if ibl is not None and ibh is not None:
                ib_bullish_sweep = (current_low < ibl or prev_low < ibl) and (current_close > ibl)
                ib_bearish_sweep = (current_high > ibh or prev_high > ibh) and (current_close < ibh)

            latest_fvg = fvgs[-1] if fvgs else None
            has_bullish_fvg = latest_fvg and latest_fvg['type'] == 'BULLISH_FVG'
            has_bearish_fvg = latest_fvg and latest_fvg['type'] == 'BEARISH_FVG'

            # Decision Logic
            signal = "HOLD"
            confidence = 0.50
            setup_name = "NONE"

            # Bullish Confluence
            if (bullish_sweep or ib_bullish_sweep) and (htf_bias == "BULLISH" or has_bullish_fvg):
                signal = "BUY_CE_SMC"
                confidence = 0.95
                setup_name = "INSTITUTIONAL_BULLISH_SWEEP + HTF_CONFLUENCE"
            elif bullish_sweep or ib_bullish_sweep:
                signal = "BUY_CE_SMC"
                confidence = 0.88
                setup_name = "BULLISH_LIQUIDITY_SWEEP"

            # Bearish Confluence
            elif (bearish_sweep or ib_bearish_sweep) and (htf_bias == "BEARISH" or has_bearish_fvg):
                signal = "BUY_PE_SMC"
                confidence = 0.95
                setup_name = "INSTITUTIONAL_BEARISH_SWEEP + HTF_CONFLUENCE"
            elif bearish_sweep or ib_bearish_sweep:
                signal = "BUY_PE_SMC"
                confidence = 0.88
                setup_name = "BEARISH_LIQUIDITY_SWEEP"

            summary = (
                f"SMC Engine [{signal} | Setup: {setup_name} | Conf: {confidence:.2f}]: "
                f"HTF Bias: {htf_bias}, BSL: {recent_bsl:.2f}, SSL: {recent_ssl:.2f}, IBH: {ibh}, IBL: {ibl}."
            )

            return {
                'signal': signal,
                'confidence': confidence,
                'setup_name': setup_name,
                'htf_bias': htf_bias,
                'recent_bsl': recent_bsl,
                'recent_ssl': recent_ssl,
                'ibh': ibh,
                'ibl': ibl,
                'bullish_sweep': bullish_sweep or ib_bullish_sweep,
                'bearish_sweep': bearish_sweep or ib_bearish_sweep,
                'has_bullish_fvg': has_bullish_fvg,
                'has_bearish_fvg': has_bearish_fvg,
                'summary': summary
            }

        except Exception as e:
            logger.error(f"Error in SMC Analysis: {str(e)}")
            return self._empty_result()

    def _empty_result(self):
        return {
            'signal': "HOLD",
            'confidence': 0.50,
            'setup_name': "NONE",
            'htf_bias': "NEUTRAL",
            'recent_bsl': 0.0,
            'recent_ssl': 0.0,
            'ibh': None,
            'ibl': None,
            'bullish_sweep': False,
            'bearish_sweep': False,
            'has_bullish_fvg': False,
            'has_bearish_fvg': False,
            'summary': "SMC Liquidity Data Unavailable"
        }
