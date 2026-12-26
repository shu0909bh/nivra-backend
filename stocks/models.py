from django.db import models


class StockCache(models.Model):
    """Cache stock data to avoid repeated API calls."""

    symbol = models.CharField(max_length=20, unique=True)
    data = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.symbol


class Instrument(models.Model):
    symbol = models.CharField(primary_key=True, max_length=20)
    name = models.CharField(max_length=160)
    instrument_key = models.CharField(max_length=60, unique=True)
    exchange_token = models.CharField(max_length=30)
    active = models.BooleanField(default=True)


class DailyBar(models.Model):
    instrument = models.ForeignKey(Instrument, on_delete=models.PROTECT)
    day = models.DateField()
    open = models.FloatField()
    high = models.FloatField()
    low = models.FloatField()
    close = models.FloatField()
    volume = models.BigIntegerField()
    source = models.CharField(max_length=16)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["instrument", "day", "source"], name="one_close_per_source"
            )
        ]
        ordering = ["day"]


class PriceAlert(models.Model):
    owner = models.ForeignKey("users.User", on_delete=models.CASCADE)
    instrument = models.ForeignKey(Instrument, on_delete=models.PROTECT)
    comparison = models.CharField(
        max_length=5, choices=[("above", "At or above"), ("below", "At or below")]
    )
    threshold = models.DecimalField(max_digits=14, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    triggered_at = models.DateTimeField(null=True)
    observed_price = models.FloatField(null=True)
    observed_date = models.DateField(null=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "instrument", "comparison", "threshold"],
                name="distinct_alert",
            ),
            models.CheckConstraint(
                condition=models.Q(threshold__gt=0), name="positive_price"
            ),
        ]
