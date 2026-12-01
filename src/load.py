"""LOAD: create the tables and write the clean data into PostgreSQL."""
from pathlib import Path

from sqlalchemy import create_engine, text

from config import DATABASE_URL

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def get_engine():
    """Create a SQLAlchemy engine from the DATABASE_URL setting."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not set. Add it to your .env file.")
    url = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url, pool_pre_ping=True)


def run_sql_file(engine, filename):
    """Run every statement in a .sql file (used for schema.sql and views.sql)."""
    sql = (SQL_DIR / filename).read_text()
    with engine.begin() as conn:
        conn.exec_driver_sql(sql)


def upsert_cities(engine, cities):
    """Insert the cities (or update them if they already exist) and return {name: city_id}."""
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO cities (name, state, latitude, longitude)
            VALUES (:name, :state, :latitude, :longitude)
            ON CONFLICT (name) DO UPDATE
            SET state = EXCLUDED.state,
                latitude = EXCLUDED.latitude,
                longitude = EXCLUDED.longitude;
        """), cities)
        rows = conn.execute(text("SELECT name, city_id FROM cities")).all()
    return {name: city_id for name, city_id in rows}


def upsert_weather(engine, df, city_ids):
    """Insert daily weather rows; if a (city, date) already exists, update it instead."""
    records = (df.assign(city_id=df["city"].map(city_ids))
                 .drop(columns="city")
                 .to_dict(orient="records"))
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO daily_weather
                (city_id, date, temp_max_f, temp_min_f, precipitation_in, snowfall_in, wind_max_mph)
            VALUES
                (:city_id, :date, :temp_max_f, :temp_min_f, :precipitation_in, :snowfall_in, :wind_max_mph)
            ON CONFLICT (city_id, date) DO UPDATE
            SET temp_max_f       = EXCLUDED.temp_max_f,
                temp_min_f       = EXCLUDED.temp_min_f,
                precipitation_in = EXCLUDED.precipitation_in,
                snowfall_in      = EXCLUDED.snowfall_in,
                wind_max_mph     = EXCLUDED.wind_max_mph,
                loaded_at        = now();
        """), records)
    return len(records)