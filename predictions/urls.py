from django.urls import path
from .views import TrainView, StatusView, PredictView, PredictionHistoryView, AllModelsView

urlpatterns = [
    path('train/<str:symbol>/', TrainView.as_view()),
    path('status/<str:symbol>/', StatusView.as_view()),
    path('predict/<str:symbol>/', PredictView.as_view()),
    path('history/<str:symbol>/', PredictionHistoryView.as_view()),
    path('models/', AllModelsView.as_view()),
]
