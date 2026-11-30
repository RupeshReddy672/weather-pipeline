"""EXTRACT: download daily weather for one city from the Open-Meteo API."""
import logging
import time

import requests

from config import API_URL, DAILY_VARIABLES

log = logging.getLogger(__name__)


def fetch_city(city, past_days, retries=3):
    """Return the API's JSON response for one city, covering the last `past_days` days."""
    params = {
        "latitude": city["latitude"],
        "longitude": city["longitude"],
        "daily": ",".join(DAILY_VARIABLES),
        "past_days": past_days,
        "forecast_days": 1,           # today only; we keep only days that are complete
        "temperature_unit": "fahrenheit",
        "precipitation_unit": "inch",
        "wind_speed_unit": "mph",
        "timezone": "auto",
    }
    for attempt in range(1, retries + 1):
        try:
            response = requests.get(API_URL, params=params, timeout=30)
            response.raise_for_status()          # turns HTTP errors (like 500) into exceptions
            return response.json()
        except requests.RequestException as error:
            log.warning("%s: attempt %d of %d failed: %s", city["name"], attempt, retries, error)
            if attempt == retries:
                raise
            time.sleep(2 ** attempt)             # wait 2, then 4 seconds before retrying