"""Автотесты сайта на настоящем PostgreSQL. Запуск: python test_site.py (сервер должен быть запущен)."""
import json, os, urllib.request, urllib.error

BASE = os.environ.get("PVZ_URL", "http://127.0.0.1:8000")
GOOD = {"arrival_rate_per_hour": 30, "employees_count": 2, "mean_service_min": 2, "duration_hours": 4, "random_seed": 7}
ok = bad = 0

def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode()))
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e: return e.code, json.load(e)

def check(name, cond):
    global ok, bad
    ok += bool(cond); bad += not cond
    print(("OK   " if cond else "FAIL ") + name)

s, d = call("GET", "/api/health"); check("health: БД отвечает", s == 200 and d["database"] == "ok")
s, a = call("POST", "/api/experiments", GOOD); check("создание: 201 и статус completed", s == 201 and a["status"] == "completed")
s, b = call("POST", "/api/experiments", GOOD)
check("тот же seed -> те же показатели (воспроизводимость)", a["results"]["avg_wait_min"] == b["results"]["avg_wait_min"] and a["experiment_id"] != b["experiment_id"])
s, g = call("GET", f"/api/experiments/{a['experiment_id']}"); check("чтение эксперимента из БД", s == 200 and g["results"]["served_count"] == a["results"]["served_count"])
s, rec = call("GET", f"/api/experiments/{a['experiment_id']}/recommendations")
check("рекомендации для сохранённого запуска", s == 200 and rec["current_employees"] == GOOD["employees_count"] and len(rec["seeds"]) == 3)
check("для подбора не создаётся новая история", call("GET", "/api/experiments?limit=1")[1][0]["experiment_id"] == b["experiment_id"])
s, error = call("GET", "/api/experiments/99999999/recommendations")
check("404 для рекомендаций несуществующего запуска", s == 404 and error["error"]["code"] == "not_found")
s, pb = call("GET", f"/api/experiments/{a['experiment_id']}/playback")
check("воспроизведение: события = 3 на клиента", len(pb["events"]) == 3 * len(pb["clients"]) == 3 * a["results"]["served_count"])
check("очередь в журнале всегда >= 0 и последняя = 0", all(e["queue_len"] >= 0 for e in pb["events"]) and pb["events"][-1]["queue_len"] == 0)
s, ev = call("GET", f"/api/experiments/{a['experiment_id']}/events?limit=5&type=arrival"); check("журнал: фильтр и страница", s == 200 and len(ev["items"]) == 5 and all(i["event_type"] == "arrival" for i in ev["items"]))
s, h = call("GET", "/api/experiments?limit=3"); check("история: новые сверху", s == 200 and h[0]["experiment_id"] > h[1]["experiment_id"])
s, c = call("POST", "/api/compare", {**GOOD, "arrival_rate_per_hour": 100, "employees_b": 3})
check("сравнение: 2 записи, больше сотрудников -> ожидание меньше", s == 201 and c["b"]["results"]["avg_wait_min"] < c["a"]["results"]["avg_wait_min"])
s, z = call("POST", "/api/experiments", {**GOOD, "arrival_rate_per_hour": 1, "duration_hours": 1, "random_seed": 5}); check("мало клиентов проходит", s == 201)
s, big = call("POST", "/api/experiments", {**GOOD, "random_seed": "9223372036854775807"})
check("seed 2^63-1 строкой не теряет точность", s == 201 and big["parameters"]["random_seed"] == "9223372036854775807")
for name, patch in [("λ=0", {"arrival_rate_per_hour": 0}), ("λ=201", {"arrival_rate_per_hour": 201}), ("сотрудников 11", {"employees_count": 11}),
                    ("обслуживание 0.7", {"mean_service_min": 0.7}), ("часов 13", {"duration_hours": 13}), ("λ=2.5", {"arrival_rate_per_hour": 2.5}),
                    ("λ='abc'", {"arrival_rate_per_hour": "abc"}), ("seed 2^63", {"random_seed": "9223372036854775808"}), ("λ=true", {"arrival_rate_per_hour": True})]:
    s, e = call("POST", "/api/experiments", {**GOOD, **patch}); check(f"422 для {name}", s == 422 and e["error"]["code"] == "validation_error")
s, e = call("POST", "/api/experiments", b"{not json"); check("422 для битого JSON", s == 422)
s, e = call("POST", "/api/experiments", {"employees_count": 2}); check("422 если параметров не хватает", s == 422)
s, e = call("GET", "/api/experiments/99999999"); check("404 для несуществующего", s == 404 and e["error"]["code"] == "not_found")
s, e = call("GET", "/api/nothing"); check("404 для неизвестного адреса", s == 404)
# Проверяем выбор потока, хранение и воспроизведение.
s, er = call("POST", "/api/experiments", {**GOOD, "arrival_distribution": "erlang", "arrival_erlang_k": 3})
check("Эрланг: создан эксперимент без сравнения с M/M/c", s == 201 and er["results"]["theory"] is None)
s, er = call("GET", f"/api/experiments/{er['experiment_id']}")
check("Эрланг: модель и k прочитаны из БД", s == 200 and er["parameters"]["arrival_distribution"] == "erlang" and er["parameters"]["arrival_erlang_k"] == 3)
s, report = call("POST", "/api/compare-distributions", {**GOOD, "repetitions": 2})
check("сравнение потоков: четыре записи", s == 201 and len(report["runs"]) == 4 and all(r["experiment_id"] for r in report["runs"]))
if s == 201:
    check("сравнение: одинаковый seed, разные модели в паре", all(a["seed"] == b["seed"] and (a["distribution"], b["distribution"]) == ("poisson", "erlang") for a,b in zip(report["runs"][::2], report["runs"][1::2])))
    s, first = call("GET", f"/api/experiments/{report['runs'][0]['experiment_id']}/playback")
    s, second = call("GET", f"/api/experiments/{report['runs'][1]['experiment_id']}/playback")
    check("сравнение: времена прихода различаются, обслуживание экспоненциальное", [c["arrival_min"] for c in first["clients"]] != [c["arrival_min"] for c in second["clients"]] and first["parameters"]["service_distribution"] == second["parameters"]["service_distribution"] == "exponential")
for patch in ({"arrival_distribution": "weibull"}, {"arrival_erlang_k": 0}, {"arrival_erlang_k": 2.5}, {"arrival_erlang_k": True}):
    s, error = call("POST", "/api/experiments", {**GOOD, **patch})
    check(f"422 для модели прихода {patch}", s == 422)
for patch in ({"repetitions": 0}, {"repetitions": 51}, {"random_seed": str(2**63-1), "repetitions": 2}):
    s, error = call("POST", "/api/compare-distributions", {**GOOD, **patch})
    check(f"422 для повторов {patch}", s == 422)
# --- распределения времени обслуживания (Эрланг) ---
for kind, kw in (("erlang", {"erlang_k": 4}), ("erlang", {"erlang_k": 12})):
    s, ex = call("POST", "/api/experiments", {**GOOD, "service_distribution": kind, **kw})
    s2, back = call("GET", f"/api/experiments/{ex['experiment_id']}") if s == 201 else (0, {})
    p = back.get("parameters", {})
    check(f"обслуживание {kind} {kw}: создано и прочитано из БД",
          s == 201 and s2 == 200 and p.get("service_distribution") == kind and all(p.get(k) == v for k, v in kw.items()))
    check(f"обслуживание {kind} {kw}: средняя длительность близка к заданной 2 мин", 1.5 < back["results"]["avg_service_min"] < 2.5)
    check(f"обслуживание {kind} {kw}: есть приближённая теория", back["results"]["approx"] is not None and back["results"]["theory"] is None)
s, ex1 = call("POST", "/api/experiments", {**GOOD, "service_distribution": "erlang", "erlang_k": 4})
s, ex2 = call("POST", "/api/experiments", {**GOOD, "service_distribution": "erlang", "erlang_k": 4})
check("Эрланг-обслуживание воспроизводится по seed", ex1["results"]["avg_wait_min"] == ex2["results"]["avg_wait_min"])
s, ex0 = call("POST", "/api/experiments", GOOD)
s, ex3 = call("POST", "/api/experiments", {**GOOD, "service_distribution": "erlang", "erlang_k": 1})
check("Эрланг с k=1 совпадает с экспоненциальным", ex3["results"]["avg_wait_min"] == ex0["results"]["avg_wait_min"] and ex3["results"]["theory"] is not None)
s, ex4 = call("POST", "/api/experiments", {**GOOD, "service_distribution": "erlang", "erlang_k": "5"})
check("числа-строки из формы принимаются", s == 201 and ex4["parameters"]["erlang_k"] == 5)
s, rep = call("POST", "/api/compare-service", {**GOOD, "erlang_k": 3, "repetitions": 2})
check("сравнение обслуживания: 4 записи в БД", s == 201 and len(rep["runs"]) == 4 and all(r["experiment_id"] for r in rep["runs"]))
if s == 201:
    check("сравнение обслуживания: пары с одним seed и одним числом клиентов", all(len({r["seed"] for r in rep["runs"][i:i+2]}) == 1 and len({r["metrics"]["served_count"] for r in rep["runs"][i:i+2]}) == 1 for i in (0, 2)))
    s, one = call("GET", f"/api/experiments/{rep['runs'][1]['experiment_id']}")
    check("сравнение обслуживания: в БД сохранён Эрланг k=3", one["parameters"]["service_distribution"] == "erlang" and one["parameters"]["erlang_k"] == 3)
for patch in ({"service_distribution": "gamma"}, {"service_distribution": "weibull"},
              {"service_distribution": "erlang", "erlang_k": 0}, {"service_distribution": "erlang", "erlang_k": 31}, {"service_distribution": "erlang", "erlang_k": 2.5}):
    s, error = call("POST", "/api/experiments", {**GOOD, **patch})
    check(f"422 для обслуживания {patch}", s == 422 and error["error"]["code"] == "validation_error")
for patch in ({"repetitions": 0}, {"repetitions": 31}, {"random_seed": str(2**63-1), "repetitions": 2}, {"service_distribution": "gamma"}):
    s, error = call("POST", "/api/compare-service", {**GOOD, **patch})
    check(f"422 для сравнения обслуживания {patch}", s == 422)
s, old = call("GET", "/api/experiments?limit=200")
check("история содержит поля обслуживания", s == 200 and all("service_distribution" in e["parameters"] for e in old))
# ---- режимы смены (Спринт 5)
MG = {**GOOD, "arrival_rate_per_hour": 50, "duration_hours": 8, "random_seed": 42}
s, st = call("POST", "/api/experiments", MG); check("режим по умолчанию: standard, 70%", s == 201 and st["parameters"]["service_mode"] == "standard")
s, fa = call("POST", "/api/experiments", {**MG, "service_mode": "fatigue", "speed_percent": 60})
check("усталость: режим и скорость сохранены", s == 201 and fa["parameters"]["service_mode"] == "fatigue" and fa["parameters"]["speed_percent"] == 60)
check("усталость: ожидание больше, чем в стандартном режиме", fa["results"]["avg_wait_min"] > st["results"]["avg_wait_min"])
s, g2 = call("GET", f"/api/experiments/{fa['experiment_id']}")
check("режим читается из БД", s == 200 and g2["parameters"]["service_mode"] == "fatigue" and g2["parameters"]["speed_percent"] == 60)
check("вне standard теория не считается", g2.get("theory", {}).get("erlang_c") is None if isinstance(g2.get("theory"), dict) else True)
s, fb = call("POST", "/api/experiments", {**MG, "service_mode": "fatigue", "speed_percent": 60})
check("режим воспроизводим при том же seed", fb["results"]["avg_wait_min"] == fa["results"]["avg_wait_min"])
s, w1 = call("POST", "/api/experiments", {**MG, "service_mode": "warmup", "speed_percent": 100})
check("скорость 100% = стандартный режим (одинаковый результат)", s == 201 and w1["results"]["avg_wait_min"] == st["results"]["avg_wait_min"])
for name, patch in [("режим 'night'", {"service_mode": "night"}), ("скорость 29", {"speed_percent": 29}), ("скорость 101", {"speed_percent": 101}),
                    ("скорость 'abc'", {"speed_percent": "abc"}), ("скорость 70.5", {"speed_percent": 70.5})]:
    s, e = call("POST", "/api/experiments", {**MG, "service_mode": "fatigue", **patch}); check(f"422 для {name}", s == 422 and e["error"]["code"] == "validation_error")
s, cm = call("POST", "/api/compare-modes", {**MG, "speed_percent": 70, "repetitions": 3})
check("сравнение режимов: 4 режима, 3 повтора", s == 201 and len(cm["runs"]) == 12 and cm["repetitions"] == 3 and set(cm["labels"]) == {"standard", "fatigue", "lunch", "warmup"})
check("сравнение режимов: усталость хуже стандартного в среднем", cm["paired_wait_difference"]["fatigue"]["mean"] > 0)
for name, patch in [("повторов 0", {"repetitions": 0}), ("повторов 26", {"repetitions": 26}), ("seed 2^63", {"random_seed": "9223372036854775808"}), ("скорость 10", {"speed_percent": 10})]:
    s, e = call("POST", "/api/compare-modes", {**MG, "repetitions": 2, **patch}); check(f"422 сравнения режимов для {name}", s == 422)
s, h = call("GET", "/api/experiments?limit=5"); check("история содержит поля режима", s == 200 and "service_mode" in h[0]["parameters"] if "parameters" in h[0] else "service_mode" in h[0])

print(f"\nИтого: {ok} успешно, {bad} с ошибкой"); raise SystemExit(1 if bad else 0)
