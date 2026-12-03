"""Распределения времени обслуживания: экспоненциальное и Эрланга (запуск: python -m unittest test_service_distributions -v)."""
from dataclasses import replace
import math
import random
import statistics
import unittest

from core import (Parameters, SERVICE_DISTRIBUTIONS, _erlang_unit_quantile, sample_service_duration,
                  service_cv2, simulate)
from service_comparison import compare_service
from site_server import parse_params
from theory import allen_cunneen


class ServiceSamplingTest(unittest.TestCase):
    base = Parameters(50, 2, 2.0, 5, 21)
    cases = (
        ("exponential", {}),
        ("erlang", {"erlang_k": 1}), ("erlang", {"erlang_k": 3}), ("erlang", {"erlang_k": 12}),
    )

    def test_mean_and_variance_match_theory(self):
        """Среднее всегда равно заданному, разброс (CV²) совпадает с формулой."""
        for kind, kw in self.cases:
            p = replace(self.base, service_distribution=kind, **kw)
            rng = random.Random(11)
            xs = [sample_service_duration(rng, p) for _ in range(120000)]
            mean = statistics.mean(xs)
            cv2 = statistics.pvariance(xs) / mean ** 2
            theory = service_cv2(kind, p.erlang_k)
            with self.subTest(kind=kind, **kw):
                self.assertTrue(all(x > 0 for x in xs))
                self.assertAlmostEqual(mean, 2.0, delta=0.05)
                self.assertAlmostEqual(cv2, theory, delta=0.06 * theory + 0.01)

    def test_erlang_quantile_against_closed_form(self):
        for u in (1e-9, 0.01, 0.3, 0.5, 0.77, 0.99, 1 - 1e-9):
            t2 = _erlang_unit_quantile(2, u)
            self.assertAlmostEqual(1 - math.exp(-t2) * (1 + t2), u, delta=1e-11)          # k=2
            t3 = _erlang_unit_quantile(3, u)
            self.assertAlmostEqual(1 - math.exp(-t3) * (1 + t3 + t3 * t3 / 2), u, delta=1e-11)  # k=3
            self.assertAlmostEqual(_erlang_unit_quantile(1, u), -math.log1p(-u), delta=1e-9)   # k=1 — экспонента

    def test_one_random_number_per_client(self):
        """Каждый клиент тратит одно случайное число: потоки разных распределений идут синхронно."""
        for kind, kw in self.cases:
            p = replace(self.base, service_distribution=kind, **kw)
            rng, ref = random.Random(8), random.Random(8)
            for _ in range(50):
                sample_service_duration(rng, p)
                ref.random()
            self.assertEqual(rng.random(), ref.random(), (kind, kw))

    def test_common_random_numbers_keep_order(self):
        """При одном seed более «длинный» u даёт более длинное обслуживание и у экспоненциального, и у Эрланга."""
        a = simulate(replace(self.base, service_distribution="erlang", erlang_k=4))
        b = simulate(replace(self.base, service_distribution="erlang", erlang_k=2))
        da = [c.service_duration_min for c in a.clients]
        db = [c.service_duration_min for c in b.clients]
        n = min(len(da), len(db))
        # ранги совпадают: коэффициент ранговой корреляции Спирмена близок к 1
        ra = {i: r for r, i in enumerate(sorted(range(n), key=lambda i: da[i]))}
        rb = {i: r for r, i in enumerate(sorted(range(n), key=lambda i: db[i]))}
        d2 = sum((ra[i] - rb[i]) ** 2 for i in range(n))
        self.assertGreater(1 - 6 * d2 / (n * (n * n - 1)), 0.99)

    def test_defaults_and_degenerate_cases_equal_exponential(self):
        ref = simulate(self.base)
        p = replace(self.base, service_distribution="erlang", erlang_k=1)
        self.assertEqual(simulate(p).events, ref.events)

    def test_reproducible_and_invariants_hold(self):
        for kind, kw in self.cases:
            p = replace(self.base, service_distribution=kind, random_seed=77, **kw)
            self.assertEqual(simulate(p).as_dict(), simulate(p).as_dict())   # simulate сама вызывает check_invariants

    def test_extreme_shapes_never_produce_zero_duration(self):
        p = replace(self.base, service_distribution="erlang", erlang_k=30, arrival_rate_per_hour=200,
                    duration_hours=12, mean_service_min=0.5)
        for seed in range(40):
            for c in simulate(replace(p, random_seed=seed)).clients:
                self.assertGreater(c.service_end_min, c.service_start_min)

    def test_validation(self):
        for patch in ({"service_distribution": "gamma"}, {"erlang_k": 0}, {"erlang_k": 31}, {"erlang_k": 2.5},
                      {"erlang_k": True}, {"service_distribution": "weibull"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                replace(self.base, **patch).validate()
        for kind in SERVICE_DISTRIBUTIONS:
            replace(self.base, service_distribution=kind).validate()

    def test_parse_params_reads_service_fields(self):
        body = {"arrival_rate_per_hour": 30, "employees_count": 2, "mean_service_min": 2, "duration_hours": 4,
                "random_seed": 1, "service_distribution": "erlang", "erlang_k": "4"}
        p = parse_params(body)
        self.assertEqual((p.service_distribution, p.erlang_k), ("erlang", 4))
        for patch in ({"erlang_k": "abc"}, {"erlang_k": None}, {"erlang_k": 1.5}, {"service_distribution": "x"}):
            with self.assertRaises(ValueError):
                parse_params({**body, **patch})
        self.assertEqual(parse_params({k: v for k, v in body.items() if not k.startswith(("service", "erlang"))}).service_distribution, "exponential")


class ServiceComparisonTest(unittest.TestCase):
    base = Parameters(60, 2, 2.0, 4, 100)

    def test_report_structure_and_pairing(self):
        report = compare_service(self.base, 3)
        self.assertEqual(len(report["runs"]), 6)
        for i in range(0, 6, 2):
            pair = report["runs"][i:i + 2]
            self.assertEqual([r["distribution"] for r in pair], ["exponential", "erlang"])
            self.assertEqual(len({r["seed"] for r in pair}), 1)
        # приходы одинаковы, значит число клиентов в обоих вариантах совпадает
        for i in range(0, 6, 2):
            self.assertEqual(len({r["metrics"]["served_count"] for r in report["runs"][i:i + 2]}), 1)
        self.assertIsNotNone(report["paired_wait_difference"]["erlang"]["ci95"])
        self.assertIsNone(compare_service(self.base, 1)["paired_wait_difference"]["erlang"]["ci95"])
        self.assertNotIn("weibull", report["labels"])

    def test_less_variable_service_waits_less(self):
        """Чем меньше разброс обслуживания, тем короче ожидание (Эрланг k=3 лучше экспоненты)."""
        base = Parameters(50, 2, 2.0, 8, 500)          # загрузка ≈ 0,83
        s = compare_service(base, 12)["summary"]
        self.assertLess(s["erlang"]["avg_wait_min"]["mean"], s["exponential"]["avg_wait_min"]["mean"])
        self.assertLess(s["erlang"]["service_cv"]["mean"], s["exponential"]["service_cv"]["mean"])

    def test_limits(self):
        for repeats in (0, 31, 2.5):
            with self.assertRaises(ValueError):
                compare_service(self.base, repeats)
        with self.assertRaises(ValueError):
            compare_service(replace(self.base, random_seed=2 ** 63 - 1), 2)


class TheoryTest(unittest.TestCase):
    def test_allen_cunneen_reduces_to_known_cases(self):
        p = dict(arrival_rate_per_hour=30, employees_count=1, mean_service_min=1.4, arrival_distribution="poisson",
                 arrival_erlang_k=3, service_distribution="exponential", erlang_k=3)
        lam, m = 0.5, 1.4
        rho = lam * m
        self.assertAlmostEqual(allen_cunneen(p)["avg_wait_min"], rho * m / (1 - rho), places=9)      # M/M/1
        for kind, kw in (("erlang", {"erlang_k": 4}),):
            q = {**p, "service_distribution": kind, **kw}
            es2 = m * m * (1 + service_cv2(kind, q["erlang_k"]))
            self.assertAlmostEqual(allen_cunneen(q)["avg_wait_min"], lam * es2 / (2 * (1 - rho)), places=9)  # Поллачек — Хинчин
        self.assertIsNone(allen_cunneen({**p, "mean_service_min": 2.0}))                              # ρ = 1


if __name__ == "__main__":
    unittest.main()
