"""Математика и воспроизводимость двух моделей прихода."""
from dataclasses import replace
import random
import statistics
import unittest

from core import Parameters, sample_arrival_gap, simulate
from comparison import compare_distributions
from site_server import parse_params


class ArrivalDistributionsTest(unittest.TestCase):
    base = Parameters(50, 2, 2, 5, 21)

    def test_gap_moments(self):
        for distribution, k in (("poisson", 1), ("erlang", 3)):
            p = replace(self.base, arrival_distribution=distribution, arrival_erlang_k=k)
            rng = random.Random(721)
            gaps = [sample_arrival_gap(rng, p) for _ in range(50000)]
            mean = 60 / p.arrival_rate_per_hour
            self.assertTrue(all(g > 0 for g in gaps))
            self.assertAlmostEqual(statistics.mean(gaps), mean, delta=0.02)
            variance = mean**2 / k
            self.assertAlmostEqual(statistics.pvariance(gaps), variance, delta=0.06 * variance)

    def test_legacy_and_k_one(self):
        original = simulate(self.base)
        rng = random.Random(self.base.random_seed)
        self.assertEqual(original.clients[0].arrival_min, rng.expovariate(50/60))
        self.assertEqual(original.metrics(), simulate(replace(self.base, arrival_distribution="erlang", arrival_erlang_k=1)).metrics())
        self.assertEqual(original.events, simulate(replace(self.base, arrival_distribution="erlang", arrival_erlang_k=1)).events)

    def test_arrivals_change_service_durations_do_not(self):
        a = simulate(self.base)
        p = replace(self.base, arrival_distribution="erlang")
        b = simulate(p)
        self.assertEqual(b.as_dict(), simulate(p).as_dict())
        self.assertNotEqual([c.arrival_min for c in a.clients], [c.arrival_min for c in b.clients])
        self.assertTrue(all(x.service_duration_min == y.service_duration_min for x,y in zip(a.clients,b.clients)))
        self.assertEqual([c.arrival_min for c in b.clients], [c.arrival_min for c in simulate(replace(p, employees_count=3)).clients])

    def test_invalid_inputs(self):
        for patch in ({"arrival_erlang_k": 1.5}, {"arrival_erlang_k": 0}, {"arrival_erlang_k": True}, {"arrival_distribution": "weibull"}, {"service_distribution": "gamma"}, {"service_distribution": "weibull"}):
            with self.assertRaises(ValueError):
                parse_params({**self.base.__dict__, **patch})

    def test_paired_report_and_seed_limit(self):
        report = compare_distributions(self.base, 3)
        self.assertEqual(len(report["runs"]), 6)
        for a,b in zip(report["runs"][::2], report["runs"][1::2]):
            self.assertEqual(a["seed"], b["seed"])
            self.assertEqual((a["distribution"], b["distribution"]), ("poisson", "erlang"))
        self.assertLess(report["summary"]["erlang"]["arrival_gap_cv"]["mean"], report["summary"]["poisson"]["arrival_gap_cv"]["mean"])
        self.assertIsNotNone(report["paired_wait_difference"]["ci95"])
        self.assertIsNone(compare_distributions(self.base, 1)["paired_wait_difference"]["ci95"])
        for base,repeats in ((replace(self.base, random_seed=2**63-1),2),(self.base,51)):
            with self.assertRaises(ValueError):
                compare_distributions(base,repeats)


if __name__ == "__main__":
    unittest.main()
