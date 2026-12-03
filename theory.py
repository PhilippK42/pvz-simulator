"""Теория очередей для сверки симуляции (без базы данных)."""

from __future__ import annotations

import math

from core import service_cv2


def allen_cunneen(p: dict) -> dict | None:
    """Приближённая теория G/G/c (Аллен — Каннен) для любых приходов и обслуживания из системы.

    Ожидание ≈ ожидание M/M/c × (Ca² + Cs²) / 2, где C² — квадрат коэффициента вариации
    интервалов прихода (Ca²) и времени обслуживания (Cs²). Работает при загрузке ρ < 1
    и описывает установившийся режим; для M/G/1 совпадает с формулой Поллачека — Хинчина.
    """
    if p.get("service_mode", "standard") != "standard":
        return None                  # скорость зависит от времени дня: формулы установившегося режима не применимы
    lam = p["arrival_rate_per_hour"] / 60.0
    mu = 1.0 / p["mean_service_min"]
    c = p["employees_count"]
    rho = lam / (c * mu)
    if rho >= 1:
        return None
    ca2 = 1.0 / p["arrival_erlang_k"] if p.get("arrival_distribution") == "erlang" else 1.0
    cs2 = service_cv2(p.get("service_distribution", "exponential"), p.get("erlang_k", 3))
    a = lam / mu
    s = sum(a ** k / math.factorial(k) for k in range(c))
    top = a ** c / (math.factorial(c) * (1 - rho))
    wq_mmc = (top / (s + top)) / (c * mu - lam)
    wq = wq_mmc * (ca2 + cs2) / 2.0
    return {"rho": rho, "ca2": ca2, "cs2": cs2, "avg_wait_min": wq, "avg_queue_len": lam * wq}
