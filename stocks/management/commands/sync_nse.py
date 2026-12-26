"""Refresh NSE cash-equity identifiers. Never delete price history."""

import gzip
import json
import re

import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from stocks.models import Instrument

URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"


def read_master(data):
    for row in data:
        if row.get("segment") != "NSE_EQ" or row.get("instrument_type") != "EQ":
            continue
        symbol = row["trading_symbol"]
        if not re.fullmatch(r"[0-9A-Z&.-]{1,20}", symbol):
            continue
        if not row["exchange_token"].isdigit() or not row["instrument_key"].startswith(
            "NSE_EQ|"
        ):
            continue
        yield Instrument(
            symbol=symbol,
            name=row.get("short_name") or row["name"],
            instrument_key=row["instrument_key"],
            exchange_token=row["exchange_token"],
        )


class Command(BaseCommand):
    help = "Load the NSE equity directory for search and quote mapping."

    def handle(self, *args, **options):
        try:
            try:
                response = requests.get(URL, timeout=(6, 35))
            except (requests.Timeout, requests.ConnectionError):
                response = requests.get(URL, timeout=(10, 40))
            response.raise_for_status()
            rows = list(read_master(json.loads(gzip.decompress(response.content))))
            if len(rows) < 500 or not any(r.symbol == "RELIANCE" for r in rows):
                raise ValueError("Incomplete directory")
        except (
            requests.RequestException,
            ValueError,
            OSError,
            KeyError,
            TypeError,
        ) as exc:
            if Instrument.objects.filter(active=True).exists():
                self.stderr.write(
                    "NSE refresh unavailable. Retaining the existing catalogue."
                )
                return
            raise CommandError(
                "Could not download the NSE catalogue. Check your connection and retry."
            ) from exc
        with transaction.atomic():
            Instrument.objects.update(active=False)
            Instrument.objects.bulk_create(
                rows,
                batch_size=250,
                update_conflicts=True,
                unique_fields=["symbol"],
                update_fields=["name", "instrument_key", "exchange_token", "active"],
            )
        self.stdout.write(f"Synced {len(rows)} NSE equity instruments.")
