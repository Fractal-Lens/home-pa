"""Free, keyless live weather tool backed by Open-Meteo geocoding + forecast APIs."""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any
import urllib.parse
import urllib.request

from skein.tools.registry import HttpGetFn, ToolSpec

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather interpretation codes returned by Open-Meteo.
_WMO_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light rain showers",
    81: "Moderate rain showers",
    82: "Heavy rain showers",
    85: "Light snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def _default_http_get(url: str, timeout_s: float = 15.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "skein-harness/0.1"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _describe_wmo(code: Any) -> str:
    try:
        return _WMO_CODES.get(int(code), f"Weather code {code}")
    except (TypeError, ValueError):
        return "Unknown conditions"


def _geocode_location(location: str, fetcher: HttpGetFn) -> dict[str, Any] | None:
    query = urllib.parse.urlencode(
        {"name": location, "count": 5, "language": "en", "format": "json"}
    )
    data = fetcher(f"{GEOCODING_URL}?{query}")
    results = data.get("results") if isinstance(data, dict) else None
    if isinstance(results, list) and results:
        return results[0]

    # Open-Meteo sometimes misses "City, ST" formatted queries; retry using city part
    # and prefer matching state/country hint if present.
    if "," in location:
        city_part, hint_part = [p.strip() for p in location.split(",", 1)]
        if city_part:
            retry_query = urllib.parse.urlencode(
                {"name": city_part, "count": 10, "language": "en", "format": "json"}
            )
            retry_data = fetcher(f"{GEOCODING_URL}?{retry_query}")
            retry_results = retry_data.get("results") if isinstance(retry_data, dict) else None
            if isinstance(retry_results, list) and retry_results:
                hint_low = hint_part.lower()
                for item in retry_results:
                    admin1 = str(item.get("admin1", "")).lower()
                    country = str(item.get("country", "")).lower()
                    country_code = str(item.get("country_code", "")).lower()
                    if hint_low and (
                        hint_low in admin1
                        or hint_low == country_code
                        or hint_low in country
                    ):
                        return item
                return retry_results[0]
    return None


def get_weather(location: str, *, http_get: HttpGetFn | None = None) -> dict[str, Any]:
    """Fetch live weather and 3-day Fahrenheit forecast from Open-Meteo (no API key)."""
    loc = location.strip()
    if not loc:
        return {"error": "Location must be a non-empty city or place name."}

    fetcher = http_get or _default_http_get
    place = _geocode_location(loc, fetcher)
    if place is None:
        return {"error": f"Could not find location '{loc}'."}

    lat = place["latitude"]
    lon = place["longitude"]
    label_parts = [
        str(place.get("name", "")).strip(),
        str(place.get("admin1", "")).strip(),
        str(place.get("country", "")).strip(),
    ]
    resolved_name = ", ".join(p for p in label_parts if p)

    params = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": (
                "temperature_2m,apparent_temperature,relative_humidity_2m,"
                "weather_code,wind_speed_10m"
            ),
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "auto",
            "forecast_days": 3,
        }
    )
    forecast = fetcher(f"{FORECAST_URL}?{params}")
    current = forecast.get("current", {}) if isinstance(forecast, dict) else {}
    daily = forecast.get("daily", {}) if isinstance(forecast, dict) else {}

    times = daily.get("time", []) if isinstance(daily, dict) else []
    highs = daily.get("temperature_2m_max", []) if isinstance(daily, dict) else []
    lows = daily.get("temperature_2m_min", []) if isinstance(daily, dict) else []
    precips = daily.get("precipitation_probability_max", []) if isinstance(daily, dict) else []
    codes = daily.get("weather_code", []) if isinstance(daily, dict) else []

    upcoming: list[dict[str, Any]] = []
    for i in range(min(len(times), len(highs), len(lows))):
        upcoming.append(
            {
                "date": times[i],
                "high_f": highs[i],
                "low_f": lows[i],
                "precip_chance_pct": precips[i] if i < len(precips) else None,
                "condition": _describe_wmo(codes[i]) if i < len(codes) else None,
            }
        )

    return {
        "location": resolved_name or loc,
        "timezone": forecast.get("timezone", place.get("timezone", "")),
        "units": {"temperature": "F", "wind": "mph"},
        "current": {
            "temperature_f": current.get("temperature_2m"),
            "feels_like_f": current.get("apparent_temperature"),
            "humidity_pct": current.get("relative_humidity_2m"),
            "wind_mph": current.get("wind_speed_10m"),
            "condition": _describe_wmo(current.get("weather_code")),
        },
        "forecast_days": upcoming,
    }


def make_weather_tool(*, http_get: HttpGetFn | None = None) -> ToolSpec:
    """Build the ToolSpec for `get_weather`."""

    def _handler(args: Mapping[str, Any]) -> dict[str, Any]:
        location = args.get("location")
        if not isinstance(location, str) or not location.strip():
            return {"error": "'location' must be a non-empty string."}
        return get_weather(location, http_get=http_get)

    return ToolSpec(
        name="get_weather",
        description=(
            "Get current live weather conditions and a 3-day forecast in Fahrenheit "
            "for a city or place name."
        ),
        parameters={
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "City or place name, e.g. 'Seattle', 'Portland, Oregon', or 'Tokyo'.",
                }
            },
            "required": ["location"],
            "additionalProperties": False,
        },
        handler=_handler,
    )
