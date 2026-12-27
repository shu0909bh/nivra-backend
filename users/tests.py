from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from stocks.models import Instrument

from .models import User


@override_settings(
    PRODUCTION=True,
    PRIVATE_OWNER=True,
    MARKET_ENABLED=True,
    NIVRA_SETUP_CODE="owner-fixture",
)
class MemberTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for index, s in enumerate(("INFY", "TCS")):
            Instrument.objects.create(
                symbol=s,
                name=s,
                instrument_key=f"TEST{index}",
                exchange_token=str(index),
            )
        cls.owner = User.objects.create_user(
            username="owner", email="o@example.invalid", is_market_owner=True
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.api = APIClient()
        self.args = {
            "username": "myusername",
            "email": "member@example.invalid",
            "password": "A-mock-12+value",
            "password2": "A-mock-12+value",
        }
        response = self.api.post("/api/auth/signup/", self.args, format="json")
        self.assertEqual(response.status_code, 201)
        self.pair = response.json()
        self.api.credentials(HTTP_AUTHORIZATION="Bearer " + self.pair["access"])

    def test_private_boundaries(self):
        self.assertFalse(self.pair["user"]["is_owner"])
        for route in (
            "auth/admin/",
            "stocks/quotes/?symbols=INFY",
            "stocks/search/?q=INFY",
            "stocks/accuracy/INFY/",
            "stocks/history/INFY/",
            "predict/INFY/",
            "predictions/history/INFY/",
            "stocks/minutes/TCS/",
        ):
            self.assertEqual(self.api.get("/api/" + route).status_code, 403, route)
        self.assertEqual(self.api.post("/api/stocks/upstox/", {}).status_code, 403)
        self.assertEqual(
            self.api.patch("/api/auth/me/", {"is_market_owner": True}).status_code, 405
        )
        for key in ("is_owner", "is_market_owner", "setup_code", "is_staff"):
            self.assertEqual(
                APIClient()
                .post(
                    "/api/auth/signup/",
                    dict(
                        self.args,
                        username="other",
                        email="other@example.invalid",
                        **{key: True},
                    ),
                    format="json",
                )
                .status_code,
                400,
            )
        self.assertEqual(User.objects.filter(is_market_owner=True).count(), 1)

    def test_admin_and_login(self):
        signin = {
            "username": self.args["email"].upper(),
            "password": self.args["password"],
        }
        self.assertEqual(APIClient().post("/api/auth/login/", signin).status_code, 200)
        admin = APIClient()
        admin.force_authenticate(self.owner)
        self.assertEqual(admin.get("/api/auth/admin/").json()["accounts"], 1)
        self.assertEqual(
            admin.patch(
                "/api/auth/admin/",
                {"id": self.owner.id, "active": False},
                format="json",
            ).status_code,
            404,
        )
        for active in (False, True):
            self.assertEqual(
                admin.patch(
                    "/api/auth/admin/",
                    {"id": self.pair["user"]["id"], "active": active},
                    format="json",
                ).status_code,
                200,
            )
            self.assertEqual(
                APIClient().post("/api/auth/login/", signin).status_code,
                200 if active else 401,
            )
            if not active:
                self.assertEqual(self.api.get("/api/auth/me/").status_code, 401)
        self.assertEqual(
            APIClient()
            .post("/api/token/refresh/", {"refresh": self.pair["refresh"]})
            .status_code,
            401,
        )

    @patch(
        "requests.sessions.Session.request",
        side_effect=AssertionError("Private feed called"),
    )
    def test_offline_research_and_isolation(self, provider):
        guest = APIClient()
        self.assertGreater(len(guest.get("/api/research/summary/").json()["rows"]), 40)
        self.assertEqual(guest.get("/api/research/history/INFY/").status_code, 401)
        for url in (
            "history/INFY/",
            "predict/INFY/?horizon=20",
            "backtest/INFY/",
            "compare/?symbols=INFY,TCS",
        ):
            response = self.api.get("/api/research/" + url)
            self.assertEqual(response.status_code, 200, url)
        result = self.api.get("/api/research/accuracy/INFY/?horizon=5").json()
        self.assertEqual(len(result["rows"]), 60)
        self.assertTrue(all(r["start"] < r["end"] for r in result["rows"]))
        self.assertEqual(
            self.api.get("/api/research/predict/INFY/?horizon=2").status_code, 400
        )
        self.assertEqual(
            self.api.post("/api/auth/watchlist/", {"symbol": "INFY"}).json()[
                "watchlist"
            ],
            ["INFY"],
        )
        alert = self.api.post(
            "/api/stocks/alerts/",
            {"symbol": "INFY", "comparison": "above", "threshold": 1},
        ).json()["alerts"][0]
        self.assertIsNotNone(
            self.api.post("/api/stocks/alerts/check/", {}).json()["alerts"][0][
                "triggered_at"
            ]
        )
        visitor = APIClient()
        visitor.force_authenticate(
            User.objects.create_user(username="guest", email="visitor@example.invalid")
        )
        self.assertEqual(visitor.get("/api/auth/me/").json()["watchlist"], [])
        self.assertEqual(visitor.get("/api/stocks/alerts/").json()["alerts"], [])
        self.assertEqual(
            visitor.delete(f"/api/stocks/alerts/{alert['id']}/").status_code, 404
        )
        provider.assert_not_called()
