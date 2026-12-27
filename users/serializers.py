from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from .models import User


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True, required=True, validators=[validate_password]
    )
    password2 = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = ("username", "email", "password", "password2")

    def validate_username(self, value):
        if User.objects.filter(username__iexact=value).exists() or "@" in value:
            raise serializers.ValidationError(
                "Choose a different username without an @ sign."
            )
        return value

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError(
                "This email is already registered. Please sign in."
            )
        return value.lower()

    def validate(self, attrs):
        if settings.PRODUCTION and len(attrs["password"]) < 12:
            raise serializers.ValidationError(
                {"password": "Use at least 12 characters."}
            )
        if attrs["password"] != attrs["password2"]:
            raise serializers.ValidationError({"password": "Passwords do not match."})
        return attrs

    def create(self, validated_data):
        validated_data.pop("password2")
        user = User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
        )
        return user


class UserSerializer(serializers.ModelSerializer):
    is_owner = serializers.BooleanField(
        source="is_market_owner", read_only=True, default=False
    )

    class Meta:
        model = User
        fields = ("id", "username", "email", "watchlist", "created_at", "is_owner")
        read_only_fields = ("id", "created_at", "watchlist")
