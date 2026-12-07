import logging
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)

class ICTPowerOfThreeAnalyzer:
    """
    ICT (Inner Circle Trader) Power of 3 (PO3 / AMD Model) Analyzer.
    Framework:
    1. Accumulation Phase (A): 9:15 - 10:00 AM IST Opening Consolidation Range.
    2. Manipulation Phase (M): Judas Swing / Stop-Loss Hunt sweeping Accumulation Range High/Low.
    3. Distribution Phase (D): High-Velocity Institutional Expansion move.
    4. PD Arrays: Premium (>50% Equilibrium) vs Discount (<50% Equilibrium) Zone Filter.
    """
    def __init__(self, accumulation_bars=9):
        self.accumulation_bars = accumulation_bars  # ~45 mins (9 x 5min candles)

    def calculate_dealing_range_equilibrium(self, df):
        """Calculate 50% Equilibrium level of the daily Dealing Range"""
        try:
            if df.empty:
                return None, "EQUILIBRIUM"
            
            day_high = float(df['high'].max())
            day_low = float(df['low'].min())
            equilibrium = (day_high + day_low) / 2.0
            
            current_close = float(df['close'].iloc[-1])
            zone = "PREMIUM" if current_close > equilibrium else "DISCOUNT"
            return equilibrium, zone
        except Exception as e:
            logger.error(f"Error calculating PD Array Equilibrium: {str(e)}")
            return None, "EQUILIBRIUM"

    def detect_accumulation_range(self, df):
        """Detect Accumulation Range High (ARH) and Low (ARL) from market open (first ~45 mins)"""
        try:
            if len(df) < self.accumulation_bars:
                return None, None
            
            acc_candles = df.iloc[:self.accumulation_bars]
            arh = float(acc_candles['high'].max())
            arl = float(acc_candles['low'].min())
            return arh, arl
        except Exception as e:
            logger.error(f"Error calculating Accumulation Range: {str(e)}")
            return None, None

    def analyze(self, data):
        """
        Perform ICT PO3 (AMD) & PD Array Analysis.
        Returns ICT precision signal for Option Buying.
        """
        try:
            if data is None or data.empty or len(data) < 20:
                return self._empty_result()

            df = data.copy()
            equilibrium, pd_zone = self.calculate_dealing_range_equilibrium(df)
            arh, arl = self.detect_accumulation_range(df)

            if arh is None or arl is None:
                return self._empty_result()

            latest = df.iloc[-1]
            prev = df.iloc[-2]

            current_close = float(latest['close'])
            current_high = float(latest['high'])
            current_low = float(latest['low'])
            prev_high = float(prev['high'])
            prev_low = float(prev['low'])

            # -------------------------------------------------------------
            # 1. JUDAS SWING MANIPULATION DETECTION
            # -------------------------------------------------------------
            # Bullish Judas Swing: Swept ARL (Accumulation Low) into DISCOUNT zone, now reversing UP
            bullish_judas = (current_low < arl or prev_low < arl) and (current_close > arl) and (pd_zone == "DISCOUNT")

            # Bearish Judas Swing: Swept ARH (Accumulation High) into PREMIUM zone, now reversing DOWN
            bearish_judas = (current_high > arh or prev_high > arh) and (current_close < arh) and (pd_zone == "PREMIUM")

            # -------------------------------------------------------------
            # 2. ICT FAIR VALUE GAP DISPLACEMENT
            # -------------------------------------------------------------
            has_bullish_displacement = False
            has_bearish_displacement = False

            if len(df) >= 3:
                c1_high = float(df['high'].iloc[-3])
                c3_low = float(df['low'].iloc[-1])
                c1_low = float(df['low'].iloc[-3])
                c3_high = float(df['high'].iloc[-1])

                if c3_low > c1_high:
                    has_bullish_displacement = True
                elif c3_high < c1_low:
                    has_bearish_displacement = True

            # -------------------------------------------------------------
            # 3. ICT SIGNAL DERIVATION
            # -------------------------------------------------------------
            signal = "HOLD"
            confidence = 0.50
            phase = "ACCUMULATION"

            if bullish_judas and has_bullish_displacement:
                signal = "BUY_CE_ICT"
                confidence = 0.96
                phase = "DISTRIBUTION_EXPANSION_BULLISH"
            elif bullish_judas:
                signal = "BUY_CE_ICT"
                confidence = 0.89
                phase = "MANIPULATION_JUDAS_SPRING"

            elif bearish_judas and has_bearish_displacement:
                signal = "BUY_PE_ICT"
                confidence = 0.96
                phase = "DISTRIBUTION_EXPANSION_BEARISH"
            elif bearish_judas:
                signal = "BUY_PE_ICT"
                confidence = 0.89
                phase = "MANIPULATION_JUDAS_UPTHRUST"

            summary = (
                f"ICT PO3 Engine [{signal} | Phase: {phase} | Conf: {confidence:.2f}]: "
                f"PD Zone: {pd_zone} (Equilibrium: {equilibrium:.2f}), "
                f"Acc Range: High {arh:.2f} / Low {arl:.2f}, Judas Bull: {bullish_judas}, Judas Bear: {bearish_judas}."
            )

            return {
                'signal': signal,
                'confidence': confidence,
                'phase': phase,
                'pd_zone': pd_zone,
                'equilibrium': equilibrium,
                'arh': arh,
                'arl': arl,
                'bullish_judas': bullish_judas,
                'bearish_judas': bearish_judas,
                'summary': summary
            }

        except Exception as e:
            logger.error(f"Error in ICT PO3 Analysis: {str(e)}")
            return self._empty_result()

    def _empty_result(self):
        return {
            'signal': "HOLD",
            'confidence': 0.50,
            'phase': "UNKNOWN",
            'pd_zone': "EQUILIBRIUM",
            'equilibrium': 0.0,
            'arh': 0.0,
            'arl': 0.0,
            'bullish_judas': False,
            'bearish_judas': False,
            'summary': "ICT PO3 Data Unavailable"
        }
