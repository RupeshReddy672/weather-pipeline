"""Settings for the weather pipeline: which cities, which weather variables, and where the API is."""
import os

from dotenv import load_dotenv

load_dotenv()  # reads the .env file (if there is one) into environment variables

DATABASE_URL = os.environ.get("DATABASE_URL")
API_URL = os.environ.get("OPEN_METEO_URL", "https://api.open-meteo.com/v1/forecast")

CITIES = [
    {"name": "Detroit",     "state": "MI", "latitude": 42.3314, "longitude": -83.0458},
    {"name": "Chicago",     "state": "IL", "latitude": 41.8781, "longitude": -87.6298},
    {"name": "New York",    "state": "NY", "latitude": 40.7128, "longitude": -74.0060},
    {"name": "Miami",       "state": "FL", "latitude": 25.7617, "longitude": -80.1918},
    {"name": "Los Angeles", "state": "CA", "latitude": 34.0522, "longitude": -118.2437},
    {"name": "Seattle",     "state": "WA", "latitude": 47.6062, "longitude": -122.3321},
]

# Open-Meteo variable name -> our column name in the database
DAILY_VARIABLES = {
    "temperature_2m_max": "temp_max_f",
    "temperature_2m_min": "temp_min_f",
    "precipitation_sum":  "precipitation_in",
    "snowfall_sum":       "snowfall_in",
    "wind_speed_10m_max": "wind_max_mph",
}