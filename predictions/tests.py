from datetime import date, timedelta

import numpy as np
from django.test import SimpleTestCase

from .engine import HORIZONS, estimate, features, fit_return


class ModelTests(SimpleTestCase):
    def test_future_observations_do_not_affect_past_estimates(self):
        prices = np.exp(np.arange(260) * 0.0002 + 0.03 * np.sin(np.arange(260)))
        for h in HORIZONS:

            def at_origin(p):
                x = features(p)
                y = np.log(p[20 + h :] / p[20:-h])
                return fit_return(x, y, 160, h)

            self.assertAlmostEqual(
                at_origin(prices), at_origin(prices[:181]), places=10
            )

    def test_constant_series_has_zero_error(self):
        prices = [
            {"close": 75.0, "day": date(2025, 1, 1) + timedelta(days=i)}
            for i in range(240)
        ]
        for h in HORIZONS:
            result = estimate(prices, h)
            self.assertEqual(result["target"], 75)
            self.assertEqual(result["metrics"]["mape"], 0.0)
            self.assertEqual(result["metrics"]["baseline_mape"], 0.0)
