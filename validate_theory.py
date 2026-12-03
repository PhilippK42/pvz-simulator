"""Сверка симуляции с теорией очередей: M/G/1 (Поллачек — Хинчин) и G/G/c (Аллен — Каннен).

Запуск: python validate_theory.py [число повторов]. Берётся короткое обслуживание (0,5 мин),
чтобы за 12 часов смена успевала выйти на установившийся режим, и много повторов.
"""
from dataclasses import asdict, replace
import statistics
import sys

from core import Parameters, simulate
from theory import allen_cunneen

def exact_gm1_wait(rate_per_hour: float, mean_service: float, k: int) -> float:
    """Точное ожидание E_k/M/1: Wq = σ / (μ (1 − σ)), σ — корень σ = (kλ / (kλ + μ(1 − σ)))^k."""
    lam, mu = rate_per_hour / 60.0, 1.0 / mean_service
    lo, hi = 0.0, 1.0 - 1e-12
    for _ in range(200):
        sigma = (lo + hi) / 2
        if (k * lam / (k * lam + mu * (1 - sigma))) ** k > sigma:
            lo = sigma
        else:
            hi = sigma
    return sigma / (mu * (1 - sigma))


REPEATS = int(sys.argv[1]) if len(sys.argv) > 1 else 300
CASES = [
    ("M/M/1, ρ=0,70", dict(arrival_rate_per_hour=84, employees_count=1)),
    ("M/Эрланг(3)/1, ρ=0,70", dict(arrival_rate_per_hour=84, employees_count=1, service_distribution="erlang", erlang_k=3)),
    ("M/M/2, ρ=0,80", dict(arrival_rate_per_hour=192, employees_count=2)),
    ("M/Эрланг(3)/2, ρ=0,80", dict(arrival_rate_per_hour=192, employees_count=2, service_distribution="erlang", erlang_k=3)),
    ("Эрланг(3)/M/1, ρ=0,70", dict(arrival_rate_per_hour=84, employees_count=1, arrival_distribution="erlang", arrival_erlang_k=3)),
]


def main():
    print(f"{'модель':28} {'симуляция, мин':>22} {'теория, мин':>12} {'разница':>9}")
    for name, kw in CASES:
        base = Parameters(**{**dict(arrival_rate_per_hour=60, employees_count=1, mean_service_min=0.5, duration_hours=12, random_seed=1), **kw})
        waits = [simulate(replace(base, random_seed=1000 + i)).metrics()["avg_wait_min"] for i in range(REPEATS)]
        mean, se = statistics.mean(waits), statistics.stdev(waits) / len(waits) ** 0.5
        theory = allen_cunneen(asdict(base))["avg_wait_min"]
        line = f"{name:28} {mean:9.4f} ± {1.96 * se:6.4f}      {theory:10.4f} {100 * (mean - theory) / theory:+8.1f}%"
        if kw.get("arrival_distribution") == "erlang":
            exact = exact_gm1_wait(kw["arrival_rate_per_hour"], 0.5, kw["arrival_erlang_k"])
            line += f"   точная теория E{kw['arrival_erlang_k']}/M/1: {exact:.4f} ({100 * (mean - exact) / exact:+.1f}%)"
        print(line)


if __name__ == "__main__":
    main()
