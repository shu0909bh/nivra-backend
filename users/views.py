from secrets import compare_digest

from django.conf import settings
from django.db import IntegrityError, transaction
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from stocks.services import instrument

from .models import User
from .serializers import RegisterSerializer, UserSerializer


class MyTokenObtainPairSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        if settings.PRODUCTION and not self.user.is_market_owner:
            raise PermissionDenied("This sign-in is reserved for the research owner.")
        data["username"] = self.user.username
        data["email"] = self.user.email
        return data


class MyTokenObtainPairView(TokenObtainPairView):
    serializer_class = MyTokenObtainPairSerializer
    permission_classes = [AllowAny]
    throttle_scope = "login"


class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    permission_classes = [AllowAny]
    throttle_scope = "login"
    serializer_class = RegisterSerializer

    def create(self, request, *args, **kwargs):
        if settings.PRODUCTION:
            code = (
                request.data.get("setup_code", "")
                if isinstance(request.data, dict)
                else ""
            )
            if (
                not settings.NIVRA_SETUP_CODE
                or not isinstance(code, str)
                or not compare_digest(code.encode(), settings.NIVRA_SETUP_CODE.encode())
                or User.objects.filter(is_market_owner=True).exists()
            ):
                raise PermissionDenied(
                    "Owner setup is unavailable or the setup code is invalid."
                )
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                user = serializer.save()
                if settings.PRODUCTION:
                    user.is_market_owner = True
                    user.save(update_fields=["is_market_owner"])
        except IntegrityError:
            raise ValidationError(
                {"detail": "This account cannot be created."}
            ) from None
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "user": UserSerializer(user).data,
                "access": str(refresh.access_token),
                "refresh": str(refresh),
            },
            status=status.HTTP_201_CREATED,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            token = RefreshToken(str(request.data.get("refresh", "")))
        except TokenError:
            return Response({"detail": "Invalid refresh token."}, status=400)
        if str(token["user_id"]) != str(request.user.pk):
            return Response({"detail": "Invalid token owner."}, status=403)
        token.blacklist()
        return Response({"detail": "Logged out."})


class MeView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


class WatchlistView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        symbol = instrument(str(request.data.get("symbol", ""))).symbol
        user = request.user
        if symbol not in user.watchlist:
            if len(user.watchlist) >= 30:
                return Response({"detail": "Watchlist limit is 30 stocks."}, status=400)
            user.watchlist.append(symbol)
            user.save(update_fields=["watchlist"])
        return Response({"watchlist": user.watchlist})

    def delete(self, request):
        symbol = str(request.data.get("symbol", "")).upper().strip()
        user = request.user
        if symbol in user.watchlist:
            user.watchlist.remove(symbol)
            user.save(update_fields=["watchlist"])
        return Response({"watchlist": user.watchlist})
