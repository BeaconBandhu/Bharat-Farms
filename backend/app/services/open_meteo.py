"""Open-Meteo: keyless weather, soil, rainfall and place search.

Backs up OpenWeather and Agromonitoring so those pages work without a key.
Free for non-commercial use: https://open-meteo.com/en/terms
"""
from __future__ import annotations

import httpx

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_TIMEOUT = 15
_PAST_DAYS = 90

_WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle",
    57: "Freezing drizzle", 61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
    77: "Snow", 80: "Light showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers",
    86: "Snow showers", 95: "Thunderstorm", 96: "Thunderstorm with hail",
    99: "Thunderstorm with hail",
}


async def _get(url: str, params: dict) -> dict:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


async def forecast(lat: float, lon: float) -> dict:
    """Same shape as the OpenWeather branch of /api/weather. Raises on failure."""
    data = await _get(
        FORECAST_URL,
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,"
            "weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,"
            "precipitation_probability_max,weather_code",
            "timezone": "auto",
            "forecast_days": 6,
        },
    )
    cur, daily = data["current"], data["daily"]
    return {
        "location": "",
        "source": "Open-Meteo",
        "current": {
            "temp": cur["temperature_2m"],
            "feels_like": cur["apparent_temperature"],
            "humidity": cur["relative_humidity_2m"],
            "wind_kmh": round(cur["wind_speed_10m"]),
            "condition": _WMO.get(cur["weather_code"], ""),
        },
        "forecast": [
            {
                "date": day,
                "temp_min": daily["temperature_2m_min"][i],
                "temp_max": daily["temperature_2m_max"][i],
                "rain_mm": daily["precipitation_sum"][i] or 0,
                "rain_chance": daily["precipitation_probability_max"][i],
                "condition": _WMO.get(daily["weather_code"][i], ""),
            }
            for i, day in enumerate(daily["time"])
        ],
    }


async def soil_and_rain(lat: float, lon: float) -> dict:
    """{soil, accumulated} in the Agromonitoring shape. Empty dicts on failure."""
    try:
        data = await _get(
            FORECAST_URL,
            {
                "latitude": lat,
                "longitude": lon,
                "current": "soil_moisture_3_to_9cm,soil_temperature_0cm,soil_temperature_6cm",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
                "timezone": "auto",
                "past_days": _PAST_DAYS,
                "forecast_days": 1,
            },
        )
        cur, daily = data["current"], data["daily"]
        temps = [
            (hi, lo)
            for hi, lo in zip(daily["temperature_2m_max"], daily["temperature_2m_min"])
            if hi is not None and lo is not None
        ]
        return {
            "soil": {
                "source": "Open-Meteo",
                "moisture_m3_m3": cur["soil_moisture_3_to_9cm"],
                "surface_temp_c": cur["soil_temperature_0cm"],
                "temp_10cm_c": cur["soil_temperature_6cm"],
                "as_of": cur["time"][:10],
            },
            "accumulated": {
                "days": _PAST_DAYS,
                "rain_mm": round(sum(r or 0 for r in daily["precipitation_sum"]), 1),
                "gdd_base10_c": round(sum(max((hi + lo) / 2 - 10, 0) for hi, lo in temps)),
            },
        }
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {"soil": {}, "accumulated": {}}


async def search_places(query: str) -> list[dict]:
    """Villages, towns and districts in India matching `query`."""
    data = await _get(
        GEOCODE_URL, {"name": query, "count": 8, "language": "en", "countryCode": "IN"}
    )
    return [
        {
            "name": row["name"],
            "region": ", ".join(p for p in (row.get("admin2"), row.get("admin1")) if p),
            "lat": row["latitude"],
            "lon": row["longitude"],
        }
        for row in data.get("results") or []
        if row.get("country_code") == "IN"
    ]
