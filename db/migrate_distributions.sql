-- Добавление параметров распределений без изменения прежних экспериментов.
BEGIN;
SELECT pg_advisory_xact_lock(73629184);
ALTER TABLE experiments ADD COLUMN IF NOT EXISTS service_distribution VARCHAR(20) NOT NULL DEFAULT 'exponential' CHECK (service_distribution IN ('exponential', 'erlang', 'weibull'));
ALTER TABLE experiments ADD COLUMN IF NOT EXISTS erlang_k SMALLINT NOT NULL DEFAULT 3 CHECK (erlang_k BETWEEN 1 AND 30);
ALTER TABLE experiments ADD COLUMN IF NOT EXISTS weibull_shape DOUBLE PRECISION NOT NULL DEFAULT 2 CHECK (weibull_shape BETWEEN 0.5 AND 10);
ALTER TABLE experiments ADD COLUMN IF NOT EXISTS arrival_distribution VARCHAR(20) NOT NULL DEFAULT 'poisson' CHECK (arrival_distribution IN ('poisson', 'erlang'));
ALTER TABLE experiments ADD COLUMN IF NOT EXISTS arrival_erlang_k SMALLINT NOT NULL DEFAULT 3 CHECK (arrival_erlang_k BETWEEN 1 AND 30);
COMMIT;
