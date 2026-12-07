import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split, GridSearchCV
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score
import joblib
import os
import logging

logger = logging.getLogger(__name__)

class MLModel:
    def __init__(self, model_path=None):
        """
        Initialize the ML model
        """
        self.model = None
        self.scaler = StandardScaler()
        self.features = []
        self.model_path = model_path or 'app/models/saved/ml_model.joblib'
        
        if os.path.exists(self.model_path):
            self._load_model()
        else:
            self.model = RandomForestClassifier(
                n_estimators=100,
                max_depth=10,
                random_state=42
            )

    def _load_model(self):
        try:
            model_data = joblib.load(self.model_path)
            self.model = model_data['model']
            self.scaler = model_data['scaler']
            self.features = model_data['features']
            logger.info(f"Loaded ML model from {self.model_path}")
        except Exception as e:
            logger.error(f"Error loading model: {str(e)}")
            self.model = RandomForestClassifier(n_estimators=100, max_depth=10, random_state=42)

    def _save_model(self):
        try:
            os.makedirs(os.path.dirname(self.model_path), exist_ok=True)
            model_data = {'model': self.model, 'scaler': self.scaler, 'features': self.features}
            joblib.dump(model_data, self.model_path)
        except Exception as e:
            logger.error(f"Error saving model: {str(e)}")

    def _prepare_features(self, data, technical_indicators=None):
        if data is None or data.empty or 'close' not in data.columns:
            return None
        
        df = data.copy()
        df['returns'] = df['close'].pct_change()
        df['log_returns'] = np.log(df['close'] / df['close'].shift(1))
        
        for window in [5, 10, 20]:
            df[f'ma_{window}'] = df['close'].rolling(window=window).mean()
            df[f'volatility_{window}'] = df['returns'].rolling(window=window).std()

        if technical_indicators:
            for k, v in technical_indicators.items():
                if isinstance(v, (int, float)):
                    df[k] = v

        df.fillna(0, inplace=True)
        feature_cols = [c for c in df.columns if c not in ['open', 'high', 'low', 'close', 'volume']]
        self.features = feature_cols
        
        X = df[feature_cols].values
        if len(X) > 0:
            X = self.scaler.fit_transform(X)
        return X

    def predict(self, data, technical_indicators=None):
        try:
            if data is None or data.empty or len(data) < 5:
                return {'action': "HOLD", 'confidence': 0.50, 'prediction': 0}

            X = self._prepare_features(data, technical_indicators)
            if X is None or len(X) == 0:
                return {'action': "HOLD", 'confidence': 0.50, 'prediction': 0}

            X_pred = X[-1].reshape(1, -1)
            
            # Check if model is fitted
            if not hasattr(self.model, 'classes_'):
                # Heuristic prediction when model hasn't been trained on history
                recent_change = (data['close'].iloc[-1] - data['close'].iloc[-5]) / data['close'].iloc[-5]
                action = "BUY" if recent_change > 0.005 else ("SELL" if recent_change < -0.005 else "HOLD")
                return {'action': action, 'confidence': 0.65 if action != "HOLD" else 0.5, 'prediction': 1 if action == "BUY" else (-1 if action == "SELL" else 0)}

            pred = self.model.predict(X_pred)[0]
            probs = self.model.predict_proba(X_pred)[0]
            confidence = float(np.max(probs))

            action = "BUY" if pred == 1 else ("SELL" if pred == -1 else "HOLD")
            return {'action': action, 'confidence': confidence, 'prediction': int(pred)}
        except Exception as e:
            logger.error(f"Error making ML prediction: {str(e)}")
            return {'action': "HOLD", 'confidence': 0.50, 'prediction': 0, 'error': str(e)}
