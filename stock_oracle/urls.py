from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from rest_framework_simplejwt.views import TokenRefreshView

from predictions.views import PredictView as PublicPredictionView
from stocks.replay import ForecastReplayView, ReplayView, SummaryView
from stocks.views import HealthView, ReplayCompareView, ReplayTestView
from stocks.views import QuoteView as PublicQuoteView

urlpatterns = [
    path("api/research/summary/", SummaryView.as_view()),
    path("api/research/history/<str:symbol>/", ReplayView.as_view()),
    path("api/research/compare/", ReplayCompareView.as_view()),
    path("api/research/backtest/<str:symbol>/", ReplayTestView.as_view()),
    path("api/research/predict/<str:symbol>/", ForecastReplayView.as_view()),
    path(
        "api/research/accuracy/<str:symbol>/",
        ForecastReplayView.as_view(),
        {"detail": True},
    ),
    path("api/health/", HealthView.as_view()),
    *([] if settings.PRODUCTION else [path("admin/", admin.site.urls)]),
    path("api/auth/", include("users.urls")),
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("api/quote/<str:symbol>/", PublicQuoteView.as_view(), name="public_quote"),
    path(
        "api/predict/<str:symbol>/",
        PublicPredictionView.as_view(),
        name="public_predict",
    ),
    path("api/stocks/", include("stocks.urls")),
    path("api/predictions/", include("predictions.urls")),
]
