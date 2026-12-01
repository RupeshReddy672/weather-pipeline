-- Analysis views. Each one is a saved query you can use like a table.

-- 1. The most recent 7 days for every city
CREATE OR REPLACE VIEW v_last_7_days AS
SELECT c.name AS city, w.date, w.temp_max_f, w.temp_min_f,
       w.precipitation_in, w.snowfall_in, w.wind_max_mph
FROM daily_weather AS w
JOIN cities AS c USING (city_id)
WHERE w.date > (SELECT MAX(date) FROM daily_weather) - 7;

-- 2. Monthly summary per city
CREATE OR REPLACE VIEW v_monthly_summary AS
SELECT c.name AS city,
       date_trunc('month', w.date)::date AS month,
       COUNT(*) AS days,
       ROUND(AVG(w.temp_max_f), 1) AS avg_high_f,
       ROUND(AVG(w.temp_min_f), 1) AS avg_low_f,
       ROUND(SUM(w.precipitation_in), 2) AS total_precip_in,
       ROUND(SUM(w.snowfall_in), 1) AS total_snow_in,
       COUNT(*) FILTER (WHERE w.precipitation_in >= 0.01) AS wet_days
FROM daily_weather AS w
JOIN cities AS c USING (city_id)
GROUP BY c.name, date_trunc('month', w.date)
ORDER BY city, month;

-- 3. Record high and low for each city, with the date it happened
CREATE OR REPLACE VIEW v_city_extremes AS
WITH ranked AS (
    SELECT c.name AS city, w.date, w.temp_max_f, w.temp_min_f,
           RANK() OVER (PARTITION BY c.name ORDER BY w.temp_max_f DESC) AS hot_rank,
           RANK() OVER (PARTITION BY c.name ORDER BY w.temp_min_f ASC)  AS cold_rank
    FROM daily_weather AS w
    JOIN cities AS c USING (city_id)
)
SELECT city,
       MAX(temp_max_f) FILTER (WHERE hot_rank = 1)  AS hottest_f,
       MIN(date)       FILTER (WHERE hot_rank = 1)  AS hottest_date,
       MIN(temp_min_f) FILTER (WHERE cold_rank = 1) AS coldest_f,
       MIN(date)       FILTER (WHERE cold_rank = 1) AS coldest_date
FROM ranked
GROUP BY city;

-- 4. Day-to-day temperature swings (biggest jumps in the daily high)
CREATE OR REPLACE VIEW v_temperature_swings AS
SELECT c.name AS city, w.date, w.temp_max_f,
       w.temp_max_f - LAG(w.temp_max_f) OVER (PARTITION BY w.city_id ORDER BY w.date) AS change_from_prev_day
FROM daily_weather AS w
JOIN cities AS c USING (city_id);

-- 5. Data freshness: how up to date each city is
CREATE OR REPLACE VIEW v_freshness AS
SELECT c.name AS city,
       COUNT(w.date) AS days_stored,
       MIN(w.date) AS first_date,
       MAX(w.date) AS last_date,
       CURRENT_DATE - MAX(w.date) AS days_behind,
       MAX(w.loaded_at) AS last_loaded_at
FROM cities AS c
LEFT JOIN daily_weather AS w USING (city_id)
GROUP BY c.name;