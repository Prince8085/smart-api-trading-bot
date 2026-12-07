import os
import json
import logging
import pandas as pd
import numpy as np
from datetime import datetime

logger = logging.getLogger(__name__)

# Safe optional import of Groq
try:
    from groq import Groq
    GROQ_AVAILABLE = True
except ImportError:
    GROQ_AVAILABLE = False

class DeepSeekModel:
    def __init__(self, api_key=None):
        """
        Initialize DeepSeek / Groq Model Integration
        """
        self.api_key = api_key or os.getenv("GROQ_API_KEY")
        self.model_name = "llama-3.3-70b-versatile"
        self.client = None
        self._initialize_client()
    
    def _initialize_client(self):
        """Initialize Groq client"""
        try:
            if not self.api_key or not GROQ_AVAILABLE:
                logger.warning("Groq API key not provided or groq package missing. DeepSeek model will operate in offline mode.")
                return
            
            self.client = Groq(api_key=self.api_key)
            logger.info("Groq client initialized successfully")
        except Exception as e:
            logger.error(f"Error initializing Groq client: {str(e)}")
    
    def _prepare_market_context(self, symbol, data, market_context):
        """Format market context into structured prompt"""
        historical_data_str = "Recent price data:\n"
        if data is not None and not data.empty:
            recent_data = data.tail(5).reset_index()
            for _, row in recent_data.iterrows():
                ts = row['timestamp'].strftime('%Y-%m-%d %H:%M') if 'timestamp' in row and hasattr(row['timestamp'], 'strftime') else str(row.get('timestamp', ''))
                historical_data_str += f"{ts}: Open: {row.get('open',0):.2f}, High: {row.get('high',0):.2f}, Low: {row.get('low',0):.2f}, Close: {row.get('close',0):.2f}\n"
        
        technical_indicators_str = "Technical indicators:\n"
        if 'technical_indicators' in market_context:
            for indicator, value in market_context['technical_indicators'].items():
                if isinstance(value, (int, float)):
                    technical_indicators_str += f"{indicator}: {value:.4f}\n"
                else:
                    technical_indicators_str += f"{indicator}: {value}\n"
        
        option_chain_str = "Option chain summary:\n"
        if 'option_chain' in market_context and 'summary' in market_context['option_chain']:
            option_summary = market_context['option_chain']['summary']
            if isinstance(option_summary, dict):
                for key, value in option_summary.items():
                    option_chain_str += f"{key}: {value}\n"
            else:
                option_chain_str += f"{option_summary}\n"
        
        news_str = "Recent news sentiment:\n"
        if 'news' in market_context and 'articles' in market_context['news']:
            for article in market_context['news']['articles'][:3]:
                news_str += f"- {article.get('title')}: {article.get('sentiment')}\n"
        
        full_context = f"""
        Analyze financial instrument {symbol} for intraday F&O trading:
        {historical_data_str}
        {technical_indicators_str}
        {option_chain_str}
        {news_str}
        Current Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}
        
        Provide JSON output:
        {{
            "recommendation": "BUY/SELL/HOLD",
            "confidence": 0.XX,
            "analysis": "brief explanation"
        }}
        """
        return full_context

    def analyze(self, symbol, data, market_context=None):
        """Analyze instrument with DeepSeek model or heuristic fallback"""
        try:
            if not self.client:
                return {
                    'action': "HOLD",
                    'confidence': 0.50,
                    'prediction': 0,
                    'analysis': "DeepSeek API client offline"
                }

            prompt = self._prepare_market_context(symbol, data, market_context or {})
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": "You are a professional quantitative trader and market analyst."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.2,
                max_tokens=500
            )

            analysis_text = response.choices[0].message.content
            rec = "HOLD"
            conf = 0.50

            if "BUY" in analysis_text.upper():
                rec = "BUY"
                conf = 0.75
            elif "SELL" in analysis_text.upper():
                rec = "SELL"
                conf = 0.75

            return {
                'action': rec,
                'confidence': conf,
                'prediction': 1 if rec == "BUY" else (-1 if rec == "SELL" else 0),
                'analysis': analysis_text[:200]
            }
        except Exception as e:
            logger.error(f"Error in DeepSeek model analyze: {str(e)}")
            return {
                'action': "HOLD",
                'confidence': 0.50,
                'prediction': 0,
                'analysis': str(e)
            }
