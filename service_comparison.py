"""Парное сравнение распределений времени обслуживания при одинаковых приходах."""
from dataclasses import asdict, replace
import statistics
import time

from comparison import describe
from core import Parameters, simulate
from theory import allen_cunneen

LABELS = {"exponential": "Экспоненциальное", "erlang": "Эрланга"}
ORDER = ("exponential", "erlang")


def label(distribution: str, p: Parameters) -> str:
    if distribution == "erlang":
        return f"Эрланга (k={p.erlang_k})"
    return LABELS[distribution]


def compare_service(base: Parameters, repetitions: int = 10, save=None) -> dict:
    """Для каждого seed запускает два варианта обслуживания: экспоненциальное
    и Эрланга(k) из base. Среднее время обслуживания одинаково,
    приходы одинаковы (общий генератор), общие случайные числа обслуживания:
    разность между вариантами объясняется только формой распределения.

    save(simulation, compute_ms) -> experiment_id; без save база не нужна.
    """
    base.validate()
    if type(repetitions) is not int or not 1 <= repetitions <= 30:
        raise ValueError("Повторов должно быть от 1 до 30")
    if base.random_seed + repetitions - 1 >= 2**63:
        raise ValueError("Для повторов не хватает допустимых seed: уменьшите начальный seed")
    rows = []
    for i in range(repetitions):
        for distribution in ORDER:
            p = replace(base, service_distribution=distribution, random_seed=base.random_seed + i,
                        scenario_name=f"Обслуживание: {label(distribution, base)}, повтор {i + 1}")
            started = time.perf_counter()
            sim = simulate(p)
            compute_ms = round((time.perf_counter() - started) * 1000)
            durations = [c.service_end_min - c.service_start_min for c in sim.clients]
            metrics = sim.metrics()
            metrics["service_cv"] = (statistics.pstdev(durations) / statistics.mean(durations)
                                     if len(durations) > 1 else None)
            experiment_id = save(sim, compute_ms) if save else None
            rows.append({"repeat": i + 1, "seed": str(p.random_seed), "distribution": distribution,
                         "experiment_id": experiment_id, "metrics": metrics})
    summary, theory = {}, {}
    for distribution in ORDER:
        group = [r for r in rows if r["distribution"] == distribution]
        summary[distribution] = {key: describe([r["metrics"][key] for r in group]) for key in group[0]["metrics"]}
        approx = allen_cunneen(asdict(replace(base, service_distribution=distribution)))
        theory[distribution] = approx["avg_wait_min"] if approx else None
    waits = {d: [r["metrics"]["avg_wait_min"] for r in rows if r["distribution"] == d] for d in ORDER}
    paired = {d: describe([a - b for a, b in zip(waits[d], waits["exponential"])]) for d in ("erlang",)}
    parameters = asdict(base)
    parameters["random_seed"] = str(base.random_seed)
    return {"parameters": parameters, "repetitions": repetitions, "runs": rows, "summary": summary,
            "labels": {d: label(d, base) for d in ORDER}, "paired_wait_difference": paired,
            "theory_wait_min": theory,
            "method": "В каждом повторе одинаковые seed, приходы, число сотрудников и среднее время обслуживания. "
                      "Меняется только форма распределения времени обслуживания. "
                      "95% интервалы приблизительные и относятся к среднему по повторам."}
