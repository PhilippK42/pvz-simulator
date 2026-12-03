-- =====================================================================
-- Физическая схема БД: симулятор СМО для ПВЗ (PostgreSQL 14+)
-- Концептуальная ER-модель (Спринт 2) -> 5 таблиц.
--
-- Запуск:
--   createdb pvz_sim
--   psql -d pvz_sim -f schema.sql
--   psql -v ON_ERROR_STOP=1 -d pvz_sim -f schema.sql
--
-- Выполнять один раз в новой пустой базе. Схема НЕ удаляет существующие данные.
-- Время в таблицах - минуты от открытия ПВЗ (0 = 09:00), DOUBLE PRECISION:
-- значения ядра Python сохраняются без округления, поэтому проверки
-- «начало >= приход» не ломаются из-за округления.
-- =====================================================================

BEGIN;

CREATE TYPE experiment_status AS ENUM ('running', 'completed', 'failed');
CREATE TYPE event_type        AS ENUM ('arrival', 'service_start', 'service_end');

-- ---------------------------------------------------------------------
-- Эксперимент: один запуск симуляции с конкретными параметрами
-- ---------------------------------------------------------------------
CREATE TABLE experiments (
    experiment_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scenario_name          VARCHAR(100)      NOT NULL,
    arrival_distribution VARCHAR(20) NOT NULL DEFAULT 'poisson' CHECK (arrival_distribution IN ('poisson', 'erlang')),
    arrival_erlang_k SMALLINT NOT NULL DEFAULT 3 CHECK (arrival_erlang_k BETWEEN 1 AND 30),
    -- Параметры обслуживания сохранены для чтения исторических запусков.
    service_distribution VARCHAR(20) NOT NULL DEFAULT 'exponential' CHECK (service_distribution IN ('exponential', 'erlang', 'weibull')),
    erlang_k SMALLINT NOT NULL DEFAULT 3 CHECK (erlang_k BETWEEN 1 AND 30),
    weibull_shape DOUBLE PRECISION NOT NULL DEFAULT 2 CHECK (weibull_shape BETWEEN 0.5 AND 10),
    -- Режим смены: скорость обслуживания зависит от времени дня.
    service_mode VARCHAR(20) NOT NULL DEFAULT 'standard' CHECK (service_mode IN ('standard', 'fatigue', 'lunch', 'warmup')),
    speed_percent SMALLINT NOT NULL DEFAULT 70 CHECK (speed_percent BETWEEN 30 AND 100),

    started_at             TIMESTAMPTZ       NOT NULL DEFAULT now(),
    arrival_rate_per_hour  NUMERIC(6,2)      NOT NULL CHECK (arrival_rate_per_hour BETWEEN 1 AND 200 AND arrival_rate_per_hour = trunc(arrival_rate_per_hour)),
    employees_count        SMALLINT          NOT NULL CHECK (employees_count       BETWEEN 1   AND 10),
    mean_service_min       NUMERIC(4,2)      NOT NULL CHECK (mean_service_min BETWEEN 0.5 AND 30 AND mean_service_min * 2 = trunc(mean_service_min * 2)),
    duration_hours         SMALLINT          NOT NULL CHECK (duration_hours        BETWEEN 1   AND 12),
    random_seed            BIGINT            NOT NULL,   -- генератор ядра выдаёт seed до 2^63-1, в INTEGER он не помещается
    compute_ms             INTEGER           CHECK (compute_ms >= 0),
    status                 experiment_status NOT NULL DEFAULT 'running'
);

-- ---------------------------------------------------------------------
-- Сотрудник: обслуживающее устройство эксперимента (номера с 1)
-- ---------------------------------------------------------------------
CREATE TABLE employees (
    employee_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    experiment_id  BIGINT   NOT NULL REFERENCES experiments (experiment_id) ON DELETE CASCADE,
    employee_no    SMALLINT NOT NULL CHECK (employee_no BETWEEN 1 AND 10),
    UNIQUE (experiment_id, employee_no),
    UNIQUE (experiment_id, employee_id)      -- нужен для составного внешнего ключа из clients
);

-- ---------------------------------------------------------------------
-- Клиент: виртуальный клиент. Ожидание = service_start_min - arrival_min,
-- обслуживание = service_end_min - service_start_min (в таблице не хранятся).
-- ---------------------------------------------------------------------
CREATE TABLE clients (
    client_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    experiment_id      BIGINT           NOT NULL REFERENCES experiments (experiment_id) ON DELETE CASCADE,
    client_no          INTEGER          NOT NULL CHECK (client_no >= 1),   -- нумерация по порядку прихода
    employee_id        BIGINT,                                             -- NULL, пока клиент не взят в обслуживание
    arrival_min        DOUBLE PRECISION NOT NULL CHECK (arrival_min >= 0),
    service_start_min  DOUBLE PRECISION,
    service_end_min    DOUBLE PRECISION,
    UNIQUE (experiment_id, client_no),
    UNIQUE (experiment_id, client_id),       -- нужен для составного внешнего ключа из events
    -- сотрудник обязан принадлежать тому же эксперименту, что и клиент
    FOREIGN KEY (experiment_id, employee_id) REFERENCES employees (experiment_id, employee_id),
    CHECK ((service_start_min IS NULL AND employee_id IS NULL)
        OR (service_start_min IS NOT NULL AND employee_id IS NOT NULL)),
    CHECK (service_start_min IS NULL OR service_start_min >= arrival_min),
    CHECK (service_end_min   IS NULL OR (service_start_min IS NOT NULL AND service_end_min > service_start_min))
);

-- ---------------------------------------------------------------------
-- Событие: журнал симуляции (приход, начало и конец обслуживания).
-- queue_len - число ожидающих ПОСЛЕ события. event_no задаёт строгий порядок
-- в журнале, в том числе для событий с одинаковым временем.
-- ---------------------------------------------------------------------
CREATE TABLE events (
    event_id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    experiment_id   BIGINT           NOT NULL,
    event_no        INTEGER          NOT NULL CHECK (event_no >= 1),
    client_id       BIGINT           NOT NULL,
    event_time_min  DOUBLE PRECISION NOT NULL CHECK (event_time_min >= 0),
    event_type      event_type       NOT NULL,
    queue_len       INTEGER          NOT NULL CHECK (queue_len >= 0),
    UNIQUE (experiment_id, event_no),
    UNIQUE (experiment_id, client_id, event_type),
    FOREIGN KEY (experiment_id) REFERENCES experiments (experiment_id) ON DELETE CASCADE,
    -- клиент обязан принадлежать тому же эксперименту, что и событие
    FOREIGN KEY (experiment_id, client_id) REFERENCES clients (experiment_id, client_id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------
-- Результат: итоговые показатели эксперимента (связь 1:1, ключ = внешний ключ).
-- Значения вычисляются SQL-аналитикой один раз: завершённый эксперимент неизменяем.
-- ---------------------------------------------------------------------
CREATE TABLE results (
    experiment_id      BIGINT PRIMARY KEY REFERENCES experiments (experiment_id) ON DELETE CASCADE,
    avg_wait_min       DOUBLE PRECISION NOT NULL CHECK (avg_wait_min    >= 0),
    avg_service_min    DOUBLE PRECISION NOT NULL CHECK (avg_service_min >= 0),
    avg_queue_len      DOUBLE PRECISION NOT NULL CHECK (avg_queue_len   >= 0),
    max_queue_len      INTEGER          NOT NULL CHECK (max_queue_len   >= 0),
    utilization        DOUBLE PRECISION NOT NULL CHECK (utilization BETWEEN 0 AND 1),
    idle_share         DOUBLE PRECISION NOT NULL CHECK (idle_share  BETWEEN 0 AND 1),
    served_count       INTEGER          NOT NULL CHECK (served_count >= 0),
    max_wait_min       DOUBLE PRECISION NOT NULL CHECK (max_wait_min >= 0),
    share_wait_over_10 DOUBLE PRECISION NOT NULL CHECK (share_wait_over_10 BETWEEN 0 AND 1),
    finished_at_min    DOUBLE PRECISION NOT NULL CHECK (finished_at_min >= 0)  -- T: конец обслуживания последнего клиента
);

-- ---------------------------------------------------------------------
-- Индексы. Первичные ключи и UNIQUE-ограничения индексируются автоматически:
--   (experiment_id, client_no) - клиенты эксперимента в порядке прихода
--     (нумерация по приходу, отдельный индекс по arrival_min не нужен);
--   (experiment_id, event_no)  - журнал эксперимента в порядке событий,
--     основной запрос аналитики и воспроизведения;
--   (experiment_id, employee_no) - сотрудники эксперимента.
-- Дополнительно только два индекса:
-- ---------------------------------------------------------------------
-- статистика по сотрудникам: GROUP BY employee_id внутри эксперимента
CREATE INDEX idx_clients_experiment_employee ON clients (experiment_id, employee_id);
-- страница «История экспериментов»: последние запуски сверху
CREATE INDEX idx_experiments_started_at ON experiments (started_at DESC);

-- Завершённый эксперимент и его дочерние записи защищены от правок
-- обычными SQL-командами. Владелец БД может управлять триггерами.
CREATE FUNCTION reject_completed_experiment_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'completed' THEN
        RAISE EXCEPTION 'Завершённый эксперимент нельзя изменить или удалить';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER experiments_immutable BEFORE UPDATE OR DELETE ON experiments
FOR EACH ROW EXECUTE FUNCTION reject_completed_experiment_change();

CREATE FUNCTION reject_completed_child_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' AND EXISTS (
        SELECT 1 FROM experiments WHERE experiment_id = OLD.experiment_id AND status = 'completed'
    ) THEN
        RAISE EXCEPTION 'Данные завершённого эксперимента нельзя изменить или удалить';
    END IF;
    IF TG_OP <> 'DELETE' AND EXISTS (
        SELECT 1 FROM experiments WHERE experiment_id = NEW.experiment_id AND status = 'completed'
    ) THEN
        RAISE EXCEPTION 'Данные завершённого эксперимента нельзя изменить';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER employees_immutable BEFORE INSERT OR UPDATE OR DELETE ON employees
FOR EACH ROW EXECUTE FUNCTION reject_completed_child_change();
CREATE TRIGGER clients_immutable BEFORE INSERT OR UPDATE OR DELETE ON clients
FOR EACH ROW EXECUTE FUNCTION reject_completed_child_change();
CREATE TRIGGER events_immutable BEFORE INSERT OR UPDATE OR DELETE ON events
FOR EACH ROW EXECUTE FUNCTION reject_completed_child_change();
CREATE TRIGGER results_immutable BEFORE INSERT OR UPDATE OR DELETE ON results
FOR EACH ROW EXECUTE FUNCTION reject_completed_child_change();

COMMIT;
