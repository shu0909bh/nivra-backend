from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from rest_framework_simplejwt.views import TokenRefreshView

from predictions.views import PredictView as PublicPredictionView
from stocks.views import HealthView
from stocks.views import QuoteView as PublicQuoteView

urlpatterns = [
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
