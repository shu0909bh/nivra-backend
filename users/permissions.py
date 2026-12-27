"""Only the provisioned research owner can read broker data on the server."""

from django.conf import settings
from rest_framework.permissions import BasePermission, IsAuthenticated


class OwnerAccess(IsAuthenticated):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and (
            not settings.PRODUCTION or request.user.is_market_owner is True
        )


class MarketAccess(BasePermission):
    def has_permission(self, request, view):
        return not settings.PRODUCTION or OwnerAccess().has_permission(request, view)
