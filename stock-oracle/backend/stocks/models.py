from django.db import models


class StockCache(models.Model):
    """Cache stock data to avoid repeated API calls."""
    symbol = models.CharField(max_length=20, unique=True)
    data = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.symbol
