"""Режимы смены: скорость обслуживания зависит от времени (запуск: python -m unittest test_modes -v)."""
from dataclasses import replace
import statistics
import unittest

from core import Parameters, SERVICE_DISTRIBUTIONS, SERVICE_MODES, simulate, speed_at
from mode_comparison import compare_modes
from reader import _shape  # noqa: F401  (проверяем, что модуль читается)
from site_server import parse_params
from theory import allen_cunneen


class SpeedProfileTest(unittest.TestCase):
    base = Parameters(50, 2, 2.0, 8, 21, speed_percent=60)

    def test_standard_is_constant_one(self):
        for t in (0, 100, 480, 700):
            self.assertEqual(speed_at(self.base, t), 1.0)

    def test_fatigue_is_linear_down_to_minimum(self):
        p = replace(self.base, service_mode="fatigue")
        self.assertEqual(speed_at(p, 0), 1.0)
        self.assertAlmostEqual(speed_at(p, 240), 0.8)           # середина: (1 + 0,6) / 2
        self.assertAlmostEqual(speed_at(p, 480), 0.6)
        self.assertAlmostEqual(speed_at(p, 600), 0.6)           # после закрытия остаётся минимумом
        values = [speed_at(p, t) for t in range(0, 481, 10)]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_lunch_dip_only_inside_window(self):
        p = replace(self.base, service_mode="lunch")
        start = 0.45 * 480
        self.assertEqual(speed_at(p, start - 0.1), 1.0)
        self.assertAlmostEqual(speed_at(p, start), 0.6)
        self.assertAlmostEqual(speed_at(p, start + 59.9), 0.6)
        self.assertEqual(speed_at(p, start + 60), 1.0)

    def test_lunch_window_is_clipped_for_short_shift(self):
        p = Parameters(50, 2, 2.0, 1, 1, service_mode="lunch", speed_percent=50)   # смена 60 минут
        self.assertEqual(speed_at(p, 26.9), 1.0)
        self.assertAlmostEqual(speed_at(p, 27.0), 0.5)
        self.assertEqual(speed_at(p, 60.0), 1.0)                # окно обрезано закрытием

    def test_warmup_rises_in_first_hour(self):
        p = replace(self.base, service_mode="warmup")
        self.assertAlmostEqual(speed_at(p, 0), 0.6)
        self.assertAlmostEqual(speed_at(p, 30), 0.8)
        self.assertEqual(speed_at(p, 60), 1.0)
        self.assertEqual(speed_at(p, 300), 1.0)

    def test_speed_never_leaves_range(self):
        for mode in SERVICE_MODES:
            for pct in (30, 55, 100):
                p = replace(self.base, service_mode=mode, speed_percent=pct)
                for t in range(0, 700, 7):
                    self.assertTrue(0.3 <= speed_at(p, t) <= 1.0)


class ModeSimulationTest(unittest.TestCase):
    base = Parameters(50, 2, 2.0, 8, 33)

    def test_actual_duration_equals_work_divided_by_speed(self):
        for mode in ("fatigue", "lunch", "warmup"):
            p = replace(self.base, service_mode=mode, speed_percent=50)
            for c in simulate(p).clients:
                expected = c.service_duration_min / speed_at(p, c.service_start_min)
                self.assertAlmostEqual(c.service_end_min - c.service_start_min, expected, delta=1e-9, msg=mode)

    def test_speed_100_percent_equals_standard(self):
        ref = simulate(self.base)
        for mode in ("fatigue", "lunch", "warmup"):
            self.assertEqual(simulate(replace(self.base, service_mode=mode, speed_percent=100)).events, ref.events)

    def test_same_arrivals_and_work_in_every_mode(self):
        ref = simulate(self.base)
        for mode in ("fatigue", "lunch", "warmup"):
            sim = simulate(replace(self.base, service_mode=mode, speed_percent=40))
            self.assertEqual([c.arrival_min for c in sim.clients], [c.arrival_min for c in ref.clients])
            self.assertEqual([c.service_duration_min for c in sim.clients], [c.service_duration_min for c in ref.clients])

    def test_lower_speed_never_shortens_waiting_on_average(self):
        """При тех же клиентах и работе более низкая скорость не уменьшает среднее ожидание."""
        def mean_wait(pct):
            return statistics.mean(simulate(replace(self.base, service_mode="fatigue", speed_percent=pct,
                                                    random_seed=100 + i)).metrics()["avg_wait_min"] for i in range(15))
        waits = [mean_wait(p) for p in (100, 85, 70, 50)]
        self.assertEqual(waits, sorted(waits))
        self.assertGreater(waits[-1], waits[0])

    def test_every_mode_works_with_every_distribution_and_arrival_model(self):
        """Все режимы корректны со всеми распределениями (simulate сам вызывает check_invariants)."""
        for mode in SERVICE_MODES:
            for dist in SERVICE_DISTRIBUTIONS:
                for arrival in ("poisson", "erlang"):
                    for seed in (1, 2, 3):
                        p = replace(self.base, service_mode=mode, service_distribution=dist, arrival_distribution=arrival,
                                    speed_percent=35, random_seed=seed, arrival_rate_per_hour=90)
                        sim = simulate(p)
                        self.assertEqual(sim.events[-1].queue_len, 0)
                        self.assertEqual(simulate(p).as_dict(), sim.as_dict())     # воспроизводимость

    def test_slowdown_increases_actual_service_time(self):
        ref = simulate(self.base).metrics()["avg_service_min"]
        slow = simulate(replace(self.base, service_mode="fatigue", speed_percent=40)).metrics()["avg_service_min"]
        self.assertGreater(slow, ref * 1.1)


class ModeValidationTest(unittest.TestCase):
    base = Parameters(50, 2, 2.0, 8, 33)

    def test_validation(self):
        for patch in ({"service_mode": "night"}, {"speed_percent": 29}, {"speed_percent": 101},
                      {"speed_percent": 55.5}, {"speed_percent": True}, {"speed_percent": "70"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                replace(self.base, **patch).validate()

    def test_parse_params(self):
        body = {"arrival_rate_per_hour": 30, "employees_count": 2, "mean_service_min": 2, "duration_hours": 4,
                "random_seed": 1, "service_mode": "lunch", "speed_percent": "55"}
        p = parse_params(body)
        self.assertEqual((p.service_mode, p.speed_percent), ("lunch", 55))
        for patch in ({"service_mode": "x"}, {"speed_percent": "abc"}, {"speed_percent": 70.5}, {"speed_percent": 10}):
            with self.assertRaises(ValueError):
                parse_params({**body, **patch})
        d = parse_params({k: v for k, v in body.items() if k not in ("service_mode", "speed_percent")})
        self.assertEqual((d.service_mode, d.speed_percent), ("standard", 70))

    def test_theory_not_applied_outside_standard(self):
        p = dict(arrival_rate_per_hour=30, employees_count=2, mean_service_min=2.0, arrival_distribution="poisson",
                 arrival_erlang_k=3, service_distribution="exponential", erlang_k=3)
        self.assertIsNotNone(allen_cunneen(p))
        self.assertIsNone(allen_cunneen({**p, "service_mode": "fatigue"}))


class ModeComparisonTest(unittest.TestCase):
    base = Parameters(50, 2, 2.0, 8, 200, speed_percent=60)

    def test_report_structure(self):
        report = compare_modes(self.base, 3)
        self.assertEqual(len(report["runs"]), 12)
        for i in range(0, 12, 4):
            quad = report["runs"][i:i + 4]
            self.assertEqual([r["distribution"] for r in quad], list(SERVICE_MODES))
            self.assertEqual(len({r["seed"] for r in quad}), 1)
            self.assertEqual(len({r["metrics"]["served_count"] for r in quad}), 1)   # приходы одинаковы
        self.assertEqual(set(report["paired_wait_difference"]), {"fatigue", "lunch", "warmup"})
        self.assertIsNotNone(report["paired_wait_difference"]["fatigue"]["ci95"])

    def test_fatigue_worse_than_standard(self):
        s = compare_modes(replace(self.base, speed_percent=50), 10)["summary"]
        self.assertGreater(s["fatigue"]["avg_wait_min"]["mean"], s["standard"]["avg_wait_min"]["mean"])

    def test_limits(self):
        for repeats in (0, 26, 2.5):
            with self.assertRaises(ValueError):
                compare_modes(self.base, repeats)
        with self.assertRaises(ValueError):
            compare_modes(replace(self.base, random_seed=2 ** 63 - 1), 2)


if __name__ == "__main__":
    unittest.main()
