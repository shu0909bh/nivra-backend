"""Cash equities only. Completed candles and live snapshots have separate lifetimes."""

import logging
from datetime import datetime, time, timedelta
from math import isfinite
from threading import BoundedSemaphore, Lock
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound

from .feeds import upstox_snapshots, yahoo
from .models import DailyBar, Instrument, StockCache

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
NEO = "https://mis.kotaksecurities.com"
UPSTOX = "https://api.upstox.com/v3/historical-candle"
DOWNLOAD_SLOTS = BoundedSemaphore(4)
LOCKS = [Lock() for _ in range(64)]
PROVIDER_ERRORS = (
    requests.RequestException,
    KeyError,
    IndexError,
    TypeError,
    ValueError,
    AttributeError,
    OverflowError,
    OSError,
)


class DataUnavailable(APIException):
    status_code = 503
    default_detail = "Market data is temporarily unavailable. Please retry."


def enabled():
    if not settings.MARKET_ENABLED:
        raise DataUnavailable("Public market data is not configured.")


def instrument(symbol):
    enabled()
    try:
        return Instrument.objects.get(
            symbol=symbol.strip().upper().removesuffix(".NS"), active=True
        )
    except Instrument.DoesNotExist:
        raise NotFound(
            "Unknown NSE equity. Check the symbol or refresh the NSE directory."
        ) from None


def describe(item):
    return {
        "symbol": item.symbol,
        "name": item.name,
        "exchange": "NSE",
        "currency": "INR",
    }


def search_symbols(query):
    enabled()
    if not query.strip():
        return []
    text = query.strip()[:50]
    rank = Case(
        When(symbol__iexact=text, then=Value(0)),
        When(name__iexact=text, then=Value(1)),
        When(symbol__istartswith=text, then=Value(2)),
        When(name__istartswith=text, then=Value(3)),
        default=Value(4),
        output_field=IntegerField(),
    )
    matches = (
        Instrument.objects.filter(active=True)
        .filter(Q(symbol__icontains=text) | Q(name__icontains=text))
        .order_by(rank, "symbol")
    )
    return [describe(i) for i in matches[:12]]


def neo_get(path, params=None):
    if not settings.NEO_CONSUMER_KEY:
        raise ValueError("Missing private quote key")
    response = requests.get(
        f"{NEO}/{path}",
        params=params,
        timeout=(3, 7),
        allow_redirects=False,
        headers={
            "Authorization": settings.NEO_CONSUMER_KEY,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    response.raise_for_status()
    return response.json()


def download(item, start, end, source):
    if source == "yahoo":
        return yahoo(item)
    if source == "neo":
        rows = []
        while start <= end:
            stop = min(start + timedelta(days=178), end)
            payload = neo_get(
                "market-data/1.0/historical/details",
                {
                    "neosymbol": f"nse_cm|{item.exchange_token}",
                    "interval": "D",
                    "fromdate": start.isoformat(),
                    "todate": stop.isoformat(),
                },
            )
            rows.extend(payload["data"]["candles"])
            start = stop + timedelta(days=1)
        return rows
    key = quote(item.instrument_key, safe="")
    url = f"{UPSTOX}/{key}/days/1/{end}/{start}"
    headers = {"Accept": "application/json"}
    if settings.UPSTOX_ACCESS_TOKEN:
        headers["Authorization"] = f"Bearer {settings.UPSTOX_ACCESS_TOKEN}"
    try:
        response = requests.get(
            url, headers=headers, timeout=(4, 8), allow_redirects=False
        )
    except (requests.Timeout, requests.ConnectionError):
        response = requests.get(
            url, headers=headers, timeout=(5, 9), allow_redirects=False
        )
    response.raise_for_status()
    return response.json()["data"]["candles"]


def valid_ohlc(o, h, low, c):
    return (
        all(isfinite(n) and n > 0 for n in (o, h, low, c))
        and low <= min(o, c) <= max(o, c) <= h
    )


def normalize(rows, item, start, end, source):
    bars = {}
    for row in rows:
        stamp, op, high, low, close, volume, *_ = row
        day = datetime.fromisoformat(stamp).date()
        o, h, low, c = map(float, [op, high, low, close])
        if start <= day <= end and valid_ohlc(o, h, low, c) and int(volume) >= 0:
            bars[day] = DailyBar(
                instrument=item,
                day=day,
                open=o,
                high=h,
                low=low,
                close=c,
                volume=int(volume),
                source=source,
            )
    if not bars:
        raise ValueError("No completed sessions")
    return list(bars.values())


def history(item):
    enabled()
    now = timezone.localtime(timezone.now(), IST)
    # Do not train on the still-changing daily candle.
    end = now.date() if now.time() >= time(16, 0) else now.date() - timedelta(days=1)
    source = settings.HISTORY_PROVIDER
    key = f"daily-v2:{source}:{item.symbol}:{end}"
    with LOCKS[hash(key) % len(LOCKS)]:
        existing = cache.get(key)
        if existing is not None:
            if not existing:
                raise DataUnavailable()
            return existing
        qs = DailyBar.objects.filter(instrument=item, source=source, day__lte=end)
        last = qs.order_by("-day").values_list("day", flat=True).first()
        start = end - timedelta(days=730)
        if last and last > start and qs.count() >= 300:
            start = last - timedelta(days=10)
        failed = False
        checked = StockCache.objects.filter(
            symbol=item.symbol, updated_at__gt=now - timedelta(minutes=30)
        ).first()
        fingerprint = {
            "source": source,
            "end": end.isoformat(),
            "key": item.instrument_key,
        }
        if not (last and checked and checked.data == fingerprint):
            try:
                with DOWNLOAD_SLOTS:
                    bars = normalize(
                        download(item, start, end, source), item, start, end, source
                    )
                DailyBar.objects.bulk_create(
                    bars,
                    batch_size=150,
                    update_conflicts=True,
                    unique_fields=["instrument", "day", "source"],
                    update_fields=["open", "high", "low", "close", "volume"],
                )
                StockCache.objects.update_or_create(
                    symbol=item.symbol, defaults={"data": fingerprint}
                )
            except PROVIDER_ERRORS as exc:
                logger.warning(
                    "History unavailable for %s (%s)", item.symbol, type(exc).__name__
                )
                failed = True
        rows = list(
            qs.order_by("-day").values("day", "open", "high", "low", "close", "volume")[
                :500
            ]
        )[::-1]
        if len(rows) < 2:
            cache.set(key, False, 30)
            raise DataUnavailable(
                "No verified price history is available. Retry after checking the feed."
            )
        old = (end - rows[-1]["day"]).days > 4
        result = {
            "bars": rows,
            "stale": failed or old,
            "history_source": {
                "upstox": "Upstox",
                "yahoo": "Yahoo Finance",
                "neo": "Kotak Neo",
            }[source],
        }
        cache.set(key, result, 60 if failed else 1800)
        return result


def quote_data(item, bar, previous, source, state, stamp=None):
    diff = bar["close"] - previous
    return {
        **describe(item),
        "price": round(bar["close"], 2),
        "change": round(diff, 2),
        "change_percent": round(diff / previous * 100, 2),
        "prev_close": previous,
        "open": bar["open"],
        "high": bar["high"],
        "low": bar["low"],
        "volume": bar["volume"],
        "as_of": bar["day"],
        "timestamp": stamp,
        "source": source,
        "state": state,
    }


def live_snapshot(item):
    enabled()
    key = f"neo:{item.symbol}"
    cached = cache.get(key)
    if cached is not None:
        return cached or None
    try:
        rows = neo_get(
            f"script-details/1.0/quotes/neosymbol/nse_cm|{item.exchange_token}/all"
        )
        row = rows[0]
        if (
            str(row["exchange_token"]) != item.exchange_token
            or row["exchange"] != "nse_cm"
        ):
            raise ValueError("Quote token mismatch")
        if row.get("display_symbol", "").removesuffix("-EQ") != item.symbol:
            raise ValueError("Quote symbol mismatch")
        stamp = datetime.fromtimestamp(int(row["lstup_time"]), IST)
        now = timezone.localtime(timezone.now(), IST)
        age = (now - stamp).total_seconds()
        if age < -5 or age > 86400 * 5:
            raise ValueError("Expired snapshot")
        data = row["ohlc"]
        o, h, low, c, prev = map(
            float, (data["open"], data["high"], data["low"], row["ltp"], data["close"])
        )
        if not valid_ohlc(o, h, low, c) or not isfinite(prev) or prev <= 0:
            raise ValueError("Invalid quote")
        bar = dict(
            open=o,
            high=h,
            low=low,
            close=c,
            day=stamp.date(),
            volume=int(row["last_volume"]),
        )
        fresh = age <= 45 and time(9, 15) <= now.time() <= time(15, 30)
        result = quote_data(
            item, bar, prev, "Kotak Neo", "live" if fresh else "delayed", stamp
        )
        cache.set(key, result, 5 if fresh else 20)
        return result
    except PROVIDER_ERRORS as exc:
        logger.warning(
            "Snapshot unavailable for %s (%s)", item.symbol, type(exc).__name__
        )
        cache.set(key, False, 30)
        return None


def get_quote(item, series=None):
    enabled()
    if settings.UPSTOX_ACCESS_TOKEN:
        live = upstox_snapshots([item]).get(item.symbol)
    else:
        live = live_snapshot(item) if settings.NEO_CONSUMER_KEY else None
    if live and live["state"] == "live":
        return live
    series = series or history(item)
    if live and live["as_of"] > series["bars"][-1]["day"]:
        return live
    bars = series["bars"]
    state = "cached" if series["stale"] else "close"
    data = quote_data(
        item, bars[-1], bars[-2]["close"], series["history_source"], state
    )
    data["feed_unavailable"] = (
        bool(settings.UPSTOX_ACCESS_TOKEN or settings.NEO_CONSUMER_KEY) and not live
    )
    return data
