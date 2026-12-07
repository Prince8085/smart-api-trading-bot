import numpy as np
import pandas as pd
from sklearn.preprocessing import MinMaxScaler
import os
import logging

logger = logging.getLogger(__name__)

# Safe optional import of TensorFlow
try:
    import tensorflow as tf
    from tensorflow.keras.models import Sequential, load_model
    from tensorflow.keras.layers import LSTM, Dense, Dropout, BatchNormalization
    TF_AVAILABLE = True
except ImportError:
    TF_AVAILABLE = False
    logger.warning("TensorFlow not installed. DeepLearningModel will operate in lightweight mode.")

class DeepLearningModel:
    def __init__(self, model_path=None):
        """
        Initialize the Deep Learning model
        """
        self.model = None
        self.scaler = MinMaxScaler(feature_range=(0, 1))
        self.sequence_length = 60
        self.model_path = model_path or 'app/models/saved/dl_model.h5'
        self.scaler_path = model_path or 'app/models/saved/dl_scaler.npy'
        
        if TF_AVAILABLE and os.path.exists(self.model_path):
            self._load_model()
        elif TF_AVAILABLE:
            self._build_model()
    
    def _build_model(self):
        """Build the LSTM model architecture"""
        if not TF_AVAILABLE:
            return
        try:
            self.model = Sequential([
                LSTM(units=50, return_sequences=True, input_shape=(self.sequence_length, 1)),
                Dropout(0.2),
                BatchNormalization(),
                LSTM(units=50, return_sequences=False),
                Dropout(0.2),
                Dense(units=25, activation='relu'),
                Dense(units=3, activation='softmax')
            ])
            self.model.compile(optimizer='adam', loss='sparse_categorical_crossentropy', metrics=['accuracy'])
            logger.info("Deep Learning LSTM model built successfully")
        except Exception as e:
            logger.error(f"Error building DL model: {str(e)}")
    
    def _load_model(self):
        """Load model from disk"""
        if not TF_AVAILABLE:
            return
        try:
            self.model = load_model(self.model_path)
            logger.info(f"Loaded Deep Learning model from {self.model_path}")
        except Exception as e:
            logger.error(f"Error loading Deep Learning model: {str(e)}")

    def predict(self, data, technical_indicators=None):
        """
        Make predictions using the Deep Learning model or trend heuristic
        """
        try:
            if not TF_AVAILABLE or self.model is None or len(data) < self.sequence_length:
                # Lightweight trend heuristic fallback
                if data is not None and not data.empty and len(data) > 5:
                    recent_return = (data['close'].iloc[-1] - data['close'].iloc[-5]) / data['close'].iloc[-5]
                    if recent_return > 0.005:
                        action = "BUY"
                        confidence = 0.65
                    elif recent_return < -0.005:
                        action = "SELL"
                        confidence = 0.65
                    else:
                        action = "HOLD"
                        confidence = 0.50
                else:
                    action = "HOLD"
                    confidence = 0.50

                return {
                    'action': action,
                    'confidence': confidence,
                    'prediction': 1 if action == "BUY" else (-1 if action == "SELL" else 0),
                    'fallback_mode': True
                }

            # Prepare data sequence for LSTM
            close_prices = data['close'].values.reshape(-1, 1)
            scaled_data = self.scaler.fit_transform(close_prices)
            X = np.array([scaled_data[-self.sequence_length:, 0]])
            X = np.reshape(X, (X.shape[0], X.shape[1], 1))
            
            probs = self.model.predict(X, verbose=0)[0]
            pred_class = np.argmax(probs)
            confidence = float(probs[pred_class])

            action_map = {0: "HOLD", 1: "BUY", 2: "SELL"}
            prediction_val_map = {0: 0, 1: 1, 2: -1}

            return {
                'action': action_map.get(pred_class, "HOLD"),
                'confidence': confidence,
                'prediction': prediction_val_map.get(pred_class, 0),
                'class_probabilities': {
                    'hold': float(probs[0]),
                    'buy': float(probs[1]) if len(probs) > 1 else 0.0,
                    'sell': float(probs[2]) if len(probs) > 2 else 0.0
                }
            }
        except Exception as e:
            logger.error(f"Error in DL prediction: {str(e)}")
            return {'action': "HOLD", 'confidence': 0.5, 'prediction': 0, 'error': str(e)}
