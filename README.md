# Automated Weather Data Pipeline into PostgreSQL

![Daily weather pipeline](https://github.com/RupeshReddy672/weather-pipeline/actions/workflows/daily_pipeline.yml/badge.svg)

A daily **ETL pipeline** that pulls weather for 6 US cities from the free Open-Meteo API, cleans it with pandas, and loads it into PostgreSQL with **idempotent upserts**. After every load it runs **5 data-quality checks**. Every run is recorded in a run-history table. The pipeline runs on its own every morning on **GitHub Actions** and writes to a free cloud PostgreSQL database on **Neon**.

| | |
|---|---|
| **Cities** | Detroit, Chicago, New York, Miami, Los Angeles, Seattle |
| **Data** | Daily high and low temperature, precipitation, snowfall, max wind speed |
| **Schedule** | Every day at 11:17 UTC (about 6 am in Detroit) |
| **Stack** | Python 3.12, requests, pandas, SQLAlchemy 2, psycopg 3, PostgreSQL 16, pytest, GitHub Actions, Neon |
| **History loaded** | 92-day backfill on day one, plus one new day per city every day after |

---

## Table of contents

1. [Why I built this](#why-i-built-this)
2. [Architecture](#architecture)
3. [Database design](#database-design)
4. [How each stage works](#how-each-stage-works)
5. [Design decisions](#design-decisions)
6. [Data quality](#data-quality)
7. [Failure handling (tested)](#failure-handling-tested)
8. [Analysis views and findings](#analysis-views-and-findings)
9. [Project structure](#project-structure)
10. [How to run it](#how-to-run-it)
11. [Testing](#testing)
12. [Limitations and next steps](#limitations-and-next-steps)
13. [What I learned](#what-i-learned)
14. [Data credit and license](#data-credit-and-license)

---

## Why I built this

My earlier projects analyzed datasets that someone else had already collected. In real data jobs, someone has to build the system that collects the data **reliably, every day, without a human**, and that someone is often the analyst or data scientist.

This project answers three questions that come up in data interviews, using my own code:

- **"How would you get this data in every day?"** A scheduled ETL job (extract, transform, load) on GitHub Actions.
- **"What happens if the job runs twice?"** Nothing bad. The load is an upsert keyed on `(city_id, date)`, so re-runs update rows instead of duplicating them. I tested this.
- **"How do you know the data is correct?"** Three layers: cleaning rules in pandas, constraints in the database, and quality checks after every load.

---

## Architecture

```
  Open-Meteo API  ──►  extract.py  ──►  transform.py  ──►  load.py  ──►  PostgreSQL (Neon)
   (JSON, free)        requests,        pandas,            upserts,       cities
                       3 retries        5 cleaning         SQLAlchemy     daily_weather
                       with backoff     rules              transactions   pipeline_runs
                                                                          5 views
                                                              │
                                                              ▼
                                                          quality.py  ──►  PASS / FAIL
                                                          5 checks         logged per run

  pipeline.py runs the stages in order, logs every step and records each run.
  GitHub Actions runs pipeline.py every day at 11:17 UTC. Tests run first.
```

**One daily run, step by step:**

1. GitHub Actions starts a fresh Ubuntu machine, installs the dependencies and runs the unit tests. If a test fails, the pipeline never touches the database.
2. `pipeline.py` creates any missing tables and views (safe to repeat) and opens a run record with status `running`.
3. **Extract:** for each city, ask the API for the last 7 days plus today.
4. **Transform:** combine the 6 responses into one table and apply the cleaning rules. Today is always dropped, because the day is not over.
5. **Load:** upsert the cities, then upsert the weather rows, in one transaction.
6. **Check:** run the 5 quality checks.
7. Close the run record as `success`, `failed_checks` or `error`, and exit with code 0 or 1 so GitHub Actions knows the result.
8. Upload `pipeline.log` as a downloadable file on the run page.

![Actions history](images/actions_history.png)

---

## Database design

![Schema diagram](images/schema.png)

```
  cities                      daily_weather                  pipeline_runs
  ──────                      ─────────────                  ─────────────
  city_id   PK  ◄──────────── city_id   PK, FK               run_id          PK
  name      UNIQUE            date      PK                   started_at
  state                       temp_max_f                     finished_at
  latitude                    temp_min_f                     status
  longitude                   precipitation_in               rows_extracted
                              snowfall_in                    rows_loaded
                              wind_max_mph                   message
                              loaded_at
```

| Table | Grain | Purpose |
|---|---|---|
| `cities` | one row per city | Facts that never change day to day: name, state, coordinates. Stored once instead of on every weather row (normalization). |
| `daily_weather` | one row per city per day | The table that grows: 6 rows a day, about 2,190 a year. |
| `pipeline_runs` | one row per pipeline run | About the pipeline, not the weather. Answers "Did last night's job work?" with a query. |

**Key constraints** (full DDL in [`sql/schema.sql`](sql/schema.sql)):

| Constraint | What it guarantees |
|---|---|
| `PRIMARY KEY (city_id, date)` | Exactly one row per city per day. This is what makes the upsert possible. |
| `REFERENCES cities(city_id)` | No weather can be stored for a city that does not exist. |
| `CHECK (temp_min_f <= temp_max_f)` | A day's low can never be above its high. |
| `CHECK (precipitation_in >= 0 AND snowfall_in >= 0)` | No negative rain or snow. |
| `NOT NULL` on temperatures | A weather row without temperature is refused. |
| `name UNIQUE` on cities | Lets cities be upserted by name. |
| Index on `daily_weather(date)` | Keeps date-range queries fast as the table grows. The primary key index starts with `city_id`, so it does not help a date-only filter. |

Temperatures and rain use `NUMERIC`, not `FLOAT`. `NUMERIC` stores decimals exactly, so monthly rain totals add up to the cent of an inch with no floating-point drift.

---

## How each stage works

### Extract ([`src/extract.py`](src/extract.py))

- Calls `https://api.open-meteo.com/v1/forecast` once per city with `past_days=7` (92 for a backfill) and `forecast_days=1`.
- Requests US units (°F, inches, mph) and `timezone=auto`, so each "day" runs from local midnight to midnight in that city.
- Uses `timeout=30` so a hung connection cannot freeze the job, and `raise_for_status()` so HTTP errors become exceptions instead of bad JSON.
- **Retries up to 3 times** with exponential backoff (waits 2 seconds, then 4) before giving up.

### Transform ([`src/transform.py`](src/transform.py))

Turns the API's column-shaped JSON into a DataFrame, renames the columns to unit-labeled names (`temp_max_f`, `precipitation_in`, ...), adds the city name, and applies 5 rules:

| # | Rule | Drop or repair | Reason |
|---|---|---|---|
| 1 | Remove today | drop | Today is incomplete; its "high so far" is not the day's high |
| 2 | Remove days missing a temperature | drop | A weather row without temperature is not useful |
| 3 | Remove days where low > high | drop | Physically impossible, so the row is corrupt |
| 4 | Missing or negative rain/snow becomes 0 | repair | Missing precipitation almost always means none fell; tiny negatives are rounding artifacts |
| 5 | Remove duplicate (city, date) rows | drop | Matches the primary key |

`clean()` takes `today` as a parameter instead of calling `date.today()` inside, so tests can pretend any date is today. It also returns how many rows it removed, which is logged. A sudden jump in that number is an early warning that the API changed.

### Load ([`src/load.py`](src/load.py))

```sql
INSERT INTO daily_weather (city_id, date, temp_max_f, ...)
VALUES (:city_id, :date, :temp_max_f, ...)
ON CONFLICT (city_id, date) DO UPDATE
SET temp_max_f = EXCLUDED.temp_max_f,
    ...
    loaded_at  = now();
```

- **Upsert:** new days are inserted; days already stored are updated with the latest values.
- **One transaction per load** (`engine.begin()`): if any row fails, the whole load is rolled back. The table is never left half loaded.
- **Bound parameters** (`:city_id`), never string formatting, which prevents SQL injection and handles dates, decimals and `None` correctly.
- `pool_pre_ping=True` tests each connection before use, because Neon closes idle connections when it scales to zero.

### Quality checks ([`src/quality.py`](src/quality.py))

Five SQL queries that each **count problem rows**; 0 means pass. See [Data quality](#data-quality).

### Orchestration ([`src/pipeline.py`](src/pipeline.py))

Runs the stages in order, logs to both the console and `logs/pipeline.log`, writes the run record, and returns an exit code:

| Outcome | `pipeline_runs.status` | Exit code | GitHub Actions |
|---|---|---|---|
| Loaded and all checks passed | `success` | 0 | green check |
| Loaded, but a quality check failed | `failed_checks` | 1 | red X and email |
| Crashed (API down, database error) | `error` (with the error message) | 1 | red X and email |

---

## Design decisions

**Idempotent loads (upsert instead of insert).** Pipelines *will* run more than once: schedulers retry, people click "Run" to test, and backfills overlap daily runs. With an upsert keyed on `(city_id, date)`, running the pipeline twice gives the same result as running it once. It also makes recovery simple: the fix for almost any data problem is to run the pipeline again.

**A 7-day window instead of loading only yesterday.** Each day is reloaded on 7 consecutive runs. This (1) fills any day missed by a failed run, as long as the gap is under a week, and (2) picks up late corrections when the provider revises recent values. The upsert makes the overlap free of duplicates.

**A 92-day backfill.** 92 days is the maximum `past_days` the forecast endpoint allows. It gives the database meaningful history on day one.

**Never store today.** The API returns today's partial values. Storing them would record an afternoon high as the day's high.

**Freshness threshold of 2 days, not 1.** The job runs at 11:17 UTC, which is early morning across all 6 cities. A 1-day buffer avoids false alarms from time-zone edges or a delayed scheduled run.

**Why 11:17 UTC.** At that time every city is early in the same calendar date, so "yesterday" is complete everywhere and the runner's UTC date matches each city's local date. Minute 17 instead of 00 avoids the busiest minute on GitHub's shared runners, when scheduled runs are most often delayed.

**Normalized cities table.** City facts are stored once and referenced by id, so a correction touches one row and a foreign key prevents orphan weather rows.

**Three layers of validation.** pandas rules stop bad rows before loading, database constraints refuse anything that slips through, and quality checks look at the whole table after loading (gaps and freshness, which no single row can show).

**Schema created by the pipeline itself.** `schema.sql` (`IF NOT EXISTS`) and `views.sql` (`CREATE OR REPLACE`) run at the start of every run. A brand-new empty database, like the first Neon connection, sets itself up on the first run.

**Run record opened before the work starts.** If the machine dies mid-run, a row stuck at `running` shows that something went wrong.

**Secrets outside the code.** The connection string lives in `.env` locally (git-ignored, with a committed `.env.example` template) and in an encrypted repository secret on GitHub. Switching from local PostgreSQL to Neon required no code changes.

---

## Data quality

| Check | How it works | What it catches |
|---|---|---|
| Every city has data | `NOT EXISTS` finds cities with no weather rows | A city whose load failed silently |
| Data is fresh | Each city's newest date must be within 2 days of today | The schedule stopped, or one city stopped updating |
| No gaps in the last 30 days | `generate_series` builds every expected (city, day) pair, `LEFT JOIN`s the real rows, and counts the missing ones | Holes in the middle of the data |
| Temperatures realistic | Values must be between -60 and 130 °F | Unit mix-ups (for example Kelvin) and corrupt values |
| Precipitation realistic | Values must be between 0 and 20 inches a day | Millimeters stored as inches |

The gap check uses a general pattern: **build the list of rows that should exist, then left join the rows that do**. The same pattern finds missing sales days, missing sensor hours, or employees with no timesheet.

**Known blind spot:** every check counts *bad* rows, so a completely empty database passes all 5. I confirmed this on a fresh database. See [Limitations](#limitations-and-next-steps) for the fix.

---

## Failure handling (tested)

I broke the pipeline on purpose to confirm it reacts correctly.

| Test | How I caused it | What happened | Result |
|---|---|---|---|
| **API down** | Pointed `OPEN_METEO_URL` at a port with nothing listening | 3 attempts, 2 s then 4 s apart, then the run was recorded as `error` with the message; exit code 1 | Retries and failure recording work |
| **Missing days** | Deleted 6 days of Miami data from 15 to 20 days ago | Gap check: `FAIL (6)`; run marked `failed_checks`; exit code 1. The 7-day daily window correctly did not hide the old gap | Silent data loss is detected |
| **Recovery** | Ran `--backfill` | Gap check PASS, back to 552 rows, no duplicates | The fix is "run it again" |
| **Wrong password / no `DATABASE_URL`** | Bad URL in `.env`, then no `.env` | Clear errors (`password authentication failed`, `DATABASE_URL is not set`); exit code 1 | Fails loudly, not silently |
| **Bad row** | Inserted a low of 40 °F with a high of 30 °F | `violates check constraint "daily_weather_check"` | The database refuses invalid data |
| **Plain INSERT instead of upsert** | Removed `ON CONFLICT` and re-ran | `duplicate key value violates unique constraint`; the transaction rolled back, so the row count did not change | Shows exactly what the upsert prevents |

**Idempotency proof:** a 92-day backfill loaded 552 rows (6 cities × 92 days). An immediate daily run sent 42 rows (6 × 7) and the count stayed at **552**. The `loaded_at` timestamps showed 510 rows from the first run and 42 refreshed by the second.

Run history after these tests:

```
 run_id |    status     | rows_loaded |                           message
--------+---------------+-------------+--------------------------------------------------------------
      1 | success       |         552 | all checks passed
      2 | success       |          42 | all checks passed
      3 | error         |             | HTTPConnectionPool(host='127.0.0.1', port=9999): Max retries
      4 | failed_checks |          42 | no gaps in the last 30 days
      5 | success       |         552 | all checks passed
```

![Pipeline runs](images/pipeline_runs.png)

**A limit I found:** a failure to *connect to the database* cannot be recorded in `pipeline_runs`, because the log lives in that database. That case is covered by the exit code (GitHub Actions emails me) and by the uploaded log file.

---

## Analysis views and findings

Five views sit on top of the raw tables ([`sql/views.sql`](sql/views.sql)):

| View | Answers | SQL techniques |
|---|---|---|
| `v_last_7_days` | What was the weather this week in each city? | Join, subquery for the newest date |
| `v_monthly_summary` | Average high and low, total rain and snow, and wet days per city per month | `date_trunc`, `GROUP BY`, `COUNT(*) FILTER (WHERE ...)` |
| `v_city_extremes` | Each city's record high and low, and the date of each | CTE, `RANK() OVER (PARTITION BY ...)`, `FILTER` |
| `v_temperature_swings` | Day-over-day change in each city's daily high | `LAG() OVER (PARTITION BY ... ORDER BY ...)` |
| `v_freshness` | How up to date each city is (monitoring, not analysis) | `LEFT JOIN`, date arithmetic |

A "wet day" is a day with at least 0.01 inches of precipitation, the standard threshold in US weather reporting.

### Findings

> Data period: **YYYY-MM-DD to YYYY-MM-DD** (N days per city). Replace the bracketed placeholders with results from your own database. The query for each finding is shown so the numbers can be reproduced.

**1. Wettest city in October.** [City] had the most wet days in October ([N] days, [X.XX] inches in total), and [City] had the fewest ([N]).

```sql
SELECT city, wet_days, total_precip_in
FROM v_monthly_summary
WHERE month = '2026-10-01'
ORDER BY wet_days DESC;
```

**2. Widest temperature range.** [City] had the widest gap between its record high ([NN] °F on [date]) and record low ([NN] °F on [date]): [NN] °F. [City] had the narrowest ([NN] °F).

```sql
SELECT city, hottest_f, hottest_date, coldest_f, coldest_date,
       hottest_f - coldest_f AS range_f
FROM v_city_extremes
ORDER BY range_f DESC;
```

**3. Biggest one-day temperature drops.** The 5 largest day-over-day drops in the daily high were [list them]. [Most / all] were in [cities], consistent with cold fronts crossing the Great Lakes region.

```sql
SELECT city, date, change_from_prev_day
FROM v_temperature_swings
WHERE change_from_prev_day IS NOT NULL
ORDER BY change_from_prev_day ASC
LIMIT 5;
```

**4. Detroit's first snow.** Detroit recorded [N.N] inches of snow in [month], [first on DATE / none yet this season].

```sql
SELECT month, total_snow_in, avg_high_f, avg_low_f
FROM v_monthly_summary
WHERE city = 'Detroit'
ORDER BY month;
```

![Monthly summary](images/monthly_summary.png)

---

## Project structure

```
weather-pipeline/
├── .github/
│   └── workflows/
│       └── daily_pipeline.yml   # schedule: tests, then the pipeline, then upload the log
├── sql/
│   ├── schema.sql               # tables, keys, constraints, index
│   └── views.sql                # 5 analysis and monitoring views
├── src/
│   ├── config.py                # cities, API variables, settings from .env
│   ├── extract.py               # API calls with retries
│   ├── transform.py             # pandas cleaning rules
│   ├── load.py                  # engine, SQL files, upserts
│   ├── quality.py               # 5 data-quality checks
│   └── pipeline.py              # runs everything; logging, run record, exit codes
├── tests/
│   └── test_transform.py        # unit tests for the cleaning rules
├── images/                      # schema diagram and screenshots
├── .env.example                 # template for DATABASE_URL (the real .env is git-ignored)
├── .gitignore
├── requirements.txt
└── README.md
```

---

## How to run it

### 1. Prerequisites

- Python 3.11 or newer
- PostgreSQL 16 or 17 running locally, **or** a free [Neon](https://neon.tech) database

### 2. Set up

```bash
git clone https://github.com/RupeshReddy672/weather-pipeline.git
cd weather-pipeline

python -m venv .venv
# Windows:   .venv\Scripts\activate
# Mac/Linux: source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Create the database and configure the connection

Local PostgreSQL:

```sql
CREATE DATABASE weather;
```

Copy `.env.example` to `.env` and put in your own connection string:

```
# Local, with a password
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/weather

# Local Mac install with no password (use your Mac username)
DATABASE_URL=postgresql://yourusername@localhost:5432/weather

# Neon (copied from the Neon dashboard)
DATABASE_URL=postgresql://user:password@ep-xxxx.us-east-2.aws.neon.tech/neondb?sslmode=require
```

If the password contains `@`, `#`, `/` or `:`, URL-encode it (for example `@` becomes `%40`).

### 4. Run

```bash
# First run: load the last 92 days (creates the tables and views automatically)
python src/pipeline.py --backfill

# Daily run: load the last 7 days
python src/pipeline.py
```

Expected first-run summary: `558` rows extracted, `6` removed (today, one per city), `552` loaded, all 5 checks `PASS`, status `success`.

### 5. Look at the data

```sql
SELECT * FROM v_freshness ORDER BY city;
SELECT * FROM v_monthly_summary WHERE city = 'Detroit';
SELECT run_id, status, rows_loaded, message FROM pipeline_runs ORDER BY run_id DESC;
```

You can also run only the quality checks against the current database:

```bash
python -c "import sys; sys.path.insert(0, 'src'); from load import get_engine; from quality import run_checks; print(run_checks(get_engine()))"
```

### 6. Schedule it (GitHub Actions)

1. Push the repository to GitHub.
2. Go to **Settings → Secrets and variables → Actions → New repository secret**. Name it `DATABASE_URL` and paste the Neon connection string as the value.
3. The workflow in `.github/workflows/daily_pipeline.yml` runs every day at 11:17 UTC. To run it now, open the **Actions** tab, then **Daily weather pipeline**, then **Run workflow**.

Notes: scheduled runs can start a few minutes late, and GitHub disables schedules in public repositories after 60 days without any repository activity. A new commit or re-enabling the workflow in the Actions tab restarts it.

---

## Testing

```bash
pytest -q
```

```
...                                                                      [100%]
3 passed
```

| Test | What it proves |
|---|---|
| `test_to_dataframe_renames_columns` | API columns are renamed to our names, and the city is added |
| `test_clean_removes_bad_rows` | Days with a missing high or with low > high are dropped (2 of 4 sample rows) |
| `test_clean_drops_today_and_fixes_negative_rain` | Today is never kept; negative rain becomes 0 |

The sample data plants one problem per row, so each rule is tested on purpose. I also confirmed each test can fail: changing rule 1 from `<` to `<=` makes the third test fail. On GitHub Actions the tests run **before** the pipeline, so a broken cleaning rule never reaches the database.

---

## Limitations and next steps

**Limitations**

- **Empty database passes every check.** The checks count bad rows, so zero rows means zero problems. Planned fix: a sixth check that fails when `cities` or the last day's `daily_weather` rows are empty.
- **Database-unreachable runs are not in `pipeline_runs`**, because the log lives in the database. They are visible only through the exit code, the GitHub email and the log artifact.
- **Gaps older than 7 days are not repaired automatically**; they are detected and need a `--backfill`.
- **Only 92 days of history** are available from the forecast endpoint.
- **Row-by-row upserts** are fine at 42 rows a day but would be slow for large backfills.
- **Grid-point weather:** each city is one model grid point near downtown, not an official weather-station record.

**Next steps**

- Add the empty-table check described above.
- Backfill years of history from Open-Meteo's historical archive endpoint, in monthly chunks.
- Bulk-load through a temporary table with `COPY`, then one `INSERT ... SELECT ... ON CONFLICT`.
- Add a pytest test that runs the upsert twice against a temporary database and asserts the row count is unchanged.
- Add a Slack or email alert step with `if: failure()`.
- Build a dashboard on the views (Metabase or Streamlit).
- Rebuild the views as dbt models with tests.

---

## What I learned

- Designing a schema myself, and using keys and constraints as a last line of defense, not just as documentation.
- Why **idempotency** matters, and how `INSERT ... ON CONFLICT DO UPDATE` provides it.
- **Transactions** (all-or-nothing loads), **bound parameters** (no SQL injection) and connection pooling with SQLAlchemy.
- Writing pipeline code as testable Python modules instead of a notebook, with unit tests that run before every deployment.
- Separating **"the code crashed"** (`error`) from **"the data looks wrong"** (`failed_checks`), and why exit codes matter to schedulers.
- Detecting missing data with `generate_series` and a `LEFT JOIN`.
- Window functions (`RANK`, `LAG`), `FILTER`, CTEs and views in PostgreSQL.
- Keeping secrets out of Git, and moving from a local database to a cloud database with zero code changes.
- Testing failure paths on purpose instead of assuming they work.

---

## Data credit and license

Weather data by [Open-Meteo.com](https://open-meteo.com/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Open-Meteo's free API is for non-commercial use.

The code in this repository is available under the MIT License.

---

**Author:** Rupesh Reddy Loka · [LinkedIn](https://www.linkedin.com/in/rupesh-reddy-loka/) · [GitHub](https://github.com/RupeshReddy672)
