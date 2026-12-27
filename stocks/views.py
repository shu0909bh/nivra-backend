import csv
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from users.permissions import MarketAccess

from . import replay
from .feeds import intraday, upstox_snapshots
from .models import Instrument, PriceAlert
from .research import compare, simulate, technicals
from .services import (
    DataUnavailable,
    describe,
    get_quote,
    history,
    instrument,
    search_symbols,
)


class PublicView(APIView):
    permission_classes = (MarketAccess,)
    throttle_scope = "market"


class HealthView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_scope = None

    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return Response(
            {
                "ok": True,
                "private": settings.PRODUCTION,
                "member_signup": True,
                "archive_count": len(replay.catalogue()),
                "owner_setup": bool(settings.NIVRA_SETUP_CODE)
                and not get_user_model().objects.filter(is_market_owner=True).exists(),
                "database": connection.vendor,
                "instruments": Instrument.objects.filter(active=True).count(),
                "history": settings.HISTORY_PROVIDER,
                "quotes": "Upstox"
                if settings.UPSTOX_ACCESS_TOKEN
                else "Kotak Neo"
                if settings.NEO_CONSUMER_KEY
                else None,
                "notice": cache.get("feed-notice"),
                "market_enabled": settings.MARKET_ENABLED,
                "quotes_configured": bool(
                    settings.UPSTOX_ACCESS_TOKEN or settings.NEO_CONSUMER_KEY
                ),
            }
        )


class QuoteView(PublicView):
    def get(self, request, symbol):
        return Response(get_quote(instrument(symbol)))


class HistoryView(PublicView):
    def get(self, request, symbol):
        item = instrument(symbol)
        sizes = {"1mo": 22, "3mo": 66, "6mo": 126, "1y": 252, "2y": 500}
        period = request.query_params.get("period", "1y")
        if period not in sizes:
            return Response({"detail": "Choose 1mo, 3mo, 6mo, 1y or 2y."}, status=400)
        data = history(item)
        return Response(
            {
                **describe(item),
                **data,
                "bars": data["bars"][-sizes[period] :],
                "quote": get_quote(item, data),
                "technicals": technicals(data["bars"]),
                "notice": cache.get("feed-notice"),
                "poll": bool(settings.UPSTOX_ACCESS_TOKEN or settings.NEO_CONSUMER_KEY),
            }
        )


class InfoView(PublicView):
    def get(self, request, symbol):
        return Response(describe(instrument(symbol)))


class SearchView(PublicView):
    def get(self, request):
        return Response({"results": search_symbols(request.query_params.get("q", ""))})


class MoversView(PublicView):
    def get(self, request):
        # Only rank completed closes for the same session from already loaded equities.
        from django.db.models import OuterRef, Subquery

        from .models import DailyBar
        from .services import enabled

        enabled()
        qs = DailyBar.objects.filter(
            source=settings.HISTORY_PROVIDER, instrument__active=True
        )
        day = qs.order_by("-day").values_list("day", flat=True).first()
        items = []
        if day:
            previous = qs.filter(
                instrument=OuterRef("instrument"), day__lt=day
            ).order_by("-day")
            current = (
                qs.filter(day=day)
                .select_related("instrument")
                .annotate(prev=Subquery(previous.values("close")[:1]))
            )
            for bar in current:
                if bar.prev:
                    items.append(
                        {
                            **describe(bar.instrument),
                            "price": bar.close,
                            "change_percent": round(
                                (bar.close / bar.prev - 1) * 100, 2
                            ),
                        }
                    )
        items.sort(key=lambda r: r["change_percent"])
        return Response(
            {
                "as_of": day,
                "scope": "loaded equities",
                "gainers": [r for r in reversed(items) if r["change_percent"] > 0][:3],
                "losers": [r for r in items if r["change_percent"] < 0][:3],
            }
        )


class MinuteView(PublicView):
    def get(self, request, symbol):
        minutes = request.query_params.get("minutes", "5")
        if minutes not in ("1", "5", "15"):
            raise ValidationError({"detail": "Use 1, 5 or 15 minute candles."})
        return Response(intraday(instrument(symbol), int(minutes)))


def instruments(request, minimum=1, maximum=16):
    names = list(
        dict.fromkeys(
            s.strip().upper()
            for s in request.query_params.get("symbols", "").split(",")
            if s.strip()
        )
    )
    if not minimum <= len(names) <= maximum:
        raise ValidationError({"detail": f"Choose {minimum} to {maximum} equities."})
    return [instrument(name) for name in names]


class BatchView(PublicView):
    def get(self, request):
        items = instruments(request)
        live = upstox_snapshots(items)
        rows = {}
        for item in items:
            try:
                rows[item.symbol] = (
                    live.get(item.symbol)
                    if live.get(item.symbol, {}).get("state") == "live"
                    else get_quote(item)
                )
            except DataUnavailable:
                continue
        return Response({"quotes": rows, "notice": cache.get("feed-notice")})


class AccuracyView(PublicView):
    throttle_scope = "forecast"

    def get(self, request, symbol):
        from predictions.engine import validation_history

        data = history(instrument(symbol))
        return Response(
            {
                "source": data["history_source"],
                **validation_history(data["bars"], replay.read_horizon(request)),
            }
        )


class CompareView(PublicView):
    archive = False

    def get(self, request):
        period = request.query_params.get("period", "63")
        if period not in ("22", "63", "126", "252"):
            raise ValidationError({"detail": "Unsupported date range."})
        series = {}
        for item in instruments(request, 2, 4):
            data = (
                replay.series(replay.available(item.symbol))
                if self.archive
                else history(item)
            )
            if data["stale"]:
                raise DataUnavailable(f"Waiting for fresh history for {item.symbol}.")
            series[item.symbol] = {r["day"]: r["close"] for r in data["bars"]}
        return Response(compare(series, int(period)))


class Parameters(serializers.Serializer):
    fast = serializers.IntegerField(min_value=2, max_value=99, default=10)
    slow = serializers.IntegerField(min_value=5, max_value=200, default=30)
    sessions = serializers.ChoiceField(choices=[63, 126, 252], default=126)
    cost = serializers.IntegerField(min_value=0, max_value=200, default=10)
    capital = serializers.IntegerField(
        min_value=100, max_value=100000000, default=100000
    )


class SimulationView(PublicView):
    archive = False
    throttle_scope = "forecast"

    def get(self, request, symbol):
        params = Parameters(data=request.query_params)
        if not params.is_valid():
            field = next(iter(params.errors))
            raise ValidationError(
                {"detail": field.capitalize() + " — " + str(params.errors[field][0])}
            )
        p = params.validated_data
        if p["slow"] <= p["fast"]:
            raise ValidationError({"detail": "Slow period must exceed fast period."})
        data = (
            replay.series(replay.available(symbol))
            if self.archive
            else history(instrument(symbol))
        )
        if data["stale"]:
            raise DataUnavailable("Refresh the daily prices before testing a strategy.")
        return Response(
            {"source": data["history_source"], **simulate(data["bars"], **p)}
        )


class ReplayCompareView(CompareView):
    archive = True
    permission_classes = (IsAuthenticated,)


class ReplayTestView(SimulationView):
    archive = True
    permission_classes = (IsAuthenticated,)


class CsvView(PublicView):
    def get(self, request, symbol):
        item = instrument(symbol)
        data = history(item)
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="{item.symbol}-daily.csv"'
        )
        out = csv.writer(response)
        out.writerow(
            [
                "Date IST",
                "Open INR",
                "High INR",
                "Low INR",
                "Close INR",
                "Volume",
                "Source",
            ]
        )
        for r in data["bars"]:
            out.writerow(
                [r[k] for k in ("day", "open", "high", "low", "close", "volume")]
                + [data["history_source"]]
            )
        return response


class AlertInput(serializers.Serializer):
    symbol = serializers.CharField(max_length=20)
    comparison = serializers.ChoiceField(choices=["above", "below"])
    threshold = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0.01")
    )


def alerts(user):
    return list(
        PriceAlert.objects.filter(owner=user).values(
            "id",
            "instrument_id",
            "threshold",
            "comparison",
            "triggered_at",
            "observed_price",
            "observed_date",
            "created_at",
        )
    )


class AlertsView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_scope = "market"

    def get(self, request):
        return Response({"alerts": alerts(request.user)})

    def post(self, request):
        fields = AlertInput(data=request.data)
        fields.is_valid(raise_exception=True)
        params = fields.validated_data
        stock = instrument(params.pop("symbol"))
        if replay.is_member(request):
            replay.available(stock.symbol)
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if PriceAlert.objects.filter(owner=request.user).count() >= 30:
                raise ValidationError(
                    {"detail": "Remove an alert before adding more than 30."}
                )
            _, created = PriceAlert.objects.get_or_create(
                owner=request.user, instrument=stock, **params
            )
            if not created:
                raise ValidationError({"detail": "This alert already exists."})
        return Response({"alerts": alerts(request.user)}, status=201)


class DeleteAlertView(APIView):
    permission_classes = (IsAuthenticated,)

    def delete(self, request, pk):
        get_object_or_404(PriceAlert, owner=request.user, pk=pk).delete()
        return Response({"alerts": alerts(request.user)})


class CheckView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_scope = "forecast"

    def post(self, request):
        pending = list(
            PriceAlert.objects.filter(
                owner=request.user, triggered_at=None
            ).select_related("instrument")
        )
        stocks = {a.instrument_id: a.instrument for a in pending}
        member = replay.is_member(request)
        snapshots = (
            upstox_snapshots(list(stocks.values())) if pending and not member else {}
        )
        quotes = {}
        for key, stock in stocks.items():
            if member:
                if key in replay.catalogue():
                    quotes[key] = replay.series(key)["quote"]
                continue
            try:
                q = snapshots.get(key)
                if not q or q["state"] != "live":
                    q = get_quote(stock)
                if q["state"] not in ("cached", "delayed"):
                    quotes[key] = q
            except DataUnavailable:
                pass
        for a in pending:
            q = quotes.get(a.instrument_id)
            if not q:
                continue
            price = Decimal(str(q["price"]))
            matched = (
                price >= a.threshold
                if a.comparison == "above"
                else price <= a.threshold
            )
            if matched:
                PriceAlert.objects.filter(
                    pk=a.pk, owner=request.user, triggered_at=None
                ).update(
                    triggered_at=timezone.now(),
                    observed_price=q["price"],
                    observed_date=q["as_of"],
                )
        return Response(
            {
                "alerts": alerts(request.user),
                "skipped": sorted(set(stocks) - set(quotes)),
            }
        )


class CheckUpstoxView(PublicView):
    """Check private quote access without exposing credentials or placing orders."""

    throttle_scope = "login"

    def post(self, request):
        from .feeds import upstox
        from .services import PROVIDER_ERRORS

        if (
            settings.PRODUCTION and not settings.PRIVATE_OWNER
        ) or not settings.MARKET_ENABLED:
            raise DataUnavailable("This check is only available in local mode.")
        if not settings.UPSTOX_ACCESS_TOKEN:
            return Response(
                {
                    "ok": False,
                    "detail": "Set UPSTOX_ACCESS_TOKEN on the backend in Render, then redeploy."
                    if settings.PRODUCTION
                    else "Start Nivra with --upstox to set your token, then check again.",
                }
            )
        item = instrument("RELIANCE")
        try:
            data = upstox(
                "v2/market-quote/quotes", {"instrument_key": item.instrument_key}
            )
            if not any(
                r.get("instrument_token") == item.instrument_key
                and float(r["last_price"]) > 0
                for r in data.values()
            ):
                return Response(
                    {
                        "ok": False,
                        "detail": "Upstox responded without a matching NSE quote. Try again later.",
                    }
                )
        except PROVIDER_ERRORS as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            detail = {
                401: "Upstox rejected the token. Update it in your backend environment and restart.",
                403: "Quote access denied. Check your Upstox market data permissions.",
                429: "Upstox rate limit reached. Wait a minute and try again.",
            }.get(
                status,
                "Could not reach the Upstox quote service. Check your connection and retry.",
            )
            return Response({"ok": False, "detail": detail})
        cache.delete("feed-notice")
        return Response(
            {
                "ok": True,
                "detail": "Upstox returned a RELIANCE quote. Check the trade time in Terminal for freshness.",
            }
        )
