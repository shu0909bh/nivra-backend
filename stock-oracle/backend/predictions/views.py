import threading
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status

from .models import TrainedModel, Prediction
from . import lstm_engine


def _run_training(symbol: str, model_obj: TrainedModel):
    """Background thread for training."""
    try:
        model_obj.status = 'training'
        model_obj.save(update_fields=['status'])

        metrics = lstm_engine.train(symbol)

        model_obj.status = 'ready'
        model_obj.metrics = metrics
        model_obj.trained_at = timezone.now()
        model_obj.error_message = ''
        model_obj.save(update_fields=['status', 'metrics', 'trained_at', 'error_message'])
    except Exception as e:
        model_obj.status = 'failed'
        model_obj.error_message = str(e)
        model_obj.save(update_fields=['status', 'error_message'])


class TrainView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, symbol):
        symbol = symbol.upper().strip()
        obj, created = TrainedModel.objects.get_or_create(symbol=symbol)

        if obj.status == 'training':
            return Response({'detail': 'Training already in progress.'}, status=202)

        # Reset and kick off background thread
        obj.status = 'pending'
        obj.error_message = ''
        obj.save(update_fields=['status', 'error_message'])

        t = threading.Thread(target=_run_training, args=(symbol, obj), daemon=True)
        t.start()

        return Response({'detail': f'Training started for {symbol}.', 'status': 'pending'}, status=202)


class StatusView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol):
        try:
            obj = TrainedModel.objects.get(symbol=symbol.upper())
            return Response({
                'symbol': obj.symbol,
                'status': obj.status,
                'metrics': obj.metrics,
                'trained_at': obj.trained_at,
                'error_message': obj.error_message,
            })
        except TrainedModel.DoesNotExist:
            return Response({'symbol': symbol.upper(), 'status': 'not_trained'})


class PredictView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol):
        symbol = symbol.upper().strip()
        horizon = int(request.query_params.get('horizon', 30))
        horizon = max(5, min(horizon, 90))

        try:
            result = lstm_engine.predict(symbol, horizon)
            model_obj = TrainedModel.objects.filter(symbol=symbol).first()
            model_metrics = model_obj.metrics if model_obj else {}
            target_price = result['forecast'][-1]['price'] if result.get('forecast') else result['current_price']
            confidence_score = max(0, min(100, 100 - float(model_metrics.get('mape', 0) or 0)))
            prediction_rows = [
                {
                    'date': row['date'],
                    'predicted': row['price'],
                    'lower_95': row['low_95'],
                    'upper_95': row['high_95'],
                    'lower_50': row['low_50'],
                    'upper_50': row['high_50'],
                }
                for row in result.get('forecast', [])
            ]
            # Save to DB
            Prediction.objects.create(
                symbol=symbol,
                horizon=horizon,
                predictions=result['forecast'],
                signal=result['signal'],
                expected_return=result['expected_return'],
            )
            return Response({
                **result,
                'target_price': round(float(target_price), 2),
                'expected_return_pct': result['expected_return'],
                'confidence_score': round(confidence_score, 2),
                'model_metrics': model_metrics,
                'prediction_data': {
                    'predictions': prediction_rows,
                },
            })
        except FileNotFoundError as e:
            return Response({'error': str(e), 'hint': f'POST /api/predictions/train/{symbol}/ first'}, status=404)
        except Exception as e:
            return Response({'error': str(e)}, status=500)


class PredictionHistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol):
        preds = Prediction.objects.filter(symbol=symbol.upper()).order_by('-created_at')[:10]
        data = [{
            'id': p.id,
            'symbol': p.symbol,
            'horizon': p.horizon,
            'signal': p.signal,
            'expected_return': p.expected_return,
            'created_at': p.created_at,
        } for p in preds]
        return Response(data)


class AllModelsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        models = TrainedModel.objects.all().order_by('-updated_at')
        data = [{
            'symbol': m.symbol,
            'status': m.status,
            'metrics': m.metrics,
            'trained_at': m.trained_at,
        } for m in models]
        return Response(data)
