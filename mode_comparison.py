"""Парное сравнение режимов смены (скорость обслуживания зависит от времени дня)."""
from dataclasses import asdict, replace
import time

from comparison import describe
from core import Parameters, SERVICE_MODES, simulate

LABELS = {"standard": "Стандартный", "fatigue": "Усталость к концу смены", "lunch": "Обеденный спад", "warmup": "Разогрев утром"}


def compare_modes(base: Parameters, repetitions: int = 10, save=None) -> dict:
    """Для каждого seed запускает все режимы смены. Минимальная скорость (speed_percent), приходы,
    число сотрудников и распределение обслуживания берутся из base и одинаковы во всех режимах.
    Случайные числа общие, поэтому разность между режимами объясняется только изменением скорости.

    save(simulation, compute_ms) -> experiment_id; без save база не нужна.
    """
    base.validate()
    if type(repetitions) is not int or not 1 <= repetitions <= 25:
        raise ValueError("Повторов должно быть от 1 до 25")
    if base.random_seed + repetitions - 1 >= 2**63:
        raise ValueError("Для повторов не хватает допустимых seed: уменьшите начальный seed")
    rows = []
    for i in range(repetitions):
        for mode in SERVICE_MODES:
            p = replace(base, service_mode=mode, random_seed=base.random_seed + i,
                        scenario_name=f"Режим: {LABELS[mode]}, повтор {i + 1}")
            started = time.perf_counter()
            sim = simulate(p)
            compute_ms = round((time.perf_counter() - started) * 1000)
            experiment_id = save(sim, compute_ms) if save else None
            rows.append({"repeat": i + 1, "seed": str(p.random_seed), "distribution": mode,
                         "experiment_id": experiment_id, "metrics": sim.metrics()})
    summary = {}
    for mode in SERVICE_MODES:
        group = [r for r in rows if r["distribution"] == mode]
        summary[mode] = {key: describe([r["metrics"][key] for r in group]) for key in group[0]["metrics"]}
    waits = {m: [r["metrics"]["avg_wait_min"] for r in rows if r["distribution"] == m] for m in SERVICE_MODES}
    paired = {m: describe([a - b for a, b in zip(waits[m], waits["standard"])]) for m in SERVICE_MODES if m != "standard"}
    parameters = asdict(base)
    parameters["random_seed"] = str(base.random_seed)
    return {"parameters": parameters, "repetitions": repetitions, "runs": rows, "summary": summary,
            "labels": LABELS, "paired_wait_difference": paired,
            "method": f"В каждом повторе одинаковые seed, приходы, число сотрудников, распределение и среднее время обслуживания. "
                      f"Меняется только скорость обслуживания в течение дня (минимум {base.speed_percent}% от обычной). "
                      "95% интервалы приблизительные и относятся к среднему по повторам."}
