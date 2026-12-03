-- Режимы смены (скорость обслуживания зависит от времени дня) без изменения прежних экспериментов.
BEGIN;
SELECT pg_advisory_xact_lock(73629184);
ALTER TABLE experiments ADD COLUMN IF NOT EXISTS service_mode VARCHAR(20) NOT NULL DEFAULT 'standard' CHECK (service_mode IN ('standard', 'fatigue', 'lunch', 'warmup'));
ALTER TABLE experiments ADD COLUMN IF NOT EXISTS speed_percent SMALLINT NOT NULL DEFAULT 70 CHECK (speed_percent BETWEEN 30 AND 100);
COMMIT;
