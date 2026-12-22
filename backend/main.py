"""
Weather Dashboard Backend
Fetches weather data from Open-Meteo (free, no API key required)
and caches it for the frontend.
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone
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
            "wind_direction_10m",
            "weather_code",
            "uv_index",
        ],
        "hourly": [
            "temperature_2m",
            "apparent_temperature",
            "precipitation_probability",
            "precipitation",
            "wind_speed_10m",
            "wind_direction_10m",
            "weather_code",
            "uv_index",
        ],
        "daily": [
            "temperature_2m_max",
            "temperature_2m_min",
            "apparent_temperature_max",
            "apparent_temperature_min",
            "weather_code",
            "sunrise",
            "sunset",
            "uv_index_max",
            "precipitation_probability_max",
            "precipitation_sum",
            "wind_speed_10m_max",
        ],
        "forecast_days": 7,
        "timezone": "auto",
        "timeformat": "unixtime",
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
        56: "Light freezing drizzle", 57: "Dense freezing drizzle",
        66: "Light freezing rain", 67: "Heavy freezing rain",
        77: "Snow grains",
        85: "Slight snow showers", 86: "Heavy snow showers",
        95: "Thunderstorm", 96: "Thunderstorm w/ hail", 99: "Thunderstorm w/ heavy hail",
    }
    return mapping.get(code, f"Code {code}")


def parse_location(loc: dict, result: dict) -> dict:
    c      = result["current"]
    hourly = result.get("hourly", {})
    daily  = result.get("daily", {})
    tz     = result.get("timezone", "UTC")

    # ── Build rich daily list (up to 7 days) ──────────────────────
    dates          = daily.get("time") or []
    daily_hi       = daily.get("temperature_2m_max") or []
    daily_lo       = daily.get("temperature_2m_min") or []
    daily_feels_hi = daily.get("apparent_temperature_max") or []
    daily_feels_lo = daily.get("apparent_temperature_min") or []
    daily_wcode    = daily.get("weather_code") or []
    daily_sunrise  = daily.get("sunrise") or []
    daily_sunset   = daily.get("sunset") or []
    daily_uv       = daily.get("uv_index_max") or []
    daily_pprob    = daily.get("precipitation_probability_max") or []
    daily_psum     = daily.get("precipitation_sum") or []
    daily_wind_max = daily.get("wind_speed_10m_max") or []

    offset = result.get("utc_offset_seconds", 0)

    daily_list = []
    for i, ts in enumerate(dates):
        # ts is local midnight. Aim for midday so a DST change can't shift the date.
        date = (datetime.fromtimestamp(ts + offset, timezone.utc) + timedelta(hours=12)).date().isoformat()
        wcode = daily_wcode[i] if i < len(daily_wcode) else 0
        daily_list.append({
            "date":        date,
            "weather_code": wcode,
            "condition":   wmo_description(wcode),
            "temp_max":    daily_hi[i]       if i < len(daily_hi)       else None,
            "temp_min":    daily_lo[i]       if i < len(daily_lo)       else None,
            "feels_max":   daily_feels_hi[i] if i < len(daily_feels_hi) else None,
            "feels_min":   daily_feels_lo[i] if i < len(daily_feels_lo) else None,
            "uv_max":      daily_uv[i]       if i < len(daily_uv)       else None,
            "precip_prob": daily_pprob[i]    if i < len(daily_pprob)    else None,
            "precip_sum":  daily_psum[i]     if i < len(daily_psum)     else None,
            "wind_max":    daily_wind_max[i] if i < len(daily_wind_max) else None,
            "sunrise":     daily_sunrise[i]  if i < len(daily_sunrise)  else None,
            "sunset":      daily_sunset[i]   if i < len(daily_sunset)   else None,
        })

    # ── Build rich hourly list (168 hours) ────────────────────────
    h_times  = hourly.get("time") or []
    h_temps  = hourly.get("temperature_2m") or []
    h_feels  = hourly.get("apparent_temperature") or []
    h_pprob  = hourly.get("precipitation_probability") or []
    h_precip = hourly.get("precipitation") or []
    h_wind   = hourly.get("wind_speed_10m") or []
    h_wdir   = hourly.get("wind_direction_10m") or []
    h_wcode  = hourly.get("weather_code") or []
    h_uv     = hourly.get("uv_index") or []

    hourly_list = []
    for i, t in enumerate(h_times):
        wcode = h_wcode[i] if i < len(h_wcode) else 0
        hourly_list.append({
            "time":           t,
            "temperature":    h_temps[i]  if i < len(h_temps)  else None,
            "feels_like":     h_feels[i]  if i < len(h_feels)  else None,
            "precip_prob":    h_pprob[i]  if i < len(h_pprob)  else None,
            "precipitation":  h_precip[i] if i < len(h_precip) else None,
            "wind_speed":     h_wind[i]   if i < len(h_wind)   else None,
            "wind_direction": h_wdir[i]   if i < len(h_wdir)   else None,
            "weather_code":   wcode,
            "condition":      wmo_description(wcode),
            "uv_index":       h_uv[i]     if i < len(h_uv)     else None,
        })

    return {
        "name":                   loc["name"],
        "lat":                    loc["lat"],
        "lon":                    loc["lon"],
        "timezone":               tz,
        # current conditions
        "temperature":            c.get("temperature_2m"),
        "feels_like":             c.get("apparent_temperature"),
        "humidity":               c.get("relative_humidity_2m"),
        "precipitation":          c.get("precipitation"),
        "wind_speed":             c.get("wind_speed_10m"),
        "wind_direction":         c.get("wind_direction_10m"),
        "uv_index":               c.get("uv_index"),
        "weather_code":           c.get("weather_code", 0),
        "condition":              wmo_description(c.get("weather_code", 0)),
        # today summary (first daily entry, for home page cards/table)
        "temp_max":               daily_list[0]["temp_max"]    if daily_list else None,
        "temp_min":               daily_list[0]["temp_min"]    if daily_list else None,
        "uv_index_max":           daily_list[0]["uv_max"]      if daily_list else None,
        "precip_probability_max": daily_list[0]["precip_prob"] if daily_list else None,
        # rich arrays for forecast / weekend / hourly pages
        "daily":                  daily_list,
        "hourly":                 hourly_list,
        "fetched_at":             datetime.now(timezone.utc).isoformat(),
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