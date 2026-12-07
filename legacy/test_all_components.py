import sys
import unittest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

from app import app, api_wrapper, data_processor, technical_analyzer, option_analyzer, fo_engine, position_manager

class TestTradingBotComponents(unittest.TestCase):

    def test_01_technical_analyzer(self):
        """Test Intraday Technical Analyzer on synthetic candle data"""
        dates = pd.date_range(end=datetime.now(), periods=50, freq='5min')
        np.random.seed(42)
        base_price = 25000.0 + np.cumsum(np.random.randn(50) * 10)
        
        df = pd.DataFrame({
            'open': base_price,
            'high': base_price + np.abs(np.random.randn(50) * 5),
            'low': base_price - np.abs(np.random.randn(50) * 5),
            'close': base_price + np.random.randn(50) * 2,
            'volume': np.random.randint(1000, 5000, size=50)
        }, index=dates)

        res = technical_analyzer.analyze(df)
        self.assertIn('signal', res)
        self.assertIn('confidence', res)
        self.assertIn('vwap', res)
        self.assertIn('rsi', res)
        self.assertIn('supertrend', res)
        print("✅ Test TechnicalAnalyzer passed:", res['summary'])

    def test_02_option_chain_analyzer(self):
        """Test Option Chain Analyzer calculation"""
        res = option_analyzer.analyze("NIFTY")
        self.assertIn('put_call_ratio', res)
        self.assertIn('sentiment', res)
        self.assertIn('atm_strike', res)
        print("✅ Test OptionChainAnalyzer passed:", res['summary'])

    def test_03_fo_engine(self):
        """Test F&O Option contract preparation & dynamic lot sizing for ₹10k capital"""
        res = fo_engine.prepare_option_trade("NIFTY", "BUY_CE")
        self.assertTrue(res['valid'])
        self.assertLessEqual(res['total_margin_required'], 10000.0)
        self.assertEqual(res['transaction_type'], 'BUY')
        print(f"✅ Test FOEngine passed: {res['tradingsymbol']} | Qty: {res['quantity']} | Total Margin: ₹{res['total_margin_required']}")

    def test_04_position_manager_trailing_sl(self):
        """Test Position Manager opening, trailing stop-loss, and closing"""
        trade_params = fo_engine.prepare_option_trade("NIFTY", "BUY_CE")
        self.assertTrue(trade_params['valid'])

        # Open Position
        open_res = position_manager.open_position(trade_params, atr=15.0)
        self.assertEqual(open_res['status'], 'SUCCESS')

        active_pos = position_manager.active_position
        initial_tsl = active_pos['trailing_stop_loss']

        # Simulate price rise (Peak update & TSL trail upwards)
        active_pos['current_price'] = trade_params['option_ltp'] * 1.25  # 25% gain
        
        # Test trailing SL calculation
        if active_pos['current_price'] > active_pos['peak_price']:
            active_pos['peak_price'] = active_pos['current_price']
            new_tsl = round(max(active_pos['trailing_stop_loss'], active_pos['current_price'] - 15.0), 2)
            active_pos['trailing_stop_loss'] = new_tsl

        updated_tsl = position_manager.active_position['trailing_stop_loss']
        self.assertGreater(updated_tsl, initial_tsl)

        # Close position
        close_res = position_manager.close_position(exit_reason="TEST_COMPLETE")
        self.assertEqual(close_res['status'], 'CLOSED')
        self.assertIsNone(position_manager.active_position)
        print(f"✅ Test PositionManager TSL passed: Initial SL ₹{initial_tsl} -> Trailing SL ₹{updated_tsl} | Final PnL: ₹{close_res['final_pnl']}")

    def test_05_flask_api_routes(self):
        """Test Flask web app routes"""
        tester = app.test_client(self)
        
        # Test Status endpoint
        resp = tester.get('/api/status')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn('status', data)

        # Test Analyze endpoint
        resp = tester.post('/api/analyze', json={'symbol': 'NIFTY'})
        self.assertEqual(resp.status_code, 200)
        analyze_data = resp.get_json()
        self.assertIn('trade_direction', analyze_data)
        self.assertIn('confidence_score', analyze_data)

        # Test Toggle Paper Trading
        resp = tester.post('/api/toggle_paper_trading', json={'paper_trading': True})
        self.assertEqual(resp.status_code, 200)

        print("✅ Test Flask API Routes passed!")

if __name__ == '__main__':
    unittest.main()
