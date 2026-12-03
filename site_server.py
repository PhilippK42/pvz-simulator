"""Сайт симулятора ПВЗ: форма -> core.py -> storage.py -> PostgreSQL -> чтение -> страница.

Только стандартная библиотека + psycopg (он уже нужен storage.py). Запуск: python site_server.py
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import threading
import time
import webbrowser
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import core
import reader
import storage
from mode_comparison import compare_modes
from recommendations import recommend
from service_comparison import compare_service
from comparison import compare_distributions

ROOT = Path(__file__).resolve().parent
INDEX = ROOT / "Web" / "index.html"
HOST, PORT = os.environ.get("PVZ_HOST", "127.0.0.1"), int(os.environ.get("PVZ_PORT", "8000"))
MAX_BODY = 64 * 1024


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _json_default(o):
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(type(o).__name__)


def _int(value, name: str) -> int:
    """JSON-число или строка -> int. Дробные и мусорные значения отклоняются (ядро требует строго int)."""
    if isinstance(value, bool):
        raise ValueError(f"{name}: нужно число")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,20}", value.strip()):
        return int(value.strip())
    raise ValueError(f"{name}: нужно целое число")


def _float(value, name: str) -> float:
    """JSON-число или строка -> float; логические значения и мусор отклоняются."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name}: нужно число")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: нужно число")


def parse_params(body: dict, scenario_name: str | None = None) -> core.Parameters:
    if not isinstance(body, dict):
        raise ValueError("Тело запроса должно быть JSON-объектом")
    seed_raw = body.get("random_seed")
    seed = random.SystemRandom().randrange(1, 2**31) if seed_raw in (None, "") else _int(seed_raw, "Seed")
    try:
        service = float(body["mean_service_min"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Среднее обслуживание должно быть числом")
    for key in ("arrival_rate_per_hour", "employees_count", "duration_hours"):
        if key not in body:
            raise ValueError(f"Не указан параметр {key}")
    params = core.Parameters(
        arrival_rate_per_hour=_int(body["arrival_rate_per_hour"], "Интенсивность"),
        employees_count=_int(body["employees_count"], "Сотрудников"),
        mean_service_min=service,
        duration_hours=_int(body["duration_hours"], "Длительность"),
        random_seed=seed,
        arrival_distribution=body.get("arrival_distribution", "poisson"),
        arrival_erlang_k=_int(body.get("arrival_erlang_k", 3), "Форма Эрланга k"),
        service_distribution=body.get("service_distribution", "exponential"),
        erlang_k=_int(body.get("erlang_k", 3), "Форма Эрланга для обслуживания k"),
        service_mode=body.get("service_mode", "standard"),
        speed_percent=_int(body.get("speed_percent", 70), "Минимальная скорость"),
        scenario_name=(scenario_name or body.get("scenario_name") or "Ручной запуск").strip()
        if isinstance(scenario_name or body.get("scenario_name") or "Ручной запуск", str) else "",
    )
    params.validate()
    return params


class App:
    def __init__(self, dsn: str):
        self.dsn = dsn
        storage.ensure_schema(dsn)

    def run_and_save(self, params: core.Parameters) -> dict:
        """Главная цепочка: ядро считает -> проверка -> storage.py пишет -> читаем обратно из БД."""
        t0 = time.perf_counter()
        sim = core.simulate(params)
        core.check_invariants(sim)
        compute_ms = int((time.perf_counter() - t0) * 1000)
        exp_id, write_ms = storage.save_simulation(sim, self.dsn, compute_ms)
        exp = reader.get_experiment(self.dsn, exp_id)
        exp["write_ms"] = round(write_ms, 1)
        return exp


class Handler(BaseHTTPRequestHandler):
    app: App
    server_version = "PvzSim/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.command, self.path))

    # ---- ответы
    def _send(self, status: int, payload, ctype="application/json; charset=utf-8"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, default=_json_default, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _fail(self, status: int, code: str, message: str):
        self._send(status, {"error": {"code": code, "message": message}})

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(422, "validation_error", "Неверный Content-Length")
        if n > MAX_BODY:
            raise ApiError(422, "validation_error", "Слишком большое тело запроса")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            raise ApiError(422, "validation_error", "Тело запроса не является корректным JSON")

    def _dispatch(self, method: str):
        try:
            path, _, query = self.path.partition("?")
            q = dict(kv.split("=", 1) for kv in query.split("&") if "=" in kv)
            self._route(method, path.rstrip("/") or "/", q)
        except ApiError as e:
            self._fail(e.status, e.code, e.message)
        except ValueError as e:
            self._fail(422, "validation_error", str(e))
        except Exception as e:  # noqa: BLE001 - наружу не отдаём трассу, только в консоль
            sys.stderr.write(f"ОШИБКА: {type(e).__name__}: {e}\n")
            self._fail(500, "internal_error", "Внутренняя ошибка сервера. Подробности в консоли сервера.")

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    # ---- маршруты
    def _route(self, method: str, path: str, q: dict):
        app = self.app
        if method == "GET" and path in ("/", "/index.html"):
            return self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
        if method == "GET" and path == "/api/health":
            import psycopg
            with psycopg.connect(app.dsn) as c:
                c.execute("SELECT 1")
            return self._send(200, {"status": "ok", "database": "ok"})
        if method == "GET" and path == "/api/scenarios":
            return self._send(200, [
                {"name": n, "arrival_rate_per_hour": a, "employees_count": e, "mean_service_min": 2.0, "duration_hours": 8}
                for n, (a, e) in core.SCENARIOS.items()])
        if path == "/api/experiments":
            if method == "GET":
                limit = min(max(self._qint(q, "limit", 50), 1), 200)
                return self._send(200, reader.list_experiments(app.dsn, limit))
            body = self._body()
            return self._send(201, app.run_and_save(parse_params(body)))
        if path == "/api/compare-distributions" and method == "POST":
            body = self._body()
            base = parse_params(body)
            repetitions = _int(body.get("repetitions", 10), "Повторы")
            report = compare_distributions(base, repetitions,
                lambda sim, ms: storage.save_simulation(sim, app.dsn, ms)[0])
            return self._send(201, report)
        if path == "/api/compare-service" and method == "POST":
            body = self._body()
            base = parse_params(body)
            repetitions = _int(body.get("repetitions", 10), "Повторы")
            report = compare_service(base, repetitions,
                lambda sim, ms: storage.save_simulation(sim, app.dsn, ms)[0])
            return self._send(201, report)
        if path == "/api/compare-modes" and method == "POST":
            body = self._body()
            base = parse_params(body)
            repetitions = _int(body.get("repetitions", 10), "Повторы")
            report = compare_modes(base, repetitions,
                lambda sim, ms: storage.save_simulation(sim, app.dsn, ms)[0])
            return self._send(201, report)
        if path == "/api/compare" and method == "POST":
            body = self._body()
            base = parse_params(body, "Сравнение")
            more = _int(body.get("employees_b", base.employees_count + 1), "employees_b")
            from dataclasses import replace
            b_params = replace(base, employees_count=more, scenario_name=f"Сравнение: {more} сотр.")
            b_params.validate()
            a = app.run_and_save(replace(base, scenario_name=f"Сравнение: {base.employees_count} сотр."))
            b = app.run_and_save(b_params)
            return self._send(201, {"seed": str(base.random_seed), "a": a, "b": b})
        m = re.fullmatch(r"/api/experiments/(\d{1,18})(/events|/playback|/recommendations)?", path)
        if m and method == "GET":
            exp_id, tail = int(m.group(1)), m.group(2)
            exp = reader.get_experiment(app.dsn, exp_id)
            if exp is None:
                raise ApiError(404, "not_found", f"Эксперимент {exp_id} не найден")
            if tail == "/recommendations":
                if exp["status"] != "completed" or exp["results"] is None:
                    raise ApiError(409, "not_completed", "Рекомендации доступны после завершения эксперимента")
                params = parse_params(exp["parameters"], exp["scenario_name"])
                return self._send(200, recommend(params, exp["results"]))
            if tail == "/events":
                return self._send(200, reader.get_events(
                    app.dsn, exp_id, max(self._qint(q, "offset", 0), 0),
                    min(max(self._qint(q, "limit", 200), 1), 1000), q.get("type") or None))
            if tail == "/playback":
                return self._send(200, {**exp, **reader.get_playback(app.dsn, exp_id)})
            return self._send(200, exp)
        raise ApiError(404, "not_found", "Такого адреса нет")

    @staticmethod
    def _qint(q: dict, key: str, default: int) -> int:
        try:
            return int(q.get(key, default))
        except ValueError:
            raise ApiError(422, "validation_error", f"Параметр {key} должен быть целым числом")


def resolve_dsn() -> str:
    dsn = os.environ.get("PVZ_DSN")
    if dsn:
        return dsn
    import local_db
    if (local_db.BIN / "pg_ctl.exe").exists():
        return local_db.ensure_local_db()  # встроенный PostgreSQL сокомандника (Windows)
    raise RuntimeError("Укажите PVZ_DSN или используйте встроенный PostgreSQL")


def main():
    dsn = resolve_dsn()
    Handler.app = App(dsn)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print(f"Сайт: {url}   (остановить: Ctrl+C)\nБД: {dsn}")
    if HOST == "0.0.0.0":
        import socket
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            ip = "IP-компьютера"
        print(f"С телефона (та же Wi-Fi сеть): http://{ip}:{PORT}/")
    if os.environ.get("PVZ_NO_BROWSER") != "1":
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено")


if __name__ == "__main__":
    main()
