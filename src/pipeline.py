"""Run the whole pipeline: extract -> transform -> load -> quality checks.

Usage:
    python src/pipeline.py              # daily run: the last 7 days
    python src/pipeline.py --backfill   # first run: the last 92 days
"""
import argparse
import logging
import sys
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from config import CITIES
from extract import fetch_city
from load import get_engine, run_sql_file, upsert_cities, upsert_weather
from quality import run_checks
from transform import clean, to_dataframe

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler(LOG_DIR / "pipeline.log")],
)
log = logging.getLogger("pipeline")


def main():
    parser = argparse.ArgumentParser(description="Load daily weather into PostgreSQL.")
    parser.add_argument("--backfill", action="store_true", help="load the last 92 days instead of 7")
    args = parser.parse_args()
    past_days = 92 if args.backfill else 7

    engine = get_engine()
    run_sql_file(engine, "schema.sql")
    run_sql_file(engine, "views.sql")

    with engine.begin() as conn:
        run_id = conn.execute(text("INSERT INTO pipeline_runs DEFAULT VALUES RETURNING run_id")).scalar()
    log.info("Run %d started (past_days=%d)", run_id, past_days)

    try:
        # EXTRACT
        frames = []
        for city in CITIES:
            payload = fetch_city(city, past_days)
            frames.append(to_dataframe(payload, city["name"]))
            log.info("Extracted %-12s %d days", city["name"], len(payload["daily"]["time"]))
        raw = pd.concat(frames, ignore_index=True)

        # TRANSFORM
        weather, removed = clean(raw, today=date.today())
        log.info("Transformed: %d rows kept, %d removed", len(weather), removed)

        # LOAD
        city_ids = upsert_cities(engine, CITIES)
        loaded = upsert_weather(engine, weather, city_ids)
        log.info("Loaded %d rows", loaded)

        # QUALITY CHECKS
        results = run_checks(engine)
        failed = [name for name, problems in results.items() if problems > 0]
        for name, problems in results.items():
            log.info("Check %-50s %s", name, "PASS" if problems == 0 else f"FAIL ({problems})")

        status = "failed_checks" if failed else "success"
        message = "; ".join(failed) if failed else "all checks passed"
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE pipeline_runs
                SET finished_at = now(), status = :status, rows_extracted = :extracted,
                    rows_loaded = :loaded, message = :message
                WHERE run_id = :run_id
            """), {"status": status, "extracted": len(raw), "loaded": loaded,
                   "message": message, "run_id": run_id})
        log.info("Run %d finished: %s", run_id, status)
        return 1 if failed else 0

    except Exception as error:
        log.exception("Run %d crashed", run_id)
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE pipeline_runs SET finished_at = now(), status = 'error', message = :message
                WHERE run_id = :run_id
            """), {"message": str(error)[:500], "run_id": run_id})
        return 1


if __name__ == "__main__":
    sys.exit(main())