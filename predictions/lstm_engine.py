"""
LSTM prediction engine.
Uses tensorflow.keras (bundled in TF 2.15) — no separate keras install needed.
"""
import os
import pickle
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime, timedelta
import warnings
warnings.filterwarnings('ignore')

# TF logging suppression
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

try:
    import tensorflow as tf
    tf.get_logger().setLevel('ERROR')
    from tensorflow import keras
    from tensorflow.keras.models import Sequential, load_model
    from tensorflow.keras.layers import LSTM, Dense, Dropout, BatchNormalization
    from tensorflow.keras.callbacks import EarlyStopping, ReduceLROnPlateau
    TF_AVAILABLE = True
except ImportError:
    TF_AVAILABLE = False

from sklearn.preprocessing import MinMaxScaler
import yfinance as yf

from django.conf import settings


ML_DIR = Path(settings.ML_MODELS_DIR)
SEQ_LEN = settings.LSTM_CONFIG['sequence_length']
EPOCHS = settings.LSTM_CONFIG['epochs']
BATCH = settings.LSTM_CONFIG['batch_size']
UNITS = settings.LSTM_CONFIG['units']
DROPOUT = settings.LSTM_CONFIG['dropout']
TRAIN_SPLIT = settings.LSTM_CONFIG['train_split']
MC_PASSES = 50  # Monte-Carlo dropout forward passes


def _fetch_and_engineer(symbol: str) -> pd.DataFrame:
    """Fetch 5 years of data and compute 23 technical features."""
    ticker = yf.Ticker(symbol)
    df = ticker.history(period='5y')

    if df.empty or len(df) < 100:
        raise ValueError(f'Insufficient data for {symbol}')

    df = df[['Open', 'High', 'Low', 'Close', 'Volume']].copy()
    df.dropna(inplace=True)

    c = df['Close']
    h = df['High']
    l = df['Low']
    v = df['Volume']

    # --- Momentum ---
    delta = c.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df['RSI'] = 100 - (100 / (1 + rs))

    # MACD
    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    df['MACD'] = ema12 - ema26
    df['MACD_signal'] = df['MACD'].ewm(span=9, adjust=False).mean()
    df['MACD_hist'] = df['MACD'] - df['MACD_signal']

    # --- Trend ---
    df['EMA_9'] = c.ewm(span=9, adjust=False).mean()
    df['EMA_21'] = c.ewm(span=21, adjust=False).mean()
    df['SMA_50'] = c.rolling(50).mean()
    df['SMA_200'] = c.rolling(200).mean()

    # --- Volatility ---
    sma20 = c.rolling(20).mean()
    std20 = c.rolling(20).std()
    df['BB_upper'] = sma20 + 2 * std20
    df['BB_lower'] = sma20 - 2 * std20
    df['BB_width'] = (df['BB_upper'] - df['BB_lower']) / (sma20 + 1e-9)

    # ATR
    tr = pd.concat([
        h - l,
        (h - c.shift()).abs(),
        (l - c.shift()).abs(),
    ], axis=1).max(axis=1)
    df['ATR'] = tr.rolling(14).mean()

    # --- Volume ---
    df['Vol_SMA20'] = v.rolling(20).mean()
    df['Vol_ratio'] = v / (df['Vol_SMA20'] + 1e-9)

    # --- Returns ---
    df['Return_1d'] = c.pct_change(1)
    df['Return_5d'] = c.pct_change(5)
    df['Return_20d'] = c.pct_change(20)

    # --- Price position ---
    df['High_low_range'] = (c - l) / (h - l + 1e-9)

    df.dropna(inplace=True)
    return df


def _build_model(n_features: int) -> 'keras.Model':
    """Build 3-layer stacked LSTM with MC Dropout."""
    model = Sequential([
        LSTM(UNITS[0], return_sequences=True, input_shape=(SEQ_LEN, n_features)),
        BatchNormalization(),
        Dropout(DROPOUT),

        LSTM(UNITS[1], return_sequences=True),
        BatchNormalization(),
        Dropout(DROPOUT),

        LSTM(UNITS[2], return_sequences=False),
        BatchNormalization(),
        Dropout(DROPOUT),

        Dense(32, activation='relu'),
        Dropout(DROPOUT),
        Dense(1),
    ])
    model.compile(
        optimizer=keras.optimizers.Adam(learning_rate=0.001),
        loss='huber',
        metrics=['mae'],
    )
    return model


def _make_sequences(data: np.ndarray, seq_len: int):
    X, y = [], []
    for i in range(seq_len, len(data)):
        X.append(data[i - seq_len:i])
        y.append(data[i, 0])  # index 0 = Close (after scaling)
    return np.array(X), np.array(y)


def train(symbol: str, progress_callback=None) -> dict:
    """Train LSTM for symbol. Returns metrics dict."""
    if not TF_AVAILABLE:
        raise RuntimeError('TensorFlow not installed. Run: pip install tensorflow==2.15.0')

    df = _fetch_and_engineer(symbol)
    feature_cols = [c for c in df.columns if c not in []]  # all columns

    # Put Close first so index-0 = Close
    cols = ['Close'] + [c for c in df.columns if c != 'Close']
    data = df[cols].values.astype(np.float32)

    split = int(len(data) * TRAIN_SPLIT)
    train_data = data[:split]
    test_data = data[split - SEQ_LEN:]

    scaler = MinMaxScaler(feature_range=(0, 1))
    train_scaled = scaler.fit_transform(train_data)
    test_scaled = scaler.transform(test_data)

    X_train, y_train = _make_sequences(train_scaled, SEQ_LEN)
    X_test, y_test = _make_sequences(test_scaled, SEQ_LEN)

    n_features = data.shape[1]
    model = _build_model(n_features)

    callbacks = [
        EarlyStopping(monitor='val_loss', patience=8, restore_best_weights=True),
        ReduceLROnPlateau(monitor='val_loss', factor=0.5, patience=4, min_lr=1e-6),
    ]

    history = model.fit(
        X_train, y_train,
        epochs=EPOCHS,
        batch_size=BATCH,
        validation_split=0.1,
        callbacks=callbacks,
        verbose=0,
    )

    # Evaluate
    pred_scaled = model.predict(X_test, verbose=0).flatten()

    # Inverse transform: rebuild full matrix, replace Close col, inverse
    dummy = np.zeros((len(pred_scaled), n_features), dtype=np.float32)
    dummy[:, 0] = pred_scaled
    pred_prices = scaler.inverse_transform(dummy)[:, 0]

    dummy2 = np.zeros((len(y_test), n_features), dtype=np.float32)
    dummy2[:, 0] = y_test
    actual_prices = scaler.inverse_transform(dummy2)[:, 0]

    mae = float(np.mean(np.abs(pred_prices - actual_prices)))
    mape = float(np.mean(np.abs((pred_prices - actual_prices) / (actual_prices + 1e-9))) * 100)
    rmse = float(np.sqrt(np.mean((pred_prices - actual_prices) ** 2)))

    # Save model + scaler
    model_path = ML_DIR / f'{symbol}_model.keras'
    scaler_path = ML_DIR / f'{symbol}_scaler.pkl'
    model.save(str(model_path))
    with open(scaler_path, 'wb') as f:
        pickle.dump({'scaler': scaler, 'cols': cols, 'n_features': n_features}, f)

    return {
        'mae': round(mae, 4),
        'mape': round(mape, 4),
        'rmse': round(rmse, 4),
        'epochs_run': len(history.history['loss']),
        'train_samples': len(X_train),
        'test_samples': len(X_test),
    }


def predict(symbol: str, horizon: int = 30) -> dict:
    """Generate forecast with MC Dropout confidence bands."""
    if not TF_AVAILABLE:
        raise RuntimeError('TensorFlow not installed.')

    model_path = ML_DIR / f'{symbol}_model.keras'
    scaler_path = ML_DIR / f'{symbol}_scaler.pkl'

    if not model_path.exists() or not scaler_path.exists():
        raise FileNotFoundError(f'No trained model for {symbol}. Train first.')

    model = load_model(str(model_path))

    with open(scaler_path, 'rb') as f:
        saved = pickle.load(f)

    scaler = saved['scaler']
    cols = saved['cols']
    n_features = saved['n_features']

    # Fetch recent data
    df = _fetch_and_engineer(symbol)
    recent = df[cols].values[-SEQ_LEN:].astype(np.float32)
    recent_scaled = scaler.transform(recent)

    # Monte-Carlo Dropout: run 50 stochastic passes
    all_forecasts = []
    for _ in range(MC_PASSES):
        seq = recent_scaled.copy()
        run_preds = []
        for _ in range(horizon):
            x = seq[-SEQ_LEN:].reshape(1, SEQ_LEN, n_features)
            # training=True keeps dropout active (MC Dropout)
            p = model(x, training=True).numpy()[0, 0]
            run_preds.append(p)
            # Slide window: append prediction as next step
            new_row = np.zeros(n_features, dtype=np.float32)
            new_row[0] = p
            # Copy last known values for other features
            new_row[1:] = seq[-1, 1:]
            seq = np.vstack([seq[1:], new_row])
        all_forecasts.append(run_preds)

    forecasts = np.array(all_forecasts)  # (MC_PASSES, horizon)
    mean_f = forecasts.mean(axis=0)
    p25 = np.percentile(forecasts, 25, axis=0)
    p75 = np.percentile(forecasts, 75, axis=0)
    p2_5 = np.percentile(forecasts, 2.5, axis=0)
    p97_5 = np.percentile(forecasts, 97.5, axis=0)

    # Inverse transform
    def inv(arr):
        dummy = np.zeros((len(arr), n_features), dtype=np.float32)
        dummy[:, 0] = arr
        return scaler.inverse_transform(dummy)[:, 0]

    mean_prices = inv(mean_f)
    low_50 = inv(p25)
    high_50 = inv(p75)
    low_95 = inv(p2_5)
    high_95 = inv(p97_5)

    current_price = float(df['Close'].iloc[-1])
    last_date = df.index[-1]

    results = []
    for i in range(horizon):
        date = last_date + timedelta(days=i + 1)
        # Skip weekends
        while date.weekday() >= 5:
            date += timedelta(days=1)
        results.append({
            'date': date.strftime('%Y-%m-%d'),
            'price': round(float(mean_prices[i]), 2),
            'low_50': round(float(low_50[i]), 2),
            'high_50': round(float(high_50[i]), 2),
            'low_95': round(float(low_95[i]), 2),
            'high_95': round(float(high_95[i]), 2),
        })

    expected_return = (float(mean_prices[-1]) - current_price) / current_price * 100

    if expected_return > 15:
        signal = 'STRONG BUY'
    elif expected_return > 5:
        signal = 'BUY'
    elif expected_return < -15:
        signal = 'STRONG SELL'
    elif expected_return < -5:
        signal = 'SELL'
    else:
        signal = 'HOLD'

    return {
        'symbol': symbol,
        'current_price': round(current_price, 2),
        'horizon': horizon,
        'signal': signal,
        'expected_return': round(expected_return, 2),
        'forecast': results,
    }
