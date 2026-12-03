"""Проверки подбора ресурсов на настоящем вычислительном ядре."""
from dataclasses import replace
import unittest

from core import Parameters, simulate
from recommendations import recommend


class RecommendationsTest(unittest.TestCase):
    def check_scenario(self, params):
        return recommend(params, simulate(params).metrics())

    def test_low_load_keeps_current_staff(self):
        result = self.check_scenario(Parameters(10, 2, 1, 2, 42))
        self.assertEqual(result["status"], "keep")
        self.assertEqual(result["recommended_desks"], 2)
        self.assertEqual(result["candidates"][0]["seeds_meeting_targets"], 3)

    def test_high_load_increases_staff_and_checks_targets(self):
        params = Parameters(100, 2, 2, 4, 42)
        result = self.check_scenario(params)
        self.assertEqual(result["status"], "increase")
        self.assertGreater(result["recommended_employees"], params.employees_count)
        self.assertTrue(result["candidates"][-1]["meets_targets"])
        self.assertTrue(all(not row["meets_targets"] for row in result["candidates"][:-1]))

    def test_limit_is_not_reported_as_success(self):
        result = self.check_scenario(Parameters(200, 10, 30, 1, 7))
        self.assertEqual(result["status"], "limit")
        self.assertIsNone(result["recommended_employees"])
        self.assertIsNone(result["recommended_desks"])

    def test_no_clients_has_no_staff_estimate(self):
        params = Parameters(1, 2, 1, 1, 5)
        observed = simulate(params).metrics()
        observed["served_count"] = 0
        result = recommend(params, observed)
        self.assertEqual(result["status"], "insufficient_data")
        self.assertEqual(result["candidates"], [])

    def test_modes_distributions_and_seed_boundary(self):
        base = Parameters(30, 2, 2, 1, 2**63 - 1)
        for mode in ("standard", "fatigue", "lunch", "warmup"):
            result = self.check_scenario(replace(base, service_mode=mode,
                arrival_distribution="erlang", service_distribution="erlang"))
            self.assertEqual(len(result["seeds"]), 3)
            self.assertTrue(all(-(2**63) <= int(seed) < 2**63 for seed in result["seeds"]))
            self.assertTrue(result["candidates"][-1]["meets_targets"])


if __name__ == "__main__":
    unittest.main()
