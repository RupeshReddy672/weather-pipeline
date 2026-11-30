"""TRANSFORM: turn the API's JSON into a clean, validated table."""
import pandas as pd

from config import DAILY_VARIABLES


def to_dataframe(payload, city_name):
    """Convert one city's API response into a DataFrame with one row per day."""
    daily = payload["daily"]
    df = pd.DataFrame(daily).rename(columns={"time": "date", **DAILY_VARIABLES})
    df["date"] = pd.to_datetime(df["date"]).dt.date
    df.insert(0, "city", city_name)
    return df


def clean(df, today):
    """Keep only complete, valid days and report what was removed."""
    before = len(df)
    df = df[df["date"] < today]                                   # today isn't over yet
    df = df.dropna(subset=["temp_max_f", "temp_min_f"])           # no temperature, no row
    df = df[df["temp_min_f"] <= df["temp_max_f"]]                 # impossible otherwise
    for col in ["precipitation_in", "snowfall_in"]:
        df[col] = df[col].fillna(0).clip(lower=0)                 # missing rain means none recorded
    df = df.drop_duplicates(subset=["city", "date"])
    removed = before - len(df)
    return df.reset_index(drop=True), removed