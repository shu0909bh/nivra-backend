from django.urls import path

from .views import (
    AdminView,
    LogoutView,
    MeView,
    MyTokenObtainPairView,
    RegisterView,
    SignupView,
    WatchlistView,
)

urlpatterns = [
    path("signup/", SignupView.as_view()),
    path("admin/", AdminView.as_view()),
    path("login/", MyTokenObtainPairView.as_view(), name="login"),
    path("register/", RegisterView.as_view(), name="register"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("me/", MeView.as_view(), name="me"),
    path("watchlist/", WatchlistView.as_view(), name="watchlist"),
]
