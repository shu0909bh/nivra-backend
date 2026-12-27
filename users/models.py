from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    # NULL for legacy/local accounts. PostgreSQL permits just one True value.
    is_market_owner = models.BooleanField(null=True, unique=True, editable=False)
    email = models.EmailField(unique=True)
    watchlist = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email"]

    def __str__(self):
        return self.username
