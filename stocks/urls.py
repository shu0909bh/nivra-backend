from django.urls import path

from . import views
from .views import HistoryView, InfoView, MoversView, QuoteView, SearchView

urlpatterns = [
    path("accuracy/<str:symbol>/", views.AccuracyView.as_view()),
    path("upstox/", views.CheckUpstoxView.as_view()),
    path("minutes/<str:symbol>/", views.MinuteView.as_view()),
    path("quotes/", views.BatchView.as_view()),
    path("compare/", views.CompareView.as_view()),
    path("backtest/<str:symbol>/", views.SimulationView.as_view()),
    path("csv/<str:symbol>/", views.CsvView.as_view()),
    path("alerts/", views.AlertsView.as_view()),
    path("alerts/check/", views.CheckView.as_view()),
    path("alerts/<int:pk>/", views.DeleteAlertView.as_view()),
    path("quote/<str:symbol>/", QuoteView.as_view()),
    path("history/<str:symbol>/", HistoryView.as_view()),
    path("info/<str:symbol>/", InfoView.as_view()),
    path("search/", SearchView.as_view()),
    path("movers/", MoversView.as_view()),
]
