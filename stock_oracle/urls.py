from django.contrib import admin
from django.urls import path, include
from rest_framework_simplejwt.views import TokenRefreshView
from .public_views import PublicPredictionView, PublicQuoteView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('users.urls')),
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('api/quote/<str:symbol>/', PublicQuoteView.as_view(), name='public_quote'),
    path('api/predict/<str:symbol>/', PublicPredictionView.as_view(), name='public_predict'),
    path('api/stocks/', include('stocks.urls')),
    path('api/predictions/', include('predictions.urls')),
]
