"""Shared async HTTP clients for OpenStreetMap (Nominatim + Overpass) and Open-Meteo."""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import httpx
from pydantic import BaseModel

from app.config import get_settings

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_MIRRORS: Tuple[str, ...] = (
    OVERPASS_URL,
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

_overpass_mirror_cursor = 0


class GeoLocation(BaseModel):
    """Geocoded city coordinates and bounding box."""

    city: str
    lat: float
    lon: float
    south: float
    west: float
    north: float
    east: float
    display_name: str = ""


class WeatherInfo(BaseModel):
    """Saturday weather forecast summary from Open-Meteo."""

    summary: str
    temp_max_c: Optional[float] = None
    precipitation_probability: Optional[int] = None
    is_rainy: bool = False


def extract_neighborhood(tags: Dict[str, Any], default_label: str) -> str:
    """Extract readable neighborhood/suburb name from OSM element tags."""
    for key in ("addr:suburb", "addr:neighbourhood", "addr:quarter", "addr:district"):
        val = tags.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return default_label


async def geocode_city(city: str) -> Tuple[Optional[GeoLocation], Optional[str]]:
    """Geocode a city name via Nominatim with strict timeout and graceful failure."""
    settings = get_settings()
    params = {
        "q": city,
        "format": "json",
        "limit": 1,
    }
    headers = {"User-Agent": settings.nominatim_user_agent}

    try:
        async with httpx.AsyncClient(timeout=settings.external_api_timeout) as client:
            resp = await client.get(NOMINATIM_URL, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except httpx.TimeoutException:
        return None, "Live geocoder timed out — switched to curated local data"
    except httpx.HTTPStatusError as exc:
        return None, f"Live geocoder returned HTTP {exc.response.status_code} — switched to curated local data"
    except httpx.RequestError:
        return None, "Live geocoder unreachable — switched to curated local data"
    except Exception:
        return None, "Live geocoder failed — switched to curated local data"

    if not isinstance(data, list) or not data:
        return None, f"City '{city}' not found in Nominatim — using curated fallback"

    hit = data[0]
    try:
        lat = float(hit["lat"])
        lon = float(hit["lon"])
        bbox = hit.get("boundingbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            south, north, west, east = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        else:
            south, north, west, east = lat - 0.06, lat + 0.06, lon - 0.06, lon + 0.06
        # Clamp huge metro bounding boxes to ~11 km around city center for fast, reliable Overpass queries
        south = max(south, lat - 0.05)
        north = min(north, lat + 0.05)
        west = max(west, lon - 0.05)
        east = min(east, lon + 0.05)

        return (
            GeoLocation(
                city=city,
                lat=lat,
                lon=lon,
                south=south,
                west=west,
                north=north,
                east=east,
                display_name=str(hit.get("display_name", city)),
            ),
            None,
        )
    except (KeyError, TypeError, ValueError):
        return None, "Invalid geocoder response — switched to curated local data"


async def query_overpass(query: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Run an Overpass QL query across mirrors with strict timeout and graceful failure handling."""
    global _overpass_mirror_cursor
    settings = get_settings()
    headers = {
        "User-Agent": settings.nominatim_user_agent,
        "Accept": "application/json",
    }

    start_idx = _overpass_mirror_cursor % len(OVERPASS_MIRRORS)
    _overpass_mirror_cursor = (_overpass_mirror_cursor + 1) % len(OVERPASS_MIRRORS)
    urls = [OVERPASS_MIRRORS[(start_idx + offset) % len(OVERPASS_MIRRORS)] for offset in range(len(OVERPASS_MIRRORS))]

    last_error = "Live OSM query failed — switched to curated local data"

    async with httpx.AsyncClient(timeout=settings.external_api_timeout) as client:
        for url in urls:
            try:
                resp = await client.post(url, data={"data": query}, headers=headers)
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, dict):
                    last_error = "Invalid Overpass response — switched to curated local data"
                    continue
                elements = payload.get("elements", [])
                if not isinstance(elements, list):
                    last_error = "Invalid Overpass elements — switched to curated local data"
                    continue
                if not elements and payload.get("remark"):
                    last_error = "Live OSM server busy — switched to curated local data"
                    continue
                return elements, None
            except httpx.TimeoutException:
                last_error = "Live OSM timed out — switched to curated local data"
            except httpx.HTTPStatusError as exc:
                last_error = f"Live OSM returned HTTP {exc.response.status_code} — switched to curated local data"
            except httpx.RequestError:
                last_error = "Live OSM unreachable — switched to curated local data"
            except Exception:
                last_error = "Live OSM query failed — switched to curated local data"

    return [], last_error


def _upcoming_saturday_str() -> str:
    today = datetime.now().date()
    days_until_sat = (5 - today.weekday()) % 7
    sat = today + timedelta(days=days_until_sat)
    return sat.isoformat()


async def fetch_saturday_weather(lat: float, lon: float) -> Tuple[Optional[WeatherInfo], Optional[str]]:
    """Fetch upcoming Saturday forecast via Open-Meteo with strict timeout."""
    settings = get_settings()
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "temperature_2m_max,precipitation_probability_max,weathercode",
        "timezone": "auto",
        "forecast_days": 7,
    }

    try:
        async with httpx.AsyncClient(timeout=settings.external_api_timeout) as client:
            resp = await client.get(OPEN_METEO_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.TimeoutException:
        return None, "Weather forecast timed out — proceeding without weather context"
    except httpx.HTTPStatusError as exc:
        return None, f"Weather API HTTP {exc.response.status_code} — proceeding without weather context"
    except httpx.RequestError:
        return None, "Weather API unreachable — proceeding without weather context"
    except Exception:
        return None, "Weather lookup failed — proceeding without weather context"

    daily = data.get("daily", {}) if isinstance(data, dict) else {}
    dates = daily.get("time", [])
    temps = daily.get("temperature_2m_max", [])
    precips = daily.get("precipitation_probability_max", [])

    if not dates:
        return None, None

    target_date = _upcoming_saturday_str()
    idx = dates.index(target_date) if target_date in dates else 0

    temp_c = float(temps[idx]) if idx < len(temps) and temps[idx] is not None else None
    precip = int(precips[idx]) if idx < len(precips) and precips[idx] is not None else None
    is_rainy = precip is not None and precip >= 50

    parts = []
    if temp_c is not None:
        parts.append(f"{temp_c:.0f}°C high")
    if precip is not None:
        parts.append(f"{precip}% rain chance")
    if is_rainy:
        parts.append("indoor spots prioritized")
    elif precip is not None and precip < 30:
        parts.append("great for outdoor walks")

    summary = f"Saturday ({dates[idx]}): " + ", ".join(parts) if parts else f"Saturday ({dates[idx]})"
    return (
        WeatherInfo(
            summary=summary,
            temp_max_c=temp_c,
            precipitation_probability=precip,
            is_rainy=is_rainy,
        ),
        None,
    )
