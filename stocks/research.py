"""Indicators and deterministic end-of-day experiments using actual OHLCV rows."""

import numpy as np

from .services import DataUnavailable


def pct(current, initial):
    return round(float((current / initial - 1) * 100), 2)


def drawdown(values):
    x = np.asarray(values)
    return round(float((x / np.maximum.accumulate(x) - 1).min() * 100), 2)


def sma(x, n):
    total = np.cumsum(np.insert(x, 0, 0.0))
    return [None] * (min(len(x), n - 1)) + ((total[n:] - total[:-n]) / n).round(
        4
    ).tolist()


def ema(x, n):
    avg = [float(x[0])]
    for v in x[1:]:
        avg.append(avg[-1] + 2 / (n + 1) * (v - avg[-1]))
    return np.array(avg)


def rsi(values):
    changes = np.diff(values)
    if len(changes) < 14:
        return None
    gain, loss = np.maximum(changes, 0), np.maximum(-changes, 0)
    avg_gain, avg_loss = gain[:14].mean(), loss[:14].mean()
    for i in range(14, len(changes)):
        avg_gain, avg_loss = (
            (avg_gain * 13 + gain[i]) / 14,
            (avg_loss * 13 + loss[i]) / 14,
        )
    return (
        round(float(100 * avg_gain / (avg_gain + avg_loss)), 1)
        if avg_gain + avg_loss
        else 50.0
    )


def technicals(bars):
    c = np.array([b["close"] for b in bars], dtype=float)
    prices = c[-252:]
    macd = ema(c, 12) - ema(c, 26)
    tail = bars[-252:]
    return {
        "rsi": rsi(c),
        "sma20": sma(c, 20)[-1],
        "sma50": sma(c, 50)[-1],
        "macd": round(float(macd[-1]), 2) if len(c) >= 35 else None,
        "signal": round(float(ema(macd, 9)[-1]), 2) if len(c) >= 35 else None,
        "high": max(x["high"] for x in tail),
        "low": min(x["low"] for x in tail),
        "drawdown": drawdown(prices),
        "sessions": len(prices),
        "volatility": round(
            float(np.std(np.diff(np.log(c[-21:])), ddof=1) * np.sqrt(252) * 100), 2
        )
        if len(c) > 20
        else None,
        "returns": {
            str(n): pct(c[-1], c[-n - 1]) if len(c) > n else None
            for n in (5, 21, 63, 126, 252)
        },
    }


def compare(series, period):
    dates = sorted(set.intersection(*(set(r) for r in series.values())))[-period:]
    if len(dates) < 2:
        raise DataUnavailable("No common trading sessions in this period.")
    return {
        "dates": dates,
        "lines": [
            {
                "symbol": s,
                "returns": [pct(data[d], data[dates[0]]) for d in dates],
                "drawdown": drawdown([data[d] for d in dates]),
            }
            for s, data in series.items()
        ],
    }


def simulate(bars, fast=10, slow=30, sessions=126, cost=10, capital=100000):
    if len(bars) < slow + 10:
        raise DataUnavailable(
            "Choose shorter moving averages or a stock with more history."
        )
    values = np.array([b["close"] for b in bars], dtype=float)
    a, b = sma(values, fast), sma(values, slow)
    start = max(slow, len(values) - sessions)
    rate = cost / 10000
    cash, units = capital, 0
    passive = capital / (bars[start]["open"] * (1 + rate))
    trades, curve = [], []
    for i in range(start, len(values)):
        row = bars[i]
        # Yesterday's close is observable before today's opening fill.
        own = a[i - 1] > b[i - 1]
        if own != bool(units):
            if own:
                units, cash = cash / (row["open"] * (1 + rate)), 0
            else:
                cash, units = units * row["open"] * (1 - rate), 0
            trades.append(
                {
                    "day": row["day"],
                    "side": "Entry" if own else "Exit",
                    "price": row["open"],
                }
            )
        value = cash + units * row["close"]
        hold = passive * row["close"]
        curve.append(
            {"day": row["day"], "strategy": round(value, 2), "hold": round(hold, 2)}
        )
    return {
        "curve": curve,
        "trades": trades,
        "capital": capital,
        "returned": pct(value, capital),
        "hold_return": pct(hold, capital),
        "drawdown": drawdown([capital] + [r["strategy"] for r in curve]),
        "position": "Invested" if units else "Cash",
        "sessions": len(curve),
    }
