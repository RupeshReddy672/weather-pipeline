"""Tests for the transform step. Run with:  pytest"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from transform import clean, to_dataframe  # noqa: E402

SAMPLE = {
    "daily": {
        "time": ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"],
        "temperature_2m_max": [35.2, None, 28.0, 40.1],
        "temperature_2m_min": [20.1, 18.0, 30.0, 25.3],
        "precipitation_sum": [0.10, 0.00, None, -0.01],
        "snowfall_sum": [1.2, 0.0, 0.0, 0.0],
        "wind_speed_10m_max": [12.3, 8.0, 15.1, 9.9],
    }
}


def test_to_dataframe_renames_columns():
    df = to_dataframe(SAMPLE, "Detroit")
    assert list(df.columns) == ["city", "date", "temp_max_f", "temp_min_f",
                                "precipitation_in", "snowfall_in", "wind_max_mph"]
    assert len(df) == 4
    assert (df["city"] == "Detroit").all()


def test_clean_removes_bad_rows():
    df = to_dataframe(SAMPLE, "Detroit")
    cleaned, removed = clean(df, today=date(2026, 1, 10))
    # Jan 2 has no high temperature; Jan 3 has a low above the high
    assert removed == 2
    assert list(cleaned["date"]) == [date(2026, 1, 1), date(2026, 1, 4)]


def test_clean_drops_today_and_fixes_negative_rain():
    df = to_dataframe(SAMPLE, "Detroit")
    cleaned, _ = clean(df, today=date(2026, 1, 4))
    assert date(2026, 1, 4) not in list(cleaned["date"])
    cleaned, _ = clean(df, today=date(2026, 1, 10))
    assert (cleaned["precipitation_in"] >= 0).all()