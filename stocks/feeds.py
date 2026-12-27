"""Read-only market data. Provider keys never leave the backend."""

import math
from datetime import datetime, time, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

IST = ZoneInfo("Asia/Kolkata")


def upstox(path, params=None):
    headers = {"Accept": "application/json"}
    if settings.UPSTOX_ACCESS_TOKEN:
        headers["Authorization"] = "Bearer " + settings.UPSTOX_ACCESS_TOKEN
    response = requests.get(
        "https://api.upstox.com/" + path,
        params=params,
        headers=headers,
        timeout=(4, 9),
        allow_redirects=False,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") != "success":
        raise ValueError("Provider did not return market data")
    return payload["data"]


def yahoo(item):
    """Optional local daily feed. Check venue, symbol and rupee currency first."""
    symbol = item.symbol + ".NS"
    response = requests.get(
        "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe=""),
        params={"interval": "1d", "range": "2y"},
        headers={"User-Agent": "Mozilla/5.0 (compatible; Nivra research dashboard)"},
        timeout=(9, 14),
    )
    response.raise_for_status()
    data = response.json()["chart"]["result"][0]
    meta = data["meta"]
    if (
        meta["symbol"] != symbol
        or meta["currency"] != "INR"
        or meta["exchangeName"] not in {"NSI", "NSE"}
    ):
        raise ValueError("Unexpected market for the requested equity")
    bars = data["indicators"]["quote"][0]
    rows = []
    for i, epoch in enumerate(data["timestamp"]):
        v = [bars[k][i] for k in ("open", "high", "low", "close", "volume")]
        if all(x is not None for x in v):
            rows.append([datetime.fromtimestamp(epoch, IST).date().isoformat(), *v])
    return rows


def upstox_snapshots(items):
    """One quote request per group of visible symbols, with a shared brief TTL."""
    from .services import PROVIDER_ERRORS, enabled, quote_data, valid_ohlc

    enabled()
    if not settings.UPSTOX_ACCESS_TOKEN:
        return {}
    now = timezone.localtime(timezone.now(), IST)
    result, missing = {}, {}
    for item in items:
        value = cache.get("upquote:" + item.instrument_key)
        if value is None:
            missing[item.instrument_key] = item
        elif value:
            result[item.symbol] = value
    if not missing:
        return result
    try:
        payload = upstox(
            "v2/market-quote/quotes", {"instrument_key": ",".join(missing)}
        )
        by_key = {row["instrument_token"]: row for row in payload.values()}
    except PROVIDER_ERRORS as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        cache.set(
            "feed-notice",
            "Upstox token rejected. Check the backend .env and restart."
            if status in (401, 403)
            else "Upstox quotes are unavailable. Showing completed closes where possible.",
            60,
        )
        by_key = {}
    for key, item in missing.items():
        try:
            row = by_key[key]
            stamp = datetime.fromtimestamp(int(row["last_trade_time"]) / 1000, IST)
            age = (now - stamp).total_seconds()
            if age < -15 or age > 86400 * 7:
                raise ValueError("Invalid quote timestamp")
            d = row["ohlc"]
            o, h, low, prev, c = map(
                float, (d["open"], d["high"], d["low"], d["close"], row["last_price"])
            )
            if (
                not valid_ohlc(o, h, low, c)
                or not math.isfinite(prev)
                or prev <= 0
                or int(row["volume"]) < 0
            ):
                raise ValueError("Invalid quote")
            fresh = age <= 45 and time(9, 15) <= now.time() <= time(15, 30)
            bar = dict(
                day=stamp.date(),
                open=o,
                high=h,
                low=low,
                close=c,
                volume=int(row["volume"]),
            )
            value = quote_data(
                item, bar, prev, "Upstox", "live" if fresh else "delayed", stamp
            )
            cache.set("upquote:" + key, value, 4 if fresh else 10)
            result[item.symbol] = value
        except PROVIDER_ERRORS:
            cache.set("upquote:" + key, False, 20)
    return result


def intraday(item, minutes):
    """Latest available NSE session, with provider timestamps and no synthetic points."""
    from .services import PROVIDER_ERRORS, DataUnavailable, enabled, valid_ohlc

    enabled()
    if settings.PRODUCTION and not settings.PRIVATE_OWNER:
        raise DataUnavailable("Intraday feed is for local research only.")
    cache_key = f"intraday:{item.symbol}:{minutes}"
    if hit := cache.get(cache_key):
        return hit
    now = timezone.localtime(timezone.now(), IST)
    key = quote(item.instrument_key, safe="")
    try:
        base = "v3/historical-candle/"
        suffix = f"{key}/minutes/{minutes}"
        today = now.date()
        rows = upstox(base + "intraday/" + suffix)["candles"]
        if not rows:
            rows = upstox(base + suffix + f"/{today}/{today - timedelta(days=8)}")[
                "candles"
            ]
        bars = {}
        for stamp, o, h, low, c, v, *_ in rows:
            t = datetime.fromisoformat(stamp).astimezone(IST)
            if t > now or not valid_ohlc(o, h, low, c) or v < 0:
                continue
            bars[t] = dict(
                day=t.isoformat(), open=o, high=h, low=low, close=c, volume=v
            )
        latest = max(bars).date()
        session = [bars[t] for t in sorted(bars) if t.date() == latest]
        if len(session) < 2:
            raise ValueError()
    except PROVIDER_ERRORS:
        raise DataUnavailable(
            "Intraday bars are unavailable. Check your Upstox access or use the daily chart."
        ) from None
    data = dict(
        symbol=item.symbol, bars=session, minutes=minutes, source="Upstox", date=latest
    )
    cache.set(cache_key, data, 20 if latest == today else 180)
    return data
