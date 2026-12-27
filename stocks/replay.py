"""Independent historical research. No quote, account token or broker-cache access."""

import gzip
import json
from datetime import date
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from predictions.engine import estimate, validation_history

from .research import technicals
from .services import quote_data

SOURCE = "Historical archive"
SOURCE_URL = "https://www.kaggle.com/datasets/siddharthhirvaniya/nifty-50-stocks-data-01-jan-2015-to-01-sept-2026"


@lru_cache(maxsize=1)
def catalogue():
    group = {}
    for part in sorted(Path(__file__).with_name("archive").glob("sessions*.json.gz")):
        with gzip.open(part, "rt", encoding="utf-8") as f:
            group.update(json.load(f))
    return group


def available(symbol):
    if symbol not in catalogue():
        raise NotFound(
            "This stock is outside the historical collection. Choose another symbol."
        )
    return symbol


def is_member(request):
    return settings.PRODUCTION and request.user.is_market_owner is not True


@lru_cache(maxsize=50)
def series(symbol):
    name, rows = catalogue()[available(symbol)]
    bars = [
        {
            "day": date.fromisoformat(d),
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
        }
        for d, o, h, l, c, v in rows
    ]
    from types import SimpleNamespace

    item = SimpleNamespace(symbol=symbol, name=name)
    q = quote_data(item, bars[-1], bars[-2]["close"], SOURCE, "archive")
    return {
        "name": name,
        "symbol": symbol,
        "exchange": "NSE",
        "currency": "INR",
        "bars": bars,
        "technicals": technicals(bars),
        "quote": q,
        "stale": False,
        "history_source": SOURCE,
        "historical": True,
        "poll": False,
    }


@lru_cache(maxsize=1)
def summary():
    items = []
    for s in catalogue():
        row = series(s)
        items.append(
            {
                **row["quote"],
                "trend": [v["close"] for v in row["bars"][-22:]],
                "rsi": row["technicals"]["rsi"],
                "monthly": row["technicals"]["returns"]["21"],
            }
        )
    return {
        "as_of": items[0]["as_of"],
        "rows": items,
        "source": SOURCE,
        "url": SOURCE_URL,
    }


class SummaryView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_scope = "market"

    def get(self, request):
        return Response(summary())


class ReplayView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_scope = "market"

    def get(self, request, symbol):
        return Response(series(available(symbol)))


@lru_cache(maxsize=160)
def replay_model(symbol, horizon, detail):
    bars = series(symbol)["bars"]
    return (validation_history if detail else estimate)(bars, horizon)


def read_horizon(request):
    n = request.query_params.get("horizon", "5")
    if n not in ("1", "5", "20"):
        raise ValidationError({"detail": "Choose 1, 5 or 20 trading sessions."})
    return int(n)


class ForecastReplayView(ReplayView):
    throttle_scope = "forecast"

    def get(self, request, symbol, detail=False):
        h = read_horizon(request)
        return Response(
            {
                "symbol": symbol,
                "source": SOURCE,
                "historical": True,
                "currency": "INR",
                **replay_model(available(symbol), h, detail),
            }
        )
