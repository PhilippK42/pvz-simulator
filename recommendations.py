"""Подбор числа выдающих по повторным симуляциям текущего сценария."""
from dataclasses import replace
from functools import lru_cache
from statistics import mean

from core import Parameters, simulate

TARGETS = {"avg_wait_min": 5.0, "share_wait_over_10": 0.10, "utilization": 0.85}
REPETITIONS = 3
MAX_EMPLOYEES = 10


def _meets_targets(metrics):
    return all(metrics[key] <= limit for key, limit in TARGETS.items())


def _seeds(seed):
    # Соседние значения с корректным переходом через границу signed bigint.
    return [((seed + i + 2**63) % 2**64) - 2**63 for i in range(REPETITIONS)]


@lru_cache(maxsize=32)
def _evaluate(params):
    rows = []
    for seed in _seeds(params.random_seed):
        sim = simulate(replace(params, random_seed=seed))
        metrics = sim.metrics()
        # Загрузка по полной смене плюс дообслуживание для оценки ресурсов.
        horizon = max(params.duration_hours * 60, metrics["finished_at_min"])
        busy_minutes = sum(c.service_end_min - c.service_start_min for c in sim.clients)
        rows.append({
            "avg_wait_min": metrics["avg_wait_min"],
            "share_wait_over_10": metrics["share_wait_over_10"],
            "utilization": busy_minutes / (params.employees_count * horizon),
            "served_count": metrics["served_count"],
            "max_queue_len": metrics["max_queue_len"],
            "overtime_min": max(0, metrics["finished_at_min"] - params.duration_hours * 60),
        })
    average = {key: mean(row[key] for row in rows) for key in rows[0]}
    return {
        "employees_count": params.employees_count,
        "metrics": average,
        "meets_targets": _meets_targets(average),
        "seeds_meeting_targets": sum(_meets_targets(row) for row in rows),
    }


def recommend(params: Parameters, observed: dict) -> dict:
    params.validate()
    output = {
        "targets": dict(TARGETS),
        "repetitions": REPETITIONS,
        "seeds": [str(seed) for seed in _seeds(params.random_seed)],
        "current_employees": params.employees_count,
        "observed": {key: observed[key] for key in (
            "avg_wait_min", "share_wait_over_10", "utilization", "max_queue_len", "served_count")},
        "recommended_employees": None,
        "recommended_desks": None,
        "candidates": [],
        "notes": [
            "Для подбора используются средние показатели трёх повторов текущего сценария.",
            "Загрузка для подбора считается за полную смену с дообслуживанием. "
            "В основных показателях ядро считает её до последнего обслуживания.",
            "Стол означает оборудованное место выдачи. Принято одно место на одновременно работающего сотрудника. "
            "Число столов отдельно в ядре не моделируется.",
            "Ориентиры ожидания и загрузки заданы для этого учебного подбора. "
            "Три повтора дают предварительную оценку потребности в ресурсах.",
        ],
    }
    if observed["served_count"] == 0:
        output.update(status="insufficient_data", title="В этом запуске клиенты не пришли")
        output["notes"].append("Повторите симуляцию с другим seed или более длительной сменой для оценки штата.")
        return output

    for count in range(params.employees_count, MAX_EMPLOYEES + 1):
        candidate = _evaluate(replace(params, employees_count=count, scenario_name="Подбор ресурсов"))
        output["candidates"].append(candidate)
        if candidate["meets_targets"]:
            output.update(
                status="keep" if count == params.employees_count else "increase",
                title="Текущий штат достигает ориентиров" if count == params.employees_count
                else "Увеличьте число одновременно работающих выдающих",
                recommended_employees=count,
                recommended_desks=count,
            )
            break
    else:
        output.update(status="limit", title="В пределах 10 сотрудников ориентиры не достигнуты")
        output["notes"].append(
            "Рассмотрите снижение времени обслуживания или распределение потока по времени. "
            "Проверьте изменённые условия отдельной симуляцией."
        )

    if observed["share_wait_over_10"] > TARGETS["share_wait_over_10"]:
        output["notes"].append("В исходном запуске слишком много клиентов ждали свыше 10 минут. "
                               "Ориентируйтесь на таблицу подбора для планирования дополнительной выдачи.")
    if params.service_mode != "standard" and params.speed_percent < 100:
        output["notes"].append("Подбор учитывает выбранное снижение скорости. "
                               "Организуйте подмену на время спада и сравните результат со стандартным режимом.")
    overtime = max(0, observed.get("finished_at_min", 0) - params.duration_hours * 60)
    if overtime > 5:
        output["notes"].append(f"В исходном запуске дообслуживание заняло ещё {overtime:.1f} мин после закрытия.")
    return output
