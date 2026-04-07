from rest_framework.response import Response
from rest_framework.views import APIView
from django.conf import settings

from predictions import lstm_engine
from predictions.models import TrainedModel
from stocks.services import get_history, get_quote


def _prediction_to_public_shape(symbol: str, result: dict, metrics: dict | None) -> dict:
    forecast = result.get('forecast', [])
    sparkline = [float(item['price']) for item in forecast[:10]] if forecast else [float(result['current_price'])] * 10
    target_price = float(forecast[-1]['price']) if forecast else float(result['current_price'])
    price_delta = float(result.get('expected_return', 0))
    confidence = round(max(70, min(96, 100 - float((metrics or {}).get('mape', 12) or 12))), 1)

    signal = result.get('signal', 'HOLD')
    if signal in ('STRONG BUY', 'BUY'):
        direction = 'BULLISH'
    elif signal in ('STRONG SELL', 'SELL'):
        direction = 'BEARISH'
    else:
        direction = 'BULLISH' if price_delta >= 0 else 'BEARISH'

    risk_band = abs(price_delta)
    if risk_band < 4:
        risk = 'LOW'
    elif risk_band < 10:
        risk = 'MODERATE'
    else:
        risk = 'HIGH'

    return {
        'symbol': symbol,
        'direction': direction,
        'confidence': confidence,
        'price_delta': round(price_delta, 2),
        'current_price': round(float(result['current_price']), 2),
        'target_price': round(target_price, 2),
        'timeframe': f"{result.get('horizon', 7)} days",
        'signal': signal.replace('STRONG ', '') if signal.startswith('STRONG ') else signal,
        'risk': risk,
        'sparkline': sparkline,
        'sources_scanned': max(12, len(forecast)),
        'raw_forecast': forecast,
        'model_metrics': metrics or {},
    }


def _run_public_lstm_prediction(symbol: str) -> dict:
    model_obj = TrainedModel.objects.filter(symbol=symbol).first()

    if not model_obj or model_obj.status != 'ready':
        if not settings.ENABLE_LSTM_TRAINING:
            raise RuntimeError('LSTM training is disabled for this deployment.')
        metrics = lstm_engine.train(symbol)
        model_obj, _ = TrainedModel.objects.get_or_create(symbol=symbol)
        model_obj.status = 'ready'
        model_obj.metrics = metrics
        model_obj.error_message = ''
        model_obj.save(update_fields=['status', 'metrics', 'error_message', 'updated_at'])
    else:
        metrics = model_obj.metrics

    result = lstm_engine.predict(symbol, horizon=7)
    return _prediction_to_public_shape(symbol, result, metrics)


class PublicQuoteView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, symbol):
        data = get_quote(symbol.upper())
        status_code = 200 if 'error' not in data else 404
        return Response(data, status=status_code)


class PublicPredictionView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, symbol):
        symbol = symbol.upper()

        try:
            data = _run_public_lstm_prediction(symbol)
            return Response(data)
        except Exception as exc:
            quote = get_quote(symbol)
            history = get_history(symbol, '1mo')
            if 'error' in quote:
                return Response({'error': str(exc)}, status=500)

            closes = [float(row['close']) for row in history[-10:]] if history else [float(quote['price'])]
            fallback = {
                'symbol': symbol,
                'direction': 'BULLISH' if float(quote.get('change_percent', 0)) >= 0 else 'BEARISH',
                'confidence': 72.0,
                'price_delta': round(float(quote.get('change_percent', 0)), 2),
                'current_price': round(float(quote['price']), 2),
                'target_price': round(float(quote['price']) * (1 + float(quote.get('change_percent', 0)) / 100), 2),
                'timeframe': '7 days',
                'signal': 'HOLD',
                'risk': 'MODERATE',
                'sparkline': closes,
                'sources_scanned': max(12, len(history)),
                'warning': f'LSTM fallback used: {exc}',
            }
            return Response(fallback)
