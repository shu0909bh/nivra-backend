"""Offline integration tests. Synthetic fixtures never enter the application database."""

from datetime import datetime, timedelta
from unittest.mock import patch

import requests
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from predictions.engine import forecast
from predictions.models import Prediction

from .models import DailyBar, Instrument, StockCache
from .services import IST, get_quote, history, live_snapshot, search_symbols


@override_settings(
    UPSTOX_ACCESS_TOKEN="",
    NEO_CONSUMER_KEY="",
    HISTORY_PROVIDER="upstox",
    MARKET_ENABLED=True,
)
class MarketTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.stock = Instrument.objects.create(
            symbol="INFY",
            name="Infosys",
            instrument_key="NSE_EQ|INE009A01021",
            exchange_token="1594",
        )
        Instrument.objects.create(
            symbol="HCL-INSYS",
            name="HCL Infosystems",
            instrument_key="NSE_EQ|TEST",
            exchange_token="2",
        )

    def setUp(self):
        cache.clear()
        self.api = APIClient()
        today = timezone.localdate()
        self.rows = [
            [str(today - timedelta(days=n)), 100, 110, 90, 100 + (n % 7), 5700]
            for n in range(1, 260)
        ]
        provider = patch("stocks.services.download", return_value=self.rows)
        self.download = provider.start()
        self.addCleanup(provider.stop)
        self.addCleanup(cache.clear)

    def test_catalog_exact_name_ranks_first(self):
        self.assertEqual(search_symbols("infosys")[0]["symbol"], "INFY")
        self.assertEqual(self.api.get("/api/quote/AAPL/").status_code, 404)
        self.download.assert_not_called()

    def test_upsert_preserves_older_days_and_corrects_duplicate(self):
        data = history(self.stock)
        self.assertEqual(len(data["bars"]), 259)
        cache.clear()
        history(self.stock)
        self.download.assert_called_once()
        self.rows[0][4] = 109.75
        self.download.return_value = self.rows[:2] * 2
        StockCache.objects.all().delete()
        cache.clear()
        self.assertEqual(get_quote(self.stock)["price"], 109.75)
        self.assertEqual(DailyBar.objects.count(), 259)
        self.assertEqual(DailyBar.objects.first().day.isoformat(), self.rows[-1][0])

    def test_invalid_prices_and_incomplete_session_ignored(self):
        with patch(
            "stocks.services.timezone.now",
            return_value=datetime(2026, 1, 19, 10, tzinfo=IST),
        ):
            self.download.return_value = [
                ["2026-01-16", 80, 100, 80, 90, 25],
                ["2026-01-17", 90, 110, 85, 95, 48],
                ["2026-01-18", 80, 100, 72, float("nan"), 10],
                ["2026-01-19", 80, 100, 75, 99, 1],
            ]
            result = self.api.get("/api/quote/INFY.NS/").json()
        self.assertEqual(result["price"], 95)
        self.assertEqual(result["currency"], "INR")
        self.assertEqual(result["state"], "close")
        self.assertEqual(result["change"], 5)

    def test_provider_failure_no_fake_prices_or_forecasts(self):
        self.download.side_effect = requests.Timeout("PRIVATE")
        for route in (
            "/api/quote/INFY/",
            "/api/predict/INFY/",
            "/api/stocks/history/INFY/",
        ):
            response = self.api.get(route)
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("PRIVATE", str(response.content))
        self.assertFalse(Prediction.objects.exists())

    def test_failed_refresh_returns_cached_with_date_but_no_forecast(self):
        history(self.stock)
        cache.clear()
        StockCache.objects.all().delete()
        self.download.side_effect = requests.Timeout()
        self.assertEqual(get_quote(self.stock)["state"], "cached")
        self.assertEqual(self.api.get("/api/predict/INFY/").status_code, 503)

    def test_forecast_is_idempotent_and_rejects_invalid_horizons(self):
        result = forecast(self.stock, 5)
        self.assertEqual(self.api.get("/api/predict/INFY/").json(), result)
        self.assertNotIn("confidence", result)
        self.assertEqual(Prediction.objects.count(), 1)
        self.assertEqual(self.api.get("/api/predict/INFY/?horizon=0").status_code, 400)
        self.assertEqual(forecast(self.stock, 1)["horizon"], 1)

    def test_short_histories_have_no_prediction(self):
        self.download.return_value = self.rows[:80]
        self.assertEqual(self.api.get("/api/predict/INFY/").status_code, 503)
        self.assertEqual(self.api.get("/api/quote/INFY/").status_code, 200)

    @override_settings(MARKET_ENABLED=False)
    def test_no_private_feed_in_public_mode(self):
        self.assertEqual(self.api.get("/api/quote/INFY/").status_code, 503)
        self.assertEqual(self.api.get("/api/predict/INFY/").status_code, 503)
        self.download.assert_not_called()

    @override_settings(NEO_CONSUMER_KEY="fixture")
    @patch("stocks.services.neo_get")
    @patch("stocks.services.timezone.now")
    def test_only_fresh_matching_quote_marked_live(self, clock, neo):
        now = datetime(2026, 1, 19, 11, 30, tzinfo=IST)
        clock.return_value = now
        quote = dict(
            exchange_token="1594",
            exchange="nse_cm",
            display_symbol="INFY-EQ",
            ohlc=dict(open="89", high="97", low="85", close="92"),
            ltp="96",
            last_volume="99",
            lstup_time=str(int(now.timestamp()) - 12),
        )
        neo.return_value = [quote]
        self.assertEqual(live_snapshot(self.stock)["state"], "live")
        cache.clear()
        quote["lstup_time"] = str(int(now.timestamp()) - 300)
        self.assertEqual(live_snapshot(self.stock)["state"], "delayed")
        cache.clear()
        quote["exchange_token"] = "100"
        self.assertIsNone(live_snapshot(self.stock))

    def test_watchlist_requires_login_and_logout_revokes_refresh(self):
        self.assertEqual(
            self.api.post("/api/auth/watchlist/", {"symbol": "INFY"}).status_code, 401
        )
        data = dict(
            username="tester",
            email="demo@example.invalid",
            password="TestingOnly228",
            password2="TestingOnly228",
        )
        pair = self.api.post("/api/auth/register/", data).json()
        self.api.credentials(HTTP_AUTHORIZATION="Bearer " + pair["access"])
        for _ in range(2):
            result = self.api.post("/api/auth/watchlist/", {"symbol": "infy"}).json()
            self.assertEqual(result["watchlist"], ["INFY"])
        self.assertEqual(self.api.get("/api/auth/me/").json()["watchlist"], ["INFY"])
        self.assertEqual(
            self.api.delete(
                "/api/auth/watchlist/", {"symbol": "INFY"}, format="json"
            ).json()["watchlist"],
            [],
        )
        self.api.post("/api/auth/logout/", {"refresh": pair["refresh"]})
        self.api.credentials()
        self.assertEqual(
            self.api.post(
                "/api/token/refresh/", {"refresh": pair["refresh"]}
            ).status_code,
            401,
        )

    @override_settings(UPSTOX_ACCESS_TOKEN="fixture")
    @patch("stocks.feeds.upstox")
    @patch("stocks.feeds.timezone.now")
    def test_upstox_batched_quotes_uses_instrument_key_and_freshness(
        self, clock, provider
    ):
        from .feeds import upstox_snapshots

        now = datetime(2026, 1, 19, 11, 30, tzinfo=IST)
        clock.return_value = now
        other = Instrument.objects.get(symbol="HCL-INSYS")
        quote = dict(
            instrument_token=self.stock.instrument_key,
            ohlc=dict(open=98, high=106, low=95, close=99),
            last_price=103,
            volume=2000,
            last_trade_time=int(now.timestamp() * 1000) - 3000,
        )
        provider.return_value = {
            "NSE_EQ:INFY": quote,
            "NSE_EQ:HCL-INSYS": {**quote, "instrument_token": other.instrument_key},
        }
        quotes = upstox_snapshots([other, self.stock])
        self.assertEqual(set(quotes), {"INFY", "HCL-INSYS"})
        self.assertEqual(quotes["INFY"]["state"], "live")
        self.assertEqual(get_quote(self.stock)["change"], 4)
        provider.assert_called_once_with(
            "v2/market-quote/quotes",
            {"instrument_key": other.instrument_key + "," + self.stock.instrument_key},
        )
        cache.clear()
        quote["last_trade_time"] -= 90000
        self.assertEqual(upstox_snapshots([self.stock])["INFY"]["state"], "delayed")
        cache.clear()
        quote["instrument_token"] = "unrelated"
        self.assertEqual(upstox_snapshots([self.stock]), {})

    @override_settings(UPSTOX_ACCESS_TOKEN="fixture-private")
    @patch("stocks.feeds.upstox")
    def test_rejected_token_does_not_leak(self, provider):
        r = requests.Response()
        r.status_code = 401
        provider.side_effect = requests.HTTPError("fixture-private", response=r)
        q = self.api.get("/api/stocks/quotes/?symbols=INFY").json()
        self.assertNotIn("fixture-private", str(q))
        self.assertIn("rejected", q["notice"])
        self.assertEqual(q["quotes"]["INFY"]["state"], "close")
        self.assertNotIn("fixture-private", str(self.api.get("/api/health/").content))

    @patch("stocks.feeds.upstox")
    def test_intraday_uses_last_session_and_unique_timestamps(self, provider):
        rows = [
            [f"2025-09-{d}T09:{m}:00+05:30", 95, 110, 90, 102, 300]
            for d, m in [(19, 20), (18, 15), (19, 15), (19, 15)]
        ]
        provider.side_effect = [{"candles": []}, {"candles": rows}]
        response = self.api.get("/api/stocks/minutes/INFY/?minutes=5").json()
        self.assertEqual(response["date"], "2025-09-19")
        self.assertEqual(len(response["bars"]), 2)
        self.assertIn("09:15", response["bars"][0]["day"])
        self.assertEqual(
            self.api.get("/api/stocks/minutes/INFY/?minutes=9").status_code, 400
        )

    @patch("stocks.feeds.requests.get")
    def test_yahoo_must_match_inr(self, fetch):
        from .feeds import yahoo

        fetch.return_value.json.return_value = {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "symbol": "INFY.NS",
                            "currency": "USD",
                            "exchangeName": "NSI",
                        }
                    }
                ]
            }
        }
        with self.assertRaises(ValueError):
            yahoo(self.stock)

    def test_indicator_and_csv(self):
        series = self.api.get("/api/stocks/history/INFY/").json()
        self.assertEqual(series["technicals"]["sessions"], 252)
        self.assertAlmostEqual(
            series["technicals"]["sma20"], sum(r[4] for r in self.rows[:20]) / 20
        )
        response = self.api.get("/api/stocks/csv/INFY/")
        self.assertIn("Close INR", response.content.decode())
        self.assertEqual(len(response.content.splitlines()), 260)

    def test_returns_on_shared_dates(self):
        from .research import compare

        values = compare({"A": {1: 40, 2: 60, 3: 90}, "B": {2: 100, 3: 75, 4: 88}}, 22)
        self.assertEqual(values["dates"], [2, 3])
        self.assertEqual(values["lines"][0]["returns"], [0, 50])
        self.assertEqual(values["lines"][1]["drawdown"], -25)
        self.assertEqual(
            self.api.get("/api/stocks/compare/?symbols=INFY,INFY").status_code, 400
        )
        self.assertEqual(
            len(
                self.api.get("/api/stocks/compare/?symbols=INFY,HCL-INSYS").json()[
                    "dates"
                ]
            ),
            63,
        )

    def test_simulation_uses_previous_close_next_open_and_costs(self):
        from .research import simulate

        bars = [
            {"day": i, "open": 100 + i, "close": v}
            for i, v in enumerate([100] * 5 + [110, 110] + [90] * 10)
        ]
        with_cost = simulate(bars, fast=2, slow=5, cost=25)
        self.assertEqual(
            with_cost["trades"][0], {"day": 6, "price": 106, "side": "Entry"}
        )
        self.assertEqual(with_cost["position"], "Cash")
        self.assertLess(
            with_cost["returned"], simulate(bars, fast=2, slow=5, cost=0)["returned"]
        )
        self.assertEqual(
            self.api.get("/api/stocks/backtest/INFY/?fast=70&slow=5").status_code, 400
        )

    def test_alerts_are_isolated_and_trigger_once(self):
        from django.contrib.auth import get_user_model

        users = get_user_model().objects
        user = users.create_user(username="first", email="first@example.invalid")
        other = users.create_user(username="second", email="second@example.invalid")
        path = "/api/stocks/alerts/"
        self.assertEqual(self.api.get(path).status_code, 401)
        self.api.force_authenticate(user)
        args = {"symbol": "INFY", "comparison": "above", "threshold": "101.00"}
        created = self.api.post(path, args).json()["alerts"][0]
        self.assertEqual(self.api.post(path, args).status_code, 400)
        self.assertEqual(
            self.api.post(path, {**args, "threshold": "0"}).status_code, 400
        )
        delete = path + str(created["id"]) + "/"
        self.api.force_authenticate(other)
        self.assertFalse(self.api.get(path).json()["alerts"])
        self.assertEqual(self.api.delete(delete).status_code, 404)
        self.api.force_authenticate(user)
        result = self.api.post(path + "check/").json()["alerts"][0]
        self.assertIsNotNone(result["triggered_at"])
        self.assertEqual(result["observed_price"], 101)
        self.assertEqual(self.api.post(path + "check/").json()["alerts"][0], result)
        self.assertEqual(self.api.delete(delete).json()["alerts"], [])

    @patch("stocks.feeds.upstox")
    def test_provider_diagnostic_requires_local_access_and_a_matching_quote(
        self, provider
    ):
        endpoint = "/api/stocks/upstox/"
        self.assertFalse(self.api.post(endpoint).json()["ok"])
        provider.assert_not_called()
        with self.settings(PRODUCTION=True, UPSTOX_ACCESS_TOKEN="fixture"):
            self.assertEqual(self.api.post(endpoint).status_code, 401)
            provider.assert_not_called()
        with self.settings(PRODUCTION=False, UPSTOX_ACCESS_TOKEN="fixture"):
            Instrument.objects.create(
                symbol="RELIANCE",
                name="Reliance",
                instrument_key="NSE_EQ|TEST2",
                exchange_token="3",
            )
            provider.return_value = {
                "NSE_EQ:RELIANCE": {
                    "instrument_token": "NSE_EQ|TEST2",
                    "last_price": 105,
                }
            }
            self.assertTrue(self.api.post(endpoint).json()["ok"])
            r = requests.Response()
            r.status_code = 401
            provider.side_effect = requests.HTTPError("must be hidden", response=r)
            response = self.api.post(endpoint).json()
            self.assertFalse(response["ok"])
            self.assertIn("rejected", response["detail"])
            self.assertNotIn("must be hidden", str(response))

    @override_settings(
        PRODUCTION=True, PRIVATE_OWNER=True, NIVRA_SETUP_CODE="setup-fixture"
    )
    def test_hosted_data_requires_single_owner_and_is_not_cached(self):
        from users.models import User

        paths = [
            "stocks/history/INFY/",
            "quote/INFY/",
            "stocks/quotes/?symbols=INFY",
            "stocks/movers/",
            "stocks/csv/INFY/",
            "stocks/minutes/INFY/",
            "predict/INFY/",
            "stocks/search/?q=INFY",
            "predictions/models/",
            "predictions/history/INFY/",
            "stocks/backtest/INFY/",
            "stocks/compare/?symbols=INFY,TCS",
        ]
        self.assertTrue(self.api.get("/api/health/").json()["owner_setup"])
        for path in paths:
            self.assertEqual(self.api.get("/api/" + path).status_code, 401, path)
        self.download.assert_not_called()
        outsider = User.objects.create_user(
            username="ordinary", email="other@example.invalid"
        )
        self.api.force_authenticate(outsider)
        for path in paths:
            self.assertEqual(self.api.get("/api/" + path).status_code, 403, path)
        self.api.force_authenticate(None)
        args = dict(
            username="owner",
            email="owner@example.invalid",
            password="MyTestPass!2727",
            password2="MyTestPass!2727",
        )
        self.assertEqual(self.api.post("/api/auth/register/", args).status_code, 403)
        args["setup_code"] = "setup-fixture"
        result = self.api.post("/api/auth/register/", args)
        self.assertEqual(result.status_code, 201)
        self.assertFalse(self.api.get("/api/health/").json()["owner_setup"])
        self.assertEqual(
            self.api.post(
                "/api/auth/register/",
                {**args, "username": "second", "email": "new@example.invalid"},
            ).status_code,
            403,
        )
        self.api.credentials(HTTP_AUTHORIZATION="Bearer " + result.json()["access"])
        response = self.api.get("/api/stocks/history/INFY/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn("setup-fixture", str(response.content))

    @override_settings(PRODUCTION=True, PRIVATE_OWNER=True, NIVRA_SETUP_CODE="")
    def test_missing_code_disables_enrollment(self):
        self.assertEqual(self.api.post("/api/auth/register/", {}).status_code, 403)
        self.assertFalse(self.api.get("/api/health/").json()["owner_setup"])
