"""Парное сравнение моделей прихода при одинаковой заданной интенсивности."""
from dataclasses import asdict, replace
import math
import statistics
import time

from core import Parameters, simulate


def describe(values):
    values = [v for v in values if v is not None]
    n = len(values)
    if n == 0:
        return {"mean": None, "sd": None, "ci95": None, "n": 0}
    mean = statistics.mean(values)
    sd = statistics.stdev(values) if n > 1 else 0.0
    # Критические значения t(0.975, n-1); после 30 степеней свободы — приближение.
    critical = [0, 12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365,
                2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
                2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069,
                2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042]
    t = critical[n - 1] if n <= 31 else 2.04
    margin = t * sd / math.sqrt(n)
    return {"mean": mean, "sd": sd, "n": n, "ci95": [mean - margin, mean + margin] if n > 1 else None}


def compare_distributions(base: Parameters, repetitions: int = 10, save=None) -> dict:
    """save(simulation, compute_ms) -> experiment_id; без save база не нужна.

    Средний интервал и обслуживание совпадают по настройкам. Моменты прихода
    и число клиентов в конечном окне могут отличаться. Для клиентов с одним
    порядковым номером в паре используется та же длительность обслуживания.
    """
    base.validate()
    if type(repetitions) is not int or not 1 <= repetitions <= 50:
        raise ValueError("Повторов должно быть от 1 до 50")
    if base.random_seed + repetitions - 1 >= 2**63:
        raise ValueError("Для повторов не хватает допустимых seed: уменьшите начальный seed")
    rows = []
    for i in range(repetitions):
        for distribution, label in (("poisson", "Пуассон"), ("erlang", "Эрланг")):
            p = replace(base, arrival_distribution=distribution, random_seed=base.random_seed + i,
                        scenario_name=f"Приходы: {label}, повтор {i + 1}")
            started = time.perf_counter()
            sim = simulate(p)
            compute_ms = round((time.perf_counter() - started) * 1000)
            times = [0.0, *(c.arrival_min for c in sim.clients)]
            gaps = [b - a for a, b in zip(times, times[1:])]
            metrics = sim.metrics()
            metrics["arrival_gap_cv"] = statistics.pstdev(gaps) / statistics.mean(gaps) if len(gaps) > 1 else None
            experiment_id = save(sim, compute_ms) if save else None
            rows.append({"repeat": i + 1, "seed": str(p.random_seed), "distribution": distribution,
                         "experiment_id": experiment_id, "metrics": metrics})
    summary = {}
    for distribution in ("poisson", "erlang"):
        group = [r for r in rows if r["distribution"] == distribution]
        summary[distribution] = {key: describe([r["metrics"][key] for r in group]) for key in group[0]["metrics"]}
    differences = [rows[i + 1]["metrics"]["avg_wait_min"] - rows[i]["metrics"]["avg_wait_min"]
                   for i in range(0, len(rows), 2)]
    parameters = asdict(base)
    parameters["random_seed"] = str(base.random_seed)
    return {"parameters": parameters, "repetitions": repetitions, "runs": rows,
            "summary": summary, "paired_wait_difference": describe(differences),
            "method": "В каждой паре одинаковые seed, заданная интенсивность и параметры обслуживания. "
                      "Времена прихода и число клиентов могут отличаться. "
                      "95% интервалы приблизительные и относятся к среднему по повторам."}
