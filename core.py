"""Дискретно-событийное ядро ПВЗ. Единица виртуального времени — минута."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import heapq
import math
import random
from typing import Literal


SCENARIOS: dict[str, tuple[int, int]] = {
    "Обычный день": (30, 2),
    "Пиковая нагрузка": (60, 2),
    "Высокая нагрузка": (100, 2),
    "Добавление сотрудника": (100, 3),
}

SERVICE_DISTRIBUTIONS = ("exponential", "erlang")

# Режимы смены: как меняется скорость обслуживания в течение дня (100 % = обычная скорость).
#   standard — скорость постоянна;
#   fatigue  — линейно падает от 100 % при открытии до speed_percent к закрытию (усталость);
#   lunch    — на «обеденный час» около середины смены скорость равна speed_percent;
#   warmup   — в первый час скорость растёт от speed_percent до 100 % (разогрев).
SERVICE_MODES = ("standard", "fatigue", "lunch", "warmup")
LUNCH_START_SHARE = 0.45     # начало обеда как доля смены
LUNCH_LENGTH_MIN = 60.0      # длина обеденного спада, минуты
WARMUP_MIN = 60.0            # длина разогрева, минуты

# Нижняя граница длительности для Эрланга (минуты). Без неё у формы < 1
# крошечные значения могли бы «слипнуться» со временем начала, и конец равнялся бы началу.
MIN_SERVICE_MIN = 1e-6

EventType = Literal["arrival", "service_start", "service_end"]


@dataclass(frozen=True)
class Parameters:
    arrival_rate_per_hour: int
    employees_count: int
    mean_service_min: float
    duration_hours: int
    random_seed: int
    scenario_name: str = "Ручной запуск"
    arrival_distribution: str = "poisson"
    arrival_erlang_k: int = 3
    # Распределение времени обслуживания. Среднее во всех вариантах равно mean_service_min.
    service_distribution: str = "exponential"   # exponential | erlang
    erlang_k: int = 3                           # форма Эрланга (число экспоненциальных стадий)
    # Режим смены: скорость обслуживания зависит от времени дня.
    service_mode: str = "standard"              # standard | fatigue | lunch | warmup
    speed_percent: int = 70                     # минимальная скорость, % от обычной (30–100)

    def validate(self) -> None:
        if self.service_mode not in SERVICE_MODES:
            raise ValueError("Режим смены: standard, fatigue, lunch или warmup")
        if type(self.speed_percent) is not int or not 30 <= self.speed_percent <= 100:
            raise ValueError("Минимальная скорость: целое число процентов от 30 до 100")
        if self.service_distribution not in SERVICE_DISTRIBUTIONS:
            raise ValueError("Обслуживание: exponential или erlang")
        if type(self.erlang_k) is not int or not 1 <= self.erlang_k <= 30:
            raise ValueError("Форма Эрланга для обслуживания k: целое число от 1 до 30")
        if self.arrival_distribution not in ("poisson", "erlang"):
            raise ValueError("Поток прихода: poisson или erlang")
        if type(self.arrival_erlang_k) is not int or not 1 <= self.arrival_erlang_k <= 30:
            raise ValueError("Форма Эрланга k: целое число от 1 до 30")
        if type(self.arrival_rate_per_hour) is not int or not 1 <= self.arrival_rate_per_hour <= 200:
            raise ValueError("Интенсивность: целое число от 1 до 200 клиентов в час")
        if type(self.employees_count) is not int or not 1 <= self.employees_count <= 10:
            raise ValueError("Сотрудников: целое число от 1 до 10")
        try:
            service = Decimal(str(self.mean_service_min))
        except InvalidOperation as exc:
            raise ValueError("Среднее обслуживание должно быть числом") from exc
        if not service.is_finite() or not Decimal("0.5") <= service <= Decimal("30") or service * 2 != (service * 2).to_integral_value():
            raise ValueError("Среднее обслуживание: 0,5–30 минут с шагом 0,5")
        if type(self.duration_hours) is not int or not 1 <= self.duration_hours <= 12:
            raise ValueError("Длительность: целое число от 1 до 12 часов")
        if type(self.random_seed) is not int or not -(2**63) <= self.random_seed < 2**63:
            raise ValueError("Seed должен помещаться в знаковое 64-битное число")
        if not isinstance(self.scenario_name, str) or not 1 <= len(self.scenario_name.strip()) <= 100:
            raise ValueError("Название сценария: от 1 до 100 символов")


@dataclass
class Client:
    number: int
    arrival_min: float
    service_duration_min: float
    service_start_min: float | None = None
    service_end_min: float | None = None
    employee_no: int | None = None


@dataclass(frozen=True)
class Event:
    number: int
    time_min: float
    type: EventType
    client_no: int
    employee_no: int | None
    queue_len: int


@dataclass
class Simulation:
    parameters: Parameters
    clients: list[Client]
    events: list[Event]

    def as_dict(self) -> dict:
        return {
            "parameters": asdict(self.parameters),
            "employees": list(range(1, self.parameters.employees_count + 1)),
            "clients": [asdict(client) for client in self.clients],
            "events": [asdict(event) for event in self.events],
        }

    def metrics(self) -> dict[str, float | int]:
        """Эталон на Python для проверки будущей/текущей SQL-аналитики."""
        count = len(self.clients)
        horizon = max(c.service_end_min for c in self.clients) if count else self.parameters.duration_hours * 60.0
        waits = [c.service_start_min - c.arrival_min for c in self.clients]
        services = [c.service_end_min - c.service_start_min for c in self.clients]
        queue_area = sum(
            event.queue_len * (self.events[i + 1].time_min - event.time_min)
            for i, event in enumerate(self.events[:-1])
        )
        utilization = sum(services) / (self.parameters.employees_count * horizon)
        return {
            "avg_wait_min": sum(waits) / count if count else 0.0,
            "avg_service_min": sum(services) / count if count else 0.0,
            "avg_queue_len": queue_area / horizon,
            "max_queue_len": max((e.queue_len for e in self.events), default=0),
            "utilization": utilization,
            "idle_share": 1 - utilization,
            "served_count": count,
            "max_wait_min": max(waits, default=0.0),
            "share_wait_over_10": sum(w > 10 for w in waits) / count if count else 0.0,
            "finished_at_min": horizon,
        }


def sample_arrival_gap(rng: random.Random, params: Parameters) -> float:
    """Минуты до следующего клиента, среднее 60 / интенсивность для обоих потоков."""
    rate = params.arrival_rate_per_hour / 60.0
    k = params.arrival_erlang_k if params.arrival_distribution == "erlang" else 1
    if k == 1:
        return rng.expovariate(rate)
    return sum(rng.expovariate(k * rate) for _ in range(k))


def _erlang_unit_quantile(k: int, u: float) -> float:
    """Квантиль Эрланга(k, 1): t, при котором P(T <= t) = u.

    Нужен, чтобы один случайный u давал длительность при любом распределении
    (общие случайные числа): тогда сравнение моделей при одном seed честное.
    Метод Ньютона внутри отрезка, который сужается; при выходе за отрезок — деление пополам.
    """
    def survival(t: float) -> float:
        term = total = 1.0
        for j in range(1, k):
            term *= t / j
            total += term
        return math.exp(-t) * total

    def pdf(t: float) -> float:
        return math.exp(-t + (k - 1) * math.log(t) - math.lgamma(k)) if t > 0 else (1.0 if k == 1 else 0.0)

    target = 1.0 - u                      # нужная вероятность «дольше t»
    lo, hi = 0.0, float(k)
    while survival(hi) > target:           # расширяем правую границу
        hi *= 2.0
    t = float(k)
    for _ in range(200):
        s = survival(t) - target           # убывает по t
        if s > 0:
            lo = t
        else:
            hi = t
        density = pdf(t)
        step = t + s / density if density > 1e-300 else None   # Ньютон: t_new = t + (S(t)-target)/pdf(t)
        t_new = step if step is not None and lo < step < hi else (lo + hi) / 2.0
        if abs(t_new - t) <= 1e-13 * max(1.0, t):
            return t_new
        t = t_new
    return t


def sample_service_duration(rng: random.Random, params: Parameters) -> float:
    """Длительность обслуживания одного клиента, минуты; среднее всегда mean_service_min.

    Каждый клиент расходует РОВНО одно случайное число из генератора обслуживания,
    поэтому при одном seed разные распределения используют одни и те же u.
    """
    mean = params.mean_service_min
    kind = params.service_distribution
    if kind == "exponential" or params.erlang_k == 1:
        return rng.expovariate(1.0 / mean)          # прежнее поведение, побитово совпадает
    u = rng.random()
    k = params.erlang_k
    value = mean / k * _erlang_unit_quantile(k, u)       # сумма k стадий со средним mean/k
    return max(value, MIN_SERVICE_MIN)


def service_cv2(distribution: str, erlang_k: int = 3) -> float:
    """Квадрат коэффициента вариации времени обслуживания (дисперсия / среднее²)."""
    if distribution == "erlang":
        return 1.0 / erlang_k
    return 1.0


def speed_at(params: Parameters, t: float) -> float:
    """Скорость обслуживания в момент t (минуты от открытия), доля от обычной: от 0,3 до 1.

    Скорость фиксируется в момент начала обслуживания клиента (приближение: за время
    одного обслуживания, обычно несколько минут, скорость почти не меняется).
    После закрытия скорость остаётся такой, какой была к закрытию.
    """
    mode = params.service_mode
    if mode == "standard":
        return 1.0
    low = params.speed_percent / 100.0
    closing = params.duration_hours * 60.0
    if mode == "fatigue":
        return 1.0 - (1.0 - low) * min(max(t / closing, 0.0), 1.0)
    if mode == "lunch":
        start = LUNCH_START_SHARE * closing
        return low if start <= t < min(start + LUNCH_LENGTH_MIN, closing) else 1.0
    # warmup
    return low + (1.0 - low) * t / WARMUP_MIN if t < WARMUP_MIN else 1.0


def simulate(params: Parameters) -> Simulation:
    params.validate()
    closing = params.duration_hours * 60.0
    standard_speed = params.service_mode == "standard"

    # Независимые генераторы позволяют честно сравнивать число сотрудников:
    # при одинаковом seed приходы и длительности услуг для клиента одинаковы.
    arrivals_rng = random.Random(params.random_seed)
    service_rng = random.Random(f"service:{params.random_seed}")
    clients: list[Client] = []
    next_arrival = 0.0
    while True:
        next_arrival += sample_arrival_gap(arrivals_rng, params)
        if next_arrival >= closing:
            break
        clients.append(Client(
            number=len(clients) + 1,
            arrival_min=next_arrival,
            service_duration_min=sample_service_duration(service_rng, params),
        ))

    # Ключ: (время, приоритет, порядковый номер, вид, клиент, сотрудник).
    # При равном времени завершение имеет приоритет перед новым приходом.
    pending: list[tuple[float, int, int, EventType, int, int | None]] = [
        (c.arrival_min, 1, c.number, "arrival", c.number, None) for c in clients
    ]
    heapq.heapify(pending)
    waiting: deque[int] = deque()  # FIFO: первым обслуживается первый ожидающий
    free_staff = list(range(1, params.employees_count + 1))
    heapq.heapify(free_staff)
    events: list[Event] = []
    tie_breaker = len(clients) + 1

    def record(time: float, kind: EventType, client_no: int, staff_no: int | None) -> None:
        events.append(Event(len(events) + 1, time, kind, client_no, staff_no, len(waiting)))

    def begin_waiting(time: float) -> None:
        nonlocal tie_breaker
        while waiting and free_staff:
            client_no = waiting.popleft()
            staff_no = heapq.heappop(free_staff)
            client = clients[client_no - 1]
            client.service_start_min = time
            client.employee_no = staff_no
            record(time, "service_start", client_no, staff_no)
            # service_duration_min — «трудоёмкость» при обычной скорости; при сниженной скорости обслуживание дольше
            end_time = time + (client.service_duration_min if standard_speed else client.service_duration_min / speed_at(params, time))
            heapq.heappush(pending, (end_time, 0, tie_breaker, "service_end", client_no, staff_no))
            tie_breaker += 1

    while pending:
        time, _, _, kind, client_no, staff_no = heapq.heappop(pending)
        if kind == "arrival":
            waiting.append(client_no)
            record(time, "arrival", client_no, None)
            begin_waiting(time)
        else:
            clients[client_no - 1].service_end_min = time
            heapq.heappush(free_staff, staff_no)
            record(time, "service_end", client_no, staff_no)
            begin_waiting(time)

    result = Simulation(params, clients, events)
    check_invariants(result)
    return result


def check_invariants(sim: Simulation) -> None:
    """Проверить ключевые правила модели перед сохранением в БД."""
    clients, events = sim.clients, sim.events
    if len(events) != 3 * len(clients):
        raise AssertionError("У каждого клиента должно быть три события")
    if [e.number for e in events] != list(range(1, len(events) + 1)):
        raise AssertionError("Нарушена нумерация событий")
    if any(a.time_min > b.time_min for a, b in zip(events, events[1:])):
        raise AssertionError("Время событий убывает")
    if any(e.queue_len < 0 for e in events) or (events and events[-1].queue_len != 0):
        raise AssertionError("Неверная очередь")
    waiting: deque[int] = deque()
    busy: dict[int, int] = {}
    for event in events:
        if event.type == "arrival":
            if event.employee_no is not None:
                raise AssertionError("У прихода не должно быть сотрудника")
            waiting.append(event.client_no)
        elif event.type == "service_start":
            if not waiting or waiting.popleft() != event.client_no:
                raise AssertionError("Нарушен порядок FIFO")
            if event.employee_no in busy:
                raise AssertionError("Сотрудник уже занят")
            busy[event.employee_no] = event.client_no
        else:
            if busy.get(event.employee_no) != event.client_no:
                raise AssertionError("Обслуживание завершает не тот сотрудник")
            del busy[event.employee_no]
        if len(waiting) != event.queue_len:
            raise AssertionError("Длина очереди не совпадает с журналом")
    if busy or waiting:
        raise AssertionError("После последнего события остались клиенты")
    by_staff: dict[int, list[Client]] = {}
    for client in clients:
        if not 0 <= client.arrival_min < sim.parameters.duration_hours * 60:
            raise AssertionError("Приход после закрытия")
        if client.service_start_min is None or client.service_end_min is None or client.employee_no is None:
            raise AssertionError("Клиент остался без обслуживания")
        if not client.arrival_min <= client.service_start_min < client.service_end_min:
            raise AssertionError("Неверный порядок обслуживания")
        by_staff.setdefault(client.employee_no, []).append(client)
    for staff_clients in by_staff.values():
        staff_clients.sort(key=lambda c: c.service_start_min)
        for previous, current in zip(staff_clients, staff_clients[1:]):
            if previous.service_end_min > current.service_start_min:
                raise AssertionError("Сотрудник обслуживает двух клиентов одновременно")
    if len({(e.client_no, e.type) for e in events}) != len(events):
        raise AssertionError("Повторено событие клиента")
