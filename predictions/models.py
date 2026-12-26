from django.db import models


class TrainedModel(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("training", "Training"),
        ("ready", "Ready"),
        ("failed", "Failed"),
    ]

    symbol = models.CharField(max_length=20, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    error_message = models.TextField(blank=True)
    trained_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Training metadata stored as JSON
    metrics = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.symbol} ({self.status})"


class Prediction(models.Model):
    symbol = models.CharField(max_length=20)
    input_hash = models.CharField(max_length=64, unique=True, null=True)
    as_of = models.DateField(null=True)
    result = models.JSONField(default=dict)
    horizon = models.IntegerField(default=30)
    predictions = models.JSONField(default=list)
    signal = models.CharField(max_length=20, default="HOLD")
    expected_return = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.symbol} forecast ({self.created_at.date()})"
