-- Tables for the weather pipeline. Safe to run many times (IF NOT EXISTS).

CREATE TABLE IF NOT EXISTS cities (
    city_id    SERIAL PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    state      CHAR(2) NOT NULL,
    latitude   NUMERIC(8, 4) NOT NULL,
    longitude  NUMERIC(8, 4) NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_weather (
    city_id           INTEGER NOT NULL REFERENCES cities(city_id),
    date              DATE    NOT NULL,
    temp_max_f        NUMERIC(5, 1) NOT NULL,
    temp_min_f        NUMERIC(5, 1) NOT NULL,
    precipitation_in  NUMERIC(6, 2) NOT NULL DEFAULT 0,
    snowfall_in       NUMERIC(6, 2) NOT NULL DEFAULT 0,
    wind_max_mph      NUMERIC(5, 1),
    loaded_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (city_id, date),
    CHECK (temp_min_f <= temp_max_f),
    CHECK (precipitation_in >= 0 AND snowfall_in >= 0)
);

CREATE INDEX IF NOT EXISTS idx_daily_weather_date ON daily_weather (date);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id          SERIAL PRIMARY KEY,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    status          TEXT NOT NULL DEFAULT 'running',
    rows_extracted  INTEGER,
    rows_loaded     INTEGER,
    message         TEXT
);