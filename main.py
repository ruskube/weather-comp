"""
Weather Dashboard Backend
Fetches weather data from Open-Meteo (free, no API key required)
and caches it for the frontend.
"""

import asyncio
import logging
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

import json
import os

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
        {"name": "New York",    "lat": 40.7128,  "lon": -74.0060},
        {"name": "London",      "lat": 51.5074,  "lon": -0.1278},
        {"name": "Tokyo",       "lat": 35.6762,  "lon": 139.6503},
        {"name": "Sydney",      "lat": -33.8688, "lon": 151.2093},
        {"name": "Paris",       "lat": 48.8566,  "lon": 2.3522},
        {"name": "São Paulo",   "lat": -23.5505, "lon": -46.6333},
    ]


class LocationRequest(BaseModel):
    locations: list[dict]  # [{"name": str, "lat": float, "lon": float}]


async def fetch_weather(lat: float, lon: float) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": [
            "temperature_2m",
            "relative_humidity_2m",
            "precipitation",
            "wind_speed_10m",
            "weather_code",
            "apparent_temperature",
        ],
        "hourly": "temperature_2m",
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


async def refresh_all(locations: list[dict]):
    global last_updated
    logger.info("Refreshing weather data for %d locations", len(locations))
    # Use a list (not dict) so no names are deduplicated and zip order is guaranteed
    tasks = [fetch_weather(loc["lat"], loc["lon"]) for loc in locations]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for loc, result in zip(locations, results):
        key = f"{loc['lat']},{loc['lon']}"
        if isinstance(result, Exception):
            logger.error("Failed to fetch %s: %s", loc["name"], result)
            continue
        c = result["current"]
        hourly_temps = result.get("hourly", {}).get("temperature_2m", [])
        weather_cache[key] = {
            "name": loc["name"],
            "lat": loc["lat"],
            "lon": loc["lon"],
            "temperature": c.get("temperature_2m"),
            "feels_like": c.get("apparent_temperature"),
            "humidity": c.get("relative_humidity_2m"),
            "precipitation": c.get("precipitation"),
            "wind_speed": c.get("wind_speed_10m"),
            "condition": wmo_description(c.get("weather_code", 0)),
            "weather_code": c.get("weather_code", 0),
            "hourly_temps": hourly_temps[:24],
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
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
    return {
        "locations": list(weather_cache.values()),
        "last_updated": last_updated,
    }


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
            c = data["current"]
            results.append({
                "name": loc.get("name", f"{loc['lat']},{loc['lon']}"),
                "lat": loc["lat"],
                "lon": loc["lon"],
                "temperature": c.get("temperature_2m"),
                "feels_like": c.get("apparent_temperature"),
                "humidity": c.get("relative_humidity_2m"),
                "precipitation": c.get("precipitation"),
                "wind_speed": c.get("wind_speed_10m"),
                "condition": wmo_description(c.get("weather_code", 0)),
                "weather_code": c.get("weather_code", 0),
                "hourly_temps": data.get("hourly", {}).get("temperature_2m", [])[:24],
                "fetched_at": datetime.now(timezone.utc).isoformat(),
            })
        except Exception as e:
            logger.error("Error fetching %s: %s", loc.get("name"), e)
    return {"locations": results, "last_updated": datetime.now(timezone.utc)}