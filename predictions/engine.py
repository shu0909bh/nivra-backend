"""Direct multi-horizon ridge regression on completed NSE trading sessions."""

import hashlib
import json

import numpy as np
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from stocks.services import DataUnavailable, history

from .models import Prediction, TrainedModel

VERSION = "ridge-returns-v1"
HORIZONS = (1, 5, 20)
VALIDATION_SIZE = 60


def features(prices):
    log = np.log(prices)
    returns = np.diff(log)
    # Every row ends at its own session. No future statistics or centered windows.
    return np.column_stack(
        [
            *[log[20:] - log[20 - lag : len(log) - lag] for lag in (1, 2, 5, 10, 20)],
            *[
                np.lib.stride_tricks.sliding_window_view(returns, lag).std(axis=1)[
                    20 - lag :
                ]
                for lag in (5, 20)
            ],
        ]
    )


def fit_return(x, y, origin, horizon):
    # The most recent usable label ends on, never after, the forecast origin.
    stop = origin - horizon + 1
    train, target = x[:stop], y[:stop]
    mean, scale = train.mean(axis=0), train.std(axis=0)
    scale[scale < 1e-8] = 1
    scaled = (train - mean) / scale
    weights = np.linalg.solve(
        scaled.T @ scaled + 50 * np.eye(train.shape[1]),
        scaled.T @ (target - target.mean()),
    )
    return float(target.mean() + ((x[origin] - mean) / scale) @ weights)


def _evaluate(bars, horizon, details=False):
    if len(bars) < 200:
        raise DataUnavailable("The model needs at least 200 completed sessions.")
    prices = np.array([bar["close"] for bar in bars], dtype=float)
    if not np.all(np.isfinite(prices)) or prices.min() <= 0:
        raise DataUnavailable("Cannot forecast invalid prices.")
    x = features(prices)
    prices = prices[20:]
    y = np.log(prices[horizon:] / prices[:-horizon])
    errors, baseline, rows = [], [], []
    for origin in range(len(y) - VALIDATION_SIZE, len(y)):
        pred = prices[origin] * np.exp(fit_return(x, y, origin, horizon))
        actual = prices[origin + horizon]
        errors.append(abs(pred / actual - 1) * 100)
        baseline.append(abs(prices[origin] / actual - 1) * 100)
        if details:
            if not np.isfinite(pred):
                raise DataUnavailable("Unstable validation result.")
            rows.append(
                {
                    "start": bars[20 + origin]["day"],
                    "end": bars[20 + origin + horizon]["day"],
                    "close": float(prices[origin]),
                    "forecast": round(float(pred), 2),
                    "actual": float(actual),
                    "error": round(float(errors[-1]), 2),
                    "baseline": round(float(baseline[-1]), 2),
                }
            )
    if details:
        return {
            "horizon": horizon,
            "rows": rows,
            "mape": round(float(np.mean(errors)), 2),
            "baseline_mape": round(float(np.mean(baseline)), 2),
        }
    change = np.expm1(fit_return(x, y, len(x) - 1, horizon))
    target = prices[-1] * (1 + change)
    if not np.isfinite(target) or target <= 0:
        raise DataUnavailable("Unable to calculate a reliable estimate.")
    return {
        "model": "Ridge regression",
        "version": VERSION,
        "horizon": horizon,
        "as_of": bars[-1]["day"].isoformat(),
        "close": round(float(prices[-1]), 2),
        "target": round(float(target), 2),
        "change_percent": round(float(change) * 100, 2),
        "metrics": {
            "mape": round(float(np.mean(errors)), 2),
            "baseline_mape": round(float(np.mean(baseline)), 2),
            "observations": len(bars),
            "tests": len(errors),
        },
    }


def estimate(bars, horizon):
    return _evaluate(bars, horizon)


def validation_history(bars, horizon):
    return _evaluate(bars, horizon, details=True)


def forecast(item, horizon):
    if horizon not in HORIZONS:
        raise ValidationError({"detail": "Choose 1, 5 or 20 trading sessions."})
    data = history(item)
    bars = data["bars"]
    if data["stale"]:
        raise DataUnavailable(
            "Waiting for refreshed closing prices before forecasting."
        )
    inputs = [
        VERSION,
        item.symbol,
        data["history_source"],
        horizon,
        [(b["day"].isoformat(), b["close"]) for b in bars],
    ]
    key = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    saved = Prediction.objects.filter(input_hash=key).first()
    if saved:
        return saved.result
    result = {
        **estimate(bars, horizon),
        "symbol": item.symbol,
        "currency": "INR",
        "source": data["history_source"],
    }
    saved, created = Prediction.objects.get_or_create(
        input_hash=key,
        defaults={
            "symbol": item.symbol,
            "as_of": bars[-1]["day"],
            "horizon": horizon,
            "predictions": [result["target"]],
            "result": result,
            "signal": "ESTIMATE",
            "expected_return": result["change_percent"],
        },
    )
    if created:
        TrainedModel.objects.update_or_create(
            symbol=item.symbol,
            defaults={
                "status": "ready",
                "trained_at": timezone.now(),
                "error_message": "",
                "metrics": {
                    **result["metrics"],
                    "version": VERSION,
                    "horizon": horizon,
                },
            },
        )
    return saved.result
