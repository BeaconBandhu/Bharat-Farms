"""Weather, field-work advice and place search.

OpenWeather when a key is set, otherwise (or if it fails) Open-Meteo.
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, HTTPException, Query

from ..config import get_settings
from ..services import open_meteo
from ..services.geocode import reverse_geocode

router = APIRouter(prefix="/api/weather", tags=["weather"])
_settings = get_settings()
log = logging.getLogger(__name__)

CURRENT_URL = "https://api.openweathermap.org/data/2.5/weather"
FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"


async def _openweather(lat: float, lon: float) -> dict:
    params = {
        "lat": lat,
        "lon": lon,
        "appid": _settings.openweather_api_key,
        "units": "metric",
    }
    async with httpx.AsyncClient(timeout=10) as client:
        cur_resp, fc_resp = await asyncio.gather(
            client.get(CURRENT_URL, params=params), client.get(FORECAST_URL, params=params)
        )
    cur_resp.raise_for_status()
    fc_resp.raise_for_status()
    cur, fc = cur_resp.json(), fc_resp.json()

    tz = timezone(timedelta(seconds=fc.get("city", {}).get("timezone", 19800)))
    days: dict[str, list[dict]] = defaultdict(list)
    for slot in fc["list"]:
        days[datetime.fromtimestamp(slot["dt"], tz).date().isoformat()].append(slot)

    forecast = []
    for day, slots in list(days.items())[:6]:
        forecast.append(
            {
                "date": day,
                "temp_min": round(min(s["main"]["temp_min"] for s in slots), 1),
                "temp_max": round(max(s["main"]["temp_max"] for s in slots), 1),
                "rain_mm": round(sum(s.get("rain", {}).get("3h", 0) for s in slots), 1),
                "rain_chance": round(max(s.get("pop", 0) for s in slots) * 100),
                "condition": Counter(s["weather"][0]["main"] for s in slots).most_common(1)[0][0],
            }
        )
    return {
        "location": cur.get("name") or "",
        "source": "OpenWeather",
        "current": {
            "temp": round(cur["main"]["temp"], 1),
            "feels_like": round(cur["main"]["feels_like"], 1),
            "humidity": cur["main"]["humidity"],
            "wind_kmh": round(cur["wind"]["speed"] * 3.6),
            "condition": cur["weather"][0]["description"].capitalize(),
        },
        "forecast": forecast,
    }


def field_advice(current: dict, forecast: list[dict]) -> list[str]:
    """Plain rules of thumb for the next few days of field work."""
    tips: list[str] = []
    soon = forecast[:3]
    rain = sum(d["rain_mm"] for d in soon)
    chance = max((d.get("rain_chance") or 0) for d in soon)
    if rain >= 30:
        tips.append("Heavy rain is likely within 3 days. Clear drainage channels and cover harvested produce.")
    elif rain >= 5:
        tips.append("Rain is likely within 3 days. Hold off on irrigation, spraying and fertiliser.")
    elif chance >= 40:
        tips.append("A light shower is possible within 3 days. Check the sky before you spray or irrigate.")
    else:
        tips.append("Little rain is expected for 3 days. Check soil moisture and plan irrigation.")
    if current["wind_kmh"] >= 15:
        tips.append("It is windy now. Spray early in the morning or wait, so it does not drift.")
    elif rain < 5 and chance < 40:
        tips.append("Wind is light and it looks dry, so conditions suit spraying. Avoid the midday heat.")
    if max(d["temp_max"] for d in forecast) >= 40:
        tips.append("Very hot days are coming. Irrigate in the evening and shade young plants.")
    if min(d["temp_min"] for d in forecast) <= 5:
        tips.append("Nights will be cold enough for frost. A light evening irrigation helps protect crops.")
    if current["humidity"] >= 85:
        tips.append("The air is very humid. Check leaves for early signs of fungal disease.")
    return tips


@router.get("")
async def weather(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
):
    result = None
    if _settings.openweather_api_key:
        try:
            result = await _openweather(lat, lon)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            # Never log the exception text: it contains the request URL and key.
            log.warning("OpenWeather failed (%s); using Open-Meteo", type(exc).__name__)
    if result is None:
        try:
            result = await open_meteo.forecast(lat, lon)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise HTTPException(
                502, "The weather service did not respond. Try again in a minute."
            ) from exc
    if not result["location"]:
        geo = await reverse_geocode(lat, lon)
        result["location"] = geo.get("district") or geo.get("state") or f"{lat:.2f}, {lon:.2f}"
    result["advice"] = field_advice(result["current"], result["forecast"])
    return result


@router.get("/places")
async def places(q: str = Query(..., min_length=2, max_length=80)):
    try:
        return {"places": await open_meteo.search_places(q.strip())}
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, "Place search did not respond. Try again in a minute.") from exc
