"""Интерактивный запуск ядра с сохранением результата в локальной БД."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import sys
import time

from core import Parameters, simulate
from local_db import ensure_local_db
from storage import save_simulation
from comparison import compare_distributions
import json
from pathlib import Path


def ask_integer(label: str, default: int, minimum: int, maximum: int) -> int:
    while True:
        answer = input(f"{label} ({minimum}–{maximum}) [{default}]: ").strip()
        if not answer:
            return default
        try:
            value = int(answer)
        except ValueError:
            print("Нужно ввести целое число.")
            continue
        if minimum <= value <= maximum:
            return value
        print(f"Допустимый диапазон: от {minimum} до {maximum}.")


def ask_service() -> float:
    while True:
        answer = input("Среднее время обслуживания в минутах (0,5–30, шаг 0,5) [1,5]: ").strip()
        if not answer:
            return 1.5
        try:
            value = Decimal(answer.replace(",", "."))
        except InvalidOperation:
            print("Введите число, например 1,5 или 2.")
            continue
        if value.is_finite() and Decimal("0.5") <= value <= 30 and value * 2 == (value * 2).to_integral_value():
            return float(value)
        print("Нужно число от 0,5 до 30 с шагом 0,5.")


def ask_seed() -> int:
    while True:
        answer = input("Seed для повторяемого результата [42]: ").strip()
        if not answer:
            return 42
        try:
            seed = int(answer)
        except ValueError:
            print("Seed должен быть целым числом.")
            continue
        if -(2**63) <= seed < 2**63:
            return seed
        print("Seed должен помещаться в знаковое 64-битное число.")


def ask_name() -> str:
    while True:
        name = input("Название запуска [Ручной запуск]: ").strip() or "Ручной запуск"
        if len(name) <= 100:
            return name
        print("Название должно содержать не более 100 символов.")


def main() -> None:
    print("СИМУЛЯТОР ПВЗ — НАСТРОЙКА ЗАПУСКА")
    print("Нажмите Enter, чтобы оставить значение в квадратных скобках.\n")
    print("Модель прихода: 1 — пуассоновский поток; 2 — интервалы Эрланга; 3 — сравнить оба")
    choice = ask_integer("Вариант", 1, 1, 3)
    k = ask_integer("Форма Эрланга k", 3, 1, 30) if choice in (2, 3) else 3
    params = Parameters(
        arrival_rate_per_hour=ask_integer("Клиентов в час", 60, 1, 200),
        employees_count=ask_integer("Количество сотрудников", 2, 1, 10),
        mean_service_min=ask_service(),
        duration_hours=ask_integer("Сколько часов приходят клиенты", 8, 1, 12),
        random_seed=ask_seed(),
        scenario_name=ask_name(),
        arrival_distribution="erlang" if choice == 2 else "poisson",
        arrival_erlang_k=k,
    )
    params.validate()

    print("\nРасчёт и сохранение в PostgreSQL...")
    dsn = ensure_local_db()
    if choice == 3:
        repetitions = ask_integer("Число парных повторов", 10, 1, 50)
        report = compare_distributions(params, repetitions,
            lambda sim, ms: save_simulation(sim, dsn, ms)[0])
        for name, summary in report["summary"].items():
            title = "Пуассоновский поток" if name == "poisson" else f"Интервалы Эрланга k={k}"
            print(f"{title}: среднее ожидание {summary['avg_wait_min']['mean']:.3f} мин; "
                  f"средняя очередь {summary['avg_queue_len']['mean']:.3f}; "
                  f"загрузка {summary['utilization']['mean']:.1%}")
        print(report["method"])
        target = Path(__file__).parent / "arrival_comparison_result.json"
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Подробности: {target}; все {2 * repetitions} экспериментов сохранены в БД")
        return
    started = time.perf_counter()
    simulation = simulate(params)
    compute_ms = round((time.perf_counter() - started) * 1000)
    experiment_id, _ = save_simulation(simulation, dsn, compute_ms)
    metrics = simulation.metrics()

    print("\nИТОГ ЗАПУСКА")
    print("Приходы: " + (f"интервалы Эрланга k={k}" if choice == 2 else "пуассоновский поток"))
    print(f"Эксперимент в базе: №{experiment_id} ({params.scenario_name})")
    print(f"Параметры: {params.arrival_rate_per_hour} клиентов/час; {params.employees_count} сотрудников; "
          f"обслуживание в среднем {params.mean_service_min:g} мин; {params.duration_hours} ч; seed {params.random_seed}")
    print(f"Клиентов обслужено: {metrics['served_count']}; событий в журнале: {len(simulation.events)}")
    print(f"Среднее ожидание: {metrics['avg_wait_min']:.3f} мин")
    print(f"Средняя очередь: {metrics['avg_queue_len']:.3f}; максимальная очередь: {metrics['max_queue_len']}")
    print(f"Загрузка сотрудников: {metrics['utilization']:.1%}")
    print("Данные сохранены в таблицах experiments, employees, clients, events, results.")
    print(f"Для просмотра эксперимента №{experiment_id} в pgAdmin подключитесь по адресу {dsn}.")


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        print("\nЗапуск отменён.")
    except Exception as exc:
        print(f"\nОшибка: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
