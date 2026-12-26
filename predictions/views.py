from rest_framework.response import Response
from rest_framework.views import APIView

from stocks.services import instrument
from stocks.views import PublicView

from .engine import VERSION, forecast
from .models import Prediction, TrainedModel


def run(symbol, raw):
    if str(raw) not in ("1", "5", "20"):
        return Response({"detail": "Choose 1, 5 or 20 trading sessions."}, status=400)
    return Response(forecast(instrument(symbol), int(raw)))


class PredictView(PublicView):
    throttle_scope = "forecast"

    def get(self, request, symbol):
        return run(symbol, request.query_params.get("horizon", "5"))


class TrainView(APIView):
    throttle_scope = "forecast"

    def post(self, request, symbol):
        return run(symbol, request.data.get("horizon", "5"))


class StatusView(APIView):
    def get(self, request, symbol):
        row = TrainedModel.objects.filter(
            symbol=instrument(symbol).symbol, metrics__version=VERSION
        )
        return Response(
            row.values("symbol", "metrics", "trained_at", "status").first()
            or {"status": "not_trained"}
        )


class PredictionHistoryView(APIView):
    def get(self, request, symbol):
        rows = Prediction.objects.filter(
            symbol=instrument(symbol).symbol, result__version=VERSION
        )
        return Response(list(rows.values("result", "created_at")[:30]))


class AllModelsView(APIView):
    def get(self, request):
        rows = TrainedModel.objects.filter(metrics__version=VERSION).order_by(
            "-updated_at"
        )
        return Response(
            list(rows.values("symbol", "metrics", "status", "trained_at")[:100])
        )
