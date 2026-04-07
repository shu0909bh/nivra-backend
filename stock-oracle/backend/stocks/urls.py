from django.urls import path
from .views import QuoteView, HistoryView, InfoView, SearchView, MoversView

urlpatterns = [
    path('quote/<str:symbol>/', QuoteView.as_view()),
    path('history/<str:symbol>/', HistoryView.as_view()),
    path('info/<str:symbol>/', InfoView.as_view()),
    path('search/', SearchView.as_view()),
    path('movers/', MoversView.as_view()),
]
