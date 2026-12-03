"""Транзакционная запись результата ядра в схему PostgreSQL сокомандника."""

from __future__ import annotations

from pathlib import Path
import math
import time

from core import Simulation


RESULT_COLUMNS = (
    "avg_wait_min", "avg_service_min", "avg_queue_len", "max_queue_len",
    "utilization", "idle_share", "served_count", "max_wait_min",
    "share_wait_over_10", "finished_at_min",
)


RESULT_SQL = """
WITH p AS (
    SELECT employees_count, duration_hours FROM experiments WHERE experiment_id = %s
),
c AS (
    SELECT COUNT(*)::integer AS served_count,
           COALESCE(AVG(service_start_min - arrival_min), 0) AS avg_wait_min,
           COALESCE(AVG(service_end_min - service_start_min), 0) AS avg_service_min,
           COALESCE(MAX(service_start_min - arrival_min), 0) AS max_wait_min,
           COALESCE(AVG(CASE WHEN service_start_min - arrival_min > 10 THEN 1.0 ELSE 0.0 END), 0) AS share_wait_over_10,
           COALESCE(SUM(service_end_min - service_start_min), 0) AS busy_min,
           MAX(service_end_min) AS last_finish
    FROM clients WHERE experiment_id = %s
),
timeline AS (
    SELECT event_time_min,
           LAG(event_time_min) OVER (ORDER BY event_no) AS previous_time,
           LAG(queue_len) OVER (ORDER BY event_no) AS previous_queue,
           queue_len
    FROM events WHERE experiment_id = %s
),
q AS (
    SELECT COALESCE(SUM(previous_queue * (event_time_min - previous_time)), 0) AS queue_area,
           COALESCE(MAX(queue_len), 0) AS max_queue_len
    FROM timeline
),
values_to_save AS (
    SELECT c.avg_wait_min, c.avg_service_min,
           q.queue_area / COALESCE(c.last_finish, p.duration_hours * 60.0) AS avg_queue_len,
           q.max_queue_len,
           c.busy_min / (p.employees_count * COALESCE(c.last_finish, p.duration_hours * 60.0)) AS utilization,
           1.0 - c.busy_min / (p.employees_count * COALESCE(c.last_finish, p.duration_hours * 60.0)) AS idle_share,
           c.served_count, c.max_wait_min, c.share_wait_over_10,
           COALESCE(c.last_finish, p.duration_hours * 60.0) AS finished_at_min
    FROM p CROSS JOIN c CROSS JOIN q
)
INSERT INTO results (
    experiment_id, avg_wait_min, avg_service_min, avg_queue_len, max_queue_len,
    utilization, idle_share, served_count, max_wait_min, share_wait_over_10, finished_at_min
)
SELECT %s, avg_wait_min, avg_service_min, avg_queue_len, max_queue_len,
       utilization, idle_share, served_count, max_wait_min, share_wait_over_10, finished_at_min
FROM values_to_save
RETURNING avg_wait_min, avg_service_min, avg_queue_len, max_queue_len,
          utilization, idle_share, served_count, max_wait_min, share_wait_over_10, finished_at_min
"""


def ensure_schema(dsn: str) -> None:
    """Аддитивная миграция: у прежних записей приходы остаются пуассоновскими."""
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        for script in sorted((Path(__file__).parent / "db").glob("migrate_*.sql")):   # по очереди, повторный запуск безопасен
            conn.execute(script.read_text(encoding="utf-8"))


def save_simulation(sim: Simulation, dsn: str, compute_ms: int) -> tuple[int, float]:
    """Сохранить один новый эксперимент целиком либо откатить всё при ошибке.

    Возвращает (experiment_id, время записи с commit в миллисекундах).
    """
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("Установите зависимость: python -m pip install -r requirements.txt") from exc

    if not dsn:
        raise ValueError("Не указан адрес PostgreSQL (DSN)")
    if type(compute_ms) is not int or compute_ms < 0:
        raise ValueError("compute_ms должен быть неотрицательным целым числом")

    started = time.perf_counter()
    p = sim.parameters
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO experiments
                   (scenario_name, arrival_rate_per_hour, employees_count, mean_service_min,
                    duration_hours, random_seed, compute_ms, arrival_distribution, arrival_erlang_k,
                    service_distribution, erlang_k, service_mode, speed_percent, status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'running') RETURNING experiment_id""",
                (p.scenario_name, p.arrival_rate_per_hour, p.employees_count,
                 p.mean_service_min, p.duration_hours, p.random_seed, compute_ms,
                 p.arrival_distribution, p.arrival_erlang_k,
                 p.service_distribution, p.erlang_k,
                 p.service_mode, p.speed_percent),
            )
            experiment_id = cur.fetchone()[0]

            with cur.copy("COPY employees (experiment_id, employee_no) FROM STDIN") as copy:
                for employee_no in range(1, p.employees_count + 1):
                    copy.write_row((experiment_id, employee_no))
            cur.execute("SELECT employee_no, employee_id FROM employees WHERE experiment_id=%s", (experiment_id,))
            staff_ids = dict(cur.fetchall())

            with cur.copy(
                """COPY clients (experiment_id, client_no, employee_id, arrival_min,
                   service_start_min, service_end_min) FROM STDIN"""
            ) as copy:
                for client in sim.clients:
                    copy.write_row((
                        experiment_id, client.number, staff_ids[client.employee_no],
                        client.arrival_min, client.service_start_min, client.service_end_min,
                    ))
            cur.execute("SELECT client_no, client_id FROM clients WHERE experiment_id=%s", (experiment_id,))
            client_ids = dict(cur.fetchall())

            with cur.copy(
                """COPY events (experiment_id, event_no, client_id, event_time_min,
                   event_type, queue_len) FROM STDIN"""
            ) as copy:
                for event in sim.events:
                    copy.write_row((
                        experiment_id, event.number, client_ids[event.client_no],
                        event.time_min, event.type, event.queue_len,
                    ))

            cur.execute(RESULT_SQL, (experiment_id,) * 4)
            saved = dict(zip(RESULT_COLUMNS, cur.fetchone()))
            expected = sim.metrics()
            for name in RESULT_COLUMNS:
                if not math.isclose(float(saved[name]), float(expected[name]), rel_tol=1e-9, abs_tol=1e-8):
                    raise AssertionError(f"SQL и Python расходятся по {name}: {saved[name]} / {expected[name]}")

            cur.execute("UPDATE experiments SET status='completed' WHERE experiment_id=%s", (experiment_id,))
        # Контекст соединения делает COMMIT; при любой ошибке будет ROLLBACK.
    return experiment_id, (time.perf_counter() - started) * 1000
