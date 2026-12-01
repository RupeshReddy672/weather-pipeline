"""QUALITY CHECKS: confirm the data in the database looks right after loading."""
from sqlalchemy import text

CHECKS = {
    "every city has data": """
        SELECT COUNT(*) FROM cities AS c
        WHERE NOT EXISTS (SELECT 1 FROM daily_weather AS w WHERE w.city_id = c.city_id)
    """,
    "data is fresh (newest day is at most 2 days old)": """
        SELECT COUNT(*) FROM cities AS c
        WHERE (SELECT MAX(date) FROM daily_weather AS w WHERE w.city_id = c.city_id)
              < CURRENT_DATE - 2
    """,
    "no gaps in the last 30 days": """
        SELECT COUNT(*) FROM (
            SELECT c.city_id, d::date AS day
            FROM cities AS c
            CROSS JOIN generate_series(CURRENT_DATE - 30, CURRENT_DATE - 2, INTERVAL '1 day') AS d
        ) AS expected
        LEFT JOIN daily_weather AS w ON w.city_id = expected.city_id AND w.date = expected.day
        WHERE w.date IS NULL
    """,
    "temperatures are realistic (-60 to 130 F)": """
        SELECT COUNT(*) FROM daily_weather
        WHERE temp_max_f NOT BETWEEN -60 AND 130 OR temp_min_f NOT BETWEEN -60 AND 130
    """,
    "precipitation is realistic (0 to 20 inches a day)": """
        SELECT COUNT(*) FROM daily_weather
        WHERE precipitation_in NOT BETWEEN 0 AND 20
    """,
}


def run_checks(engine):
    """Run every check. Each query counts problem rows, so 0 means the check passed."""
    results = {}
    with engine.connect() as conn:
        for name, sql in CHECKS.items():
            problems = conn.execute(text(sql)).scalar()
            results[name] = problems
    return results