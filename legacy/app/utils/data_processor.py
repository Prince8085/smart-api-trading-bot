import pandas as pd
import numpy as np
import logging

logger = logging.getLogger(__name__)

class DataProcessor:
    """
    High-Speed Ultra-Lean Data Processor for Intraday Options Trading.
    Strips out 40+ lagging indicators to keep execution latency < 10ms.
    """
    def __init__(self):
        pass
    
    def process(self, data):
        try:
            if data is None or data.empty:
                return data
            
            df = data.copy()
            if not isinstance(df.index, pd.DatetimeIndex):
                if 'timestamp' in df.columns:
                    df['timestamp'] = pd.to_datetime(df['timestamp'])
                    df.set_index('timestamp', inplace=True)

            df.ffill(inplace=True)
            
            # Basic Price & Return Metrics
            df['returns'] = df['close'].pct_change()
            df['log_returns'] = np.log(df['close'] / df['close'].shift(1))
            df['range'] = df['high'] - df['low']
            
            # Fast ATR for Position Sizing
            tr1 = df['high'] - df['low']
            tr2 = (df['high'] - df['close'].shift(1)).abs()
            tr3 = (df['low'] - df['close'].shift(1)).abs()
            df['tr'] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
            df['atr_14'] = df['tr'].rolling(window=14).mean()

            df.dropna(inplace=True)
            return df

        except Exception as e:
            logger.error(f"Error in fast DataProcessor: {str(e)}")
            return data
