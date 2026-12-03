"""Чтение данных из PostgreSQL для сайта (история, показатели, журнал, воспроизведение).

Запись делает storage.py сокомандника, здесь только SELECT.
"""

from __future__ import annotations

import math

import psycopg
from psycopg.rows import dict_row

from theory import allen_cunneen

EXPERIMENT_SQL = """
SELECT e.experiment_id, e.scenario_name, e.started_at, e.arrival_rate_per_hour,
       e.employees_count, e.mean_service_min, e.duration_hours, e.random_seed,
       e.compute_ms, e.status, e.service_distribution, e.erlang_k,
       e.arrival_distribution, e.arrival_erlang_k, e.service_mode, e.speed_percent,
       r.avg_wait_min, r.avg_service_min, r.avg_queue_len, r.max_queue_len,
       r.utilization, r.idle_share, r.served_count, r.max_wait_min,
       r.share_wait_over_10, r.finished_at_min
FROM experiments e LEFT JOIN results r USING (experiment_id)
"""

RESULT_KEYS = ("avg_wait_min", "avg_service_min", "avg_queue_len", "max_queue_len",
               "utilization", "idle_share", "served_count", "max_wait_min",
               "share_wait_over_10", "finished_at_min")


def _shape(row: dict) -> dict:
    """Строка БД -> JSON-словарь: числа Decimal в float, seed строкой (JS теряет точность выше 2^53)."""
    params = {
        "arrival_rate_per_hour": int(row["arrival_rate_per_hour"]),
        "employees_count": int(row["employees_count"]),
        "mean_service_min": float(row["mean_service_min"]),
        "duration_hours": int(row["duration_hours"]),
        "random_seed": str(row["random_seed"]),
        "arrival_distribution": row["arrival_distribution"],
        "arrival_erlang_k": row["arrival_erlang_k"],
        "service_distribution": row["service_distribution"],
        "erlang_k": row["erlang_k"],
        "service_mode": row["service_mode"],
        "speed_percent": row["speed_percent"],
    }
    result = None
    if row["avg_wait_min"] is not None:
        result = {k: row[k] for k in RESULT_KEYS}
        result["theory"] = erlang_c(params)
        result["approx"] = allen_cunneen(params)
    return {
        "experiment_id": int(row["experiment_id"]),
        "scenario_name": row["scenario_name"],
        "started_at": row["started_at"].isoformat(),
        "status": row["status"],
        "compute_ms": row["compute_ms"],
        "parameters": params,
        "results": result,
    }


def erlang_c(p: dict) -> dict | None:
    """Теория M/M/c для сверки (только при загрузке ρ < 1, иначе очередь растёт бесконечно)."""
    if p.get("service_mode", "standard") != "standard":
        return None  # Скорость меняется в течение дня: установившегося режима нет.
    if p.get("arrival_distribution") == "erlang" and p.get("arrival_erlang_k") != 1:
        return None  # Интервалы не экспоненциальные: это уже не M/M/c.
    distribution = p.get("service_distribution", "exponential")
    if distribution != "exponential" and not (distribution == "erlang" and p.get("erlang_k") == 1):
        return None  # Формула M/M/c не является теорией для M/Ek/c.
    lam = p["arrival_rate_per_hour"] / 60.0
    mu = 1.0 / p["mean_service_min"]
    c = p["employees_count"]
    a = lam / mu
    rho = a / c
    if rho >= 1:
        return None
    s = sum(a ** k / math.factorial(k) for k in range(c))
    top = a ** c / (math.factorial(c) * (1 - rho))
    prob_wait = top / (s + top)
    wq = prob_wait / (c * mu - lam)
    return {"rho": rho, "prob_wait": prob_wait, "avg_wait_min": wq, "avg_queue_len": lam * wq}


def get_experiment(dsn: str, exp_id: int) -> dict | None:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        row = conn.execute(EXPERIMENT_SQL + " WHERE e.experiment_id = %s", (exp_id,)).fetchone()
    return _shape(row) if row else None


def list_experiments(dsn: str, limit: int = 50) -> list[dict]:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        rows = conn.execute(
            EXPERIMENT_SQL + " ORDER BY e.started_at DESC, e.experiment_id DESC LIMIT %s", (limit,)
        ).fetchall()
    return [_shape(r) for r in rows]


def get_events(dsn: str, exp_id: int, offset: int = 0, limit: int = 200, kind: str | None = None) -> dict:
    where, args = "WHERE ev.experiment_id = %s", [exp_id]
    if kind:
        where += " AND ev.event_type = %s"
        args.append(kind)
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM events ev {where}", args).fetchone()["n"]
        rows = conn.execute(
            f"""SELECT ev.event_no, ev.event_time_min, ev.event_type, c.client_no,
                       em.employee_no, ev.queue_len
                FROM events ev
                JOIN clients c ON c.experiment_id = ev.experiment_id AND c.client_id = ev.client_id
                LEFT JOIN employees em ON em.employee_id = c.employee_id
                {where} ORDER BY ev.event_no OFFSET %s LIMIT %s""",
            args + [offset, limit],
        ).fetchall()
    return {"total": total, "offset": offset, "items": rows}


def get_playback(dsn: str, exp_id: int) -> dict:
    """Всё, что нужно анимации: клиенты и полный журнал, прочитанные из БД."""
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        clients = conn.execute(
            """SELECT c.client_no, c.arrival_min, c.service_start_min, c.service_end_min, em.employee_no
               FROM clients c LEFT JOIN employees em ON em.employee_id = c.employee_id
               WHERE c.experiment_id = %s ORDER BY c.client_no""", (exp_id,)).fetchall()
        events = conn.execute(
            """SELECT ev.event_no, ev.event_time_min, ev.event_type, c.client_no, em.employee_no, ev.queue_len
               FROM events ev
               JOIN clients c ON c.experiment_id = ev.experiment_id AND c.client_id = ev.client_id
               LEFT JOIN employees em ON em.employee_id = c.employee_id
               WHERE ev.experiment_id = %s ORDER BY ev.event_no""", (exp_id,)).fetchall()
        per_employee = conn.execute(
            """SELECT em.employee_no, COUNT(c.client_id) AS served,
                      COALESCE(SUM(c.service_end_min - c.service_start_min), 0) AS busy_min
               FROM employees em LEFT JOIN clients c ON c.employee_id = em.employee_id
               WHERE em.experiment_id = %s GROUP BY em.employee_no ORDER BY em.employee_no""",
            (exp_id,)).fetchall()
    return {"clients": clients, "events": events, "per_employee": per_employee}
