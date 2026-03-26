"""
Weather Dashboard Backend
Fetches weather data from Open-Meteo (free, no API key required)
and caches it for the frontend.
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Optional

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Weather Dashboard API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory cache keyed by "lat,lon"
weather_cache: dict[str, dict] = {}
last_updated: Optional[datetime] = None

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

_LOCATIONS_JSON = os.getenv("LOCATIONS_JSON", "")
if _LOCATIONS_JSON:
    try:
        DEFAULT_LOCATIONS = json.loads(_LOCATIONS_JSON)
        logger.info("Loaded %d locations from LOCATIONS_JSON", len(DEFAULT_LOCATIONS))
    except Exception as e:
        logger.warning("Failed to parse LOCATIONS_JSON: %s — using built-in defaults", e)
        DEFAULT_LOCATIONS = []
else:
    DEFAULT_LOCATIONS = []

if not DEFAULT_LOCATIONS:
    DEFAULT_LOCATIONS = [
        {"name": "New York",   "lat": 40.7128,  "lon": -74.0060},
        {"name": "London",     "lat": 51.5074,  "lon": -0.1278},
        {"name": "Tokyo",      "lat": 35.6762,  "lon": 139.6503},
        {"name": "Sydney",     "lat": -33.8688, "lon": 151.2093},
        {"name": "Paris",      "lat": 48.8566,  "lon": 2.3522},
        {"name": "São Paulo",  "lat": -23.5505, "lon": -46.6333},
    ]


class LocationRequest(BaseModel):
    locations: list[dict]


async def fetch_weather(lat: float, lon: float) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": [
            "temperature_2m",
            "apparent_temperature",
            "relative_humidity_2m",
            "precipitation",
            "wind_speed_10m",
            "weather_code",
            "uv_index",
        ],
        "hourly": [
            "temperature_2m",
            "precipitation_probability",
        ],
        "daily": [
            "temperature_2m_max",
            "temperature_2m_min",
            "uv_index_max",
            "precipitation_probability_max",
        ],
        "forecast_days": 1,
        "timezone": "auto",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(OPEN_METEO_URL, params=params)
        resp.raise_for_status()
        return resp.json()


def wmo_description(code: int) -> str:
    mapping = {
        0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
        45: "Fog", 48: "Icing fog",
        51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
        61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
        71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
        80: "Slight showers", 81: "Moderate showers", 82: "Violent showers",
        95: "Thunderstorm", 96: "Thunderstorm w/ hail", 99: "Thunderstorm w/ heavy hail",
    }
    return mapping.get(code, f"Code {code}")


def parse_location(loc: dict, result: dict) -> dict:
    c       = result["current"]
    hourly  = result.get("hourly", {})
    daily   = result.get("daily", {})
    tz      = result.get("timezone", "UTC")

    return {
        "name":                     loc["name"],
        "lat":                      loc["lat"],
        "lon":                      loc["lon"],
        "timezone":                 tz,
        # current
        "temperature":              c.get("temperature_2m"),
        "feels_like":               c.get("apparent_temperature"),
        "humidity":                 c.get("relative_humidity_2m"),
        "precipitation":            c.get("precipitation"),
        "wind_speed":               c.get("wind_speed_10m"),
        "uv_index":                 c.get("uv_index"),
        "weather_code":             c.get("weather_code", 0),
        "condition":                wmo_description(c.get("weather_code", 0)),
        # daily
        "temp_max":                 (daily.get("temperature_2m_max") or [None])[0],
        "temp_min":                 (daily.get("temperature_2m_min") or [None])[0],
        "uv_index_max":             (daily.get("uv_index_max") or [None])[0],
        "precip_probability_max":   (daily.get("precipitation_probability_max") or [None])[0],
        # hourly arrays (24 values)
        "hourly_temps":             (hourly.get("temperature_2m") or [])[:24],
        "hourly_precip_prob":       (hourly.get("precipitation_probability") or [])[:24],
        "hourly_times":             (hourly.get("time") or [])[:24],
        "fetched_at":               datetime.now(timezone.utc).isoformat(),
    }


async def refresh_all(locations: list[dict]):
    global last_updated
    logger.info("Refreshing weather data for %d locations", len(locations))
    tasks = [fetch_weather(loc["lat"], loc["lon"]) for loc in locations]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for loc, result in zip(locations, results):
        key = f"{loc['lat']},{loc['lon']}"
        if isinstance(result, Exception):
            logger.error("Failed to fetch %s: %s", loc["name"], result)
            continue
        weather_cache[key] = parse_location(loc, result)
    last_updated = datetime.now(timezone.utc)
    logger.info("Weather cache updated at %s", last_updated)


scheduler = AsyncIOScheduler()


@app.on_event("startup")
async def startup():
    await refresh_all(DEFAULT_LOCATIONS)
    scheduler.add_job(
        refresh_all,
        "interval",
        minutes=15,
        args=[DEFAULT_LOCATIONS],
        id="weather_refresh",
    )
    scheduler.start()
    logger.info("Scheduler started — refreshing every 15 minutes")


@app.on_event("shutdown")
async def shutdown():
    scheduler.shutdown()


@app.get("/health")
async def health():
    return {"status": "ok", "last_updated": last_updated}


@app.get("/api/weather")
async def get_weather():
    if not weather_cache:
        raise HTTPException(503, "Weather data not yet available")
    return {"locations": list(weather_cache.values()), "last_updated": last_updated}


@app.post("/api/weather/refresh")
async def trigger_refresh():
    await refresh_all(DEFAULT_LOCATIONS)
    return {"status": "refreshed", "last_updated": last_updated}


@app.post("/api/weather/custom")
async def custom_locations(req: LocationRequest):
    """Fetch weather for up to 6 custom locations on demand."""
    locs = req.locations[:6]
    results = []
    for loc in locs:
        try:
            data = await fetch_weather(loc["lat"], loc["lon"])
            results.append(parse_location(loc, data))
        except Exception as e:
            logger.error("Error fetching %s: %s", loc.get("name"), e)
    return {"locations": results, "last_updated": datetime.now(timezone.utc)}