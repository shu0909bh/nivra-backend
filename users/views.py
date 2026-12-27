from secrets import compare_digest

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.token_blacklist.models import (
    BlacklistedToken,
    OutstandingToken,
)
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from stocks.services import instrument

from .models import User
from .serializers import RegisterSerializer, UserSerializer


class MyTokenObtainPairSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        identifier = attrs["username"].strip()
        if "@" in identifier:
            account = User.objects.filter(email__iexact=identifier).first()
            if account:
                attrs["username"] = account.username
        data = super().validate(attrs)
        data["username"] = self.user.username
        data["email"] = self.user.email
        return data


class MyTokenObtainPairView(TokenObtainPairView):
    serializer_class = MyTokenObtainPairSerializer
    permission_classes = (AllowAny,)
    throttle_scope = "login"


class RegisterView(generics.CreateAPIView):
    owner_setup = True
    queryset = User.objects.all()
    permission_classes = (AllowAny,)
    throttle_scope = "login"
    serializer_class = RegisterSerializer

    def create(self, request, *args, **kwargs):
        if settings.PRODUCTION and self.owner_setup:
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
                if settings.PRODUCTION and self.owner_setup:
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


class SignupView(RegisterView):
    """Members can never set staff or private market access, even on first signup."""

    owner_setup = False
    authentication_classes = ()
    throttle_scope = "signup"

    def create(self, request, *args, **kwargs):
        if not isinstance(request.data, dict) or any(
            field in request.data
            for field in (
                "setup_code",
                "is_owner",
                "is_market_owner",
                "is_superuser",
                "is_staff",
                "role",
            )
        ):
            raise ValidationError({"detail": "Use the standard registration fields."})
        return super().create(request, *args, **kwargs)


class LogoutView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        try:
            token = RefreshToken(str(request.data.get("refresh", "")))
        except TokenError:
            return Response({"detail": "Invalid refresh token."}, status=400)
        if str(token["user_id"]) != str(request.user.pk):
            return Response({"detail": "Invalid token owner."}, status=403)
        token.blacklist()
        return Response({"detail": "Logged out."})


class MeView(generics.RetrieveAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


class WatchlistView(APIView):
    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        symbol = instrument(str(request.data.get("symbol", ""))).symbol
        if settings.PRODUCTION and not request.user.is_market_owner:
            from stocks.replay import available

            available(symbol)
        user = User.objects.select_for_update().get(pk=request.user.pk)
        if symbol not in user.watchlist:
            if len(user.watchlist) >= 30:
                return Response({"detail": "Watchlist limit is 30 stocks."}, status=400)
            user.watchlist.append(symbol)
            user.save(update_fields=["watchlist"])
        return Response({"watchlist": user.watchlist})

    @transaction.atomic
    def delete(self, request):
        symbol = str(request.data.get("symbol", "")).upper().strip()
        user = User.objects.select_for_update().get(pk=request.user.pk)
        if symbol in user.watchlist:
            user.watchlist.remove(symbol)
            user.save(update_fields=["watchlist"])
        return Response({"watchlist": user.watchlist})


class AdminView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_scope = "market"

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.is_market_owner is not True:
            raise PermissionDenied("Owner access required.")

    def get(self, request):
        from stocks.models import PriceAlert
        from stocks.replay import catalogue

        members = User.objects.exclude(is_market_owner=True).filter(
            is_staff=False, is_superuser=False
        )
        term = request.query_params.get("q", "").strip()[:128]
        filtered = (
            members.filter(Q(username__icontains=term) | Q(email__icontains=term))
            if term
            else members
        )
        try:
            offset = max(0, int(request.query_params.get("start", 0)))
        except ValueError:
            offset = 0
        return Response(
            {
                "accounts": members.count(),
                "active": members.filter(is_active=True).count(),
                "alerts": PriceAlert.objects.filter(owner__in=members).count(),
                "archive": len(catalogue()),
                "total": filtered.count(),
                "results": list(
                    filtered.order_by("-date_joined", "id").values(
                        "id", "username", "email", "date_joined", "is_active"
                    )[offset : offset + 20]
                ),
            }
        )

    @transaction.atomic
    def patch(self, request):
        if (
            not isinstance(request.data, dict)
            or type(request.data.get("active")) is not bool
            or type(request.data.get("id")) is not int
        ):
            raise ValidationError({"detail": "Select an account and access state."})
        member = get_object_or_404(
            User.objects.select_for_update(),
            pk=request.data["id"],
            is_market_owner__isnull=True,
            is_staff=False,
            is_superuser=False,
        )
        member.is_active = request.data["active"]
        member.save(update_fields=["is_active"])
        if not member.is_active:
            for token in OutstandingToken.objects.filter(user=member):
                BlacklistedToken.objects.get_or_create(token=token)
        return Response({"id": member.id, "is_active": member.is_active})
