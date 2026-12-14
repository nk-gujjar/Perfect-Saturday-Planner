"""Tests for Phase 2 real-data integration, timeout fallbacks, and weather/budget guards."""

import httpx
import pytest

from app.agent.schemas import ParsedPreferences
from app.agent.tools.get_activities import (
    get_activity_options,
    select_low_cost_fallback_candidates,
)
from app.agent.tools.get_food_options import get_food_options
from app.agent.tools.osm_client import GeoLocation, WeatherInfo
from app.agent.tools.validate_plan import validate_plan


@pytest.mark.asyncio
async def test_get_activity_options_handles_nominatim_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def mock_get(self, url, **kwargs):
        raise httpx.TimeoutException("Nominatim timed out")

    monkeypatch.setattr(httpx.AsyncClient, "get", mock_get)

    prefs = ParsedPreferences(
        city="Bangalore",
        budget=2000,
        available_minutes=240,
        energy_level="low",
        interests=["walks", "music"],
        avoid_crowds=True,
    )
    res = await get_activity_options(prefs)

    assert res.used_fallback is True
    assert len(res.candidates) >= 3
    assert all(c.crowd_level != "high" for c in res.candidates)
    assert any("timed out" in note.lower() for note in res.trace_notes)


@pytest.mark.asyncio
async def test_get_activity_options_handles_overpass_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    geo = GeoLocation(
        city="Bangalore",
        lat=12.97,
        lon=77.59,
        south=12.90,
        west=77.52,
        north=13.04,
        east=77.66,
    )

    async def fake_geocode(city: str):
        return geo, None

    async def fake_weather(lat: float, lon: float):
        return WeatherInfo(summary="Saturday: 27°C high, 10% rain chance", temp_max_c=27, precipitation_probability=10, is_rainy=False), None

    async def mock_post(self, url, **kwargs):
        request = httpx.Request("POST", url)
        response = httpx.Response(429, request=request)
        raise httpx.HTTPStatusError("429 Too Many Requests", request=request, response=response)

    monkeypatch.setattr("app.agent.tools.get_activities.geocode_city", fake_geocode)
    monkeypatch.setattr("app.agent.tools.get_activities.fetch_saturday_weather", fake_weather)
    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)

    prefs = ParsedPreferences(
        city="Bangalore",
        budget=2000,
        available_minutes=240,
        energy_level="low",
        interests=["walks", "music"],
        avoid_crowds=True,
    )
    res = await get_activity_options(prefs)

    assert res.used_fallback is True
    assert res.weather_context is not None and "27°C" in res.weather_context
    assert len(res.candidates) >= 3
    assert any("429" in note for note in res.trace_notes)


@pytest.mark.asyncio
async def test_get_activity_options_prioritizes_indoor_when_rainy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    geo = GeoLocation(
        city="Bangalore",
        lat=12.97,
        lon=77.59,
        south=12.90,
        west=77.52,
        north=13.04,
        east=77.66,
    )

    async def fake_overpass(query: str):
        return [
            {
                "type": "node",
                "id": 101,
                "lat": 12.975,
                "lon": 77.604,
                "tags": {"name": "Church Street Quiet Books", "shop": "books", "addr:suburb": "Church Street"},
            },
            {
                "type": "node",
                "id": 102,
                "lat": 12.976,
                "lon": 77.593,
                "tags": {"name": "Rainy Outdoor Park", "leisure": "park", "addr:suburb": "Cubbon Park"},
            },
            {
                "type": "node",
                "id": 103,
                "lat": 12.989,
                "lon": 77.588,
                "tags": {"name": "City Art Gallery", "tourism": "gallery", "addr:suburb": "Vasanth Nagar"},
            },
            {
                "type": "node",
                "id": 104,
                "lat": 12.971,
                "lon": 77.638,
                "tags": {"name": "Acoustic Chamber", "amenity": "music_venue", "addr:suburb": "Indiranagar"},
            },
        ], None

    async def fake_weather(lat: float, lon: float):
        return WeatherInfo(
            summary="Saturday: 23°C high, 80% rain chance, indoor spots prioritized",
            temp_max_c=23,
            precipitation_probability=80,
            is_rainy=True,
        ), None

    monkeypatch.setattr("app.agent.tools.get_activities.query_overpass", fake_overpass)
    monkeypatch.setattr("app.agent.tools.get_activities.fetch_saturday_weather", fake_weather)

    prefs = ParsedPreferences(
        city="Bangalore",
        budget=2000,
        available_minutes=240,
        interests=["books", "art", "walks"],
    )
    res = await get_activity_options(prefs, geo=geo)

    assert res.is_rainy is True
    assert all(c.indoor_outdoor != "outdoor" for c in res.candidates)
    assert any(c.source == "osm_live" for c in res.candidates)


@pytest.mark.asyncio
async def test_get_food_options_enforces_vegetarian_and_budget_on_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_overpass(query: str):
        return [], "Live OSM timed out — switched to curated local data"

    geo = GeoLocation(
        city="Bangalore",
        lat=12.97,
        lon=77.59,
        south=12.90,
        west=77.52,
        north=13.04,
        east=77.66,
    )
    monkeypatch.setattr("app.agent.tools.get_food_options.query_overpass", fake_overpass)

    prefs = ParsedPreferences(
        city="Bangalore",
        budget=500,
        available_minutes=240,
        dietary_preferences=["vegetarian"],
        avoid_crowds=True,
    )
    res = await get_food_options(prefs, geo=geo)

    assert res.used_fallback is True
    assert len(res.candidates) >= 2
    assert all(c.avg_cost <= 500 for c in res.candidates)
    assert all(c.crowd_level != "high" for c in res.candidates)
    assert all("vegetarian" in c.dietary_tags or "vegan" in c.dietary_tags for c in res.candidates)


@pytest.mark.asyncio
async def test_low_cost_fallback_selector_satisfies_impossible_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_overpass(query: str):
        return [], "Live OSM timed out — switched to curated local data"

    geo = GeoLocation(
        city="Bangalore",
        lat=12.97,
        lon=77.59,
        south=12.90,
        west=77.52,
        north=13.04,
        east=77.66,
    )
    monkeypatch.setattr("app.agent.tools.get_activities.query_overpass", fake_overpass)
    monkeypatch.setattr("app.agent.tools.get_food_options.query_overpass", fake_overpass)
    monkeypatch.setattr(
        "app.agent.tools.get_activities.fetch_saturday_weather",
        lambda lat, lon: _async_val((None, None)),
    )

    prefs = ParsedPreferences(
        city="Bangalore",
        budget=150,
        available_minutes=360,
        interests=["food", "music"],
        dietary_preferences=["vegetarian"],
    )
    act_res = await get_activity_options(prefs, geo=geo)
    food_res = await get_food_options(prefs, geo=geo)

    fallback_stops = select_low_cost_fallback_candidates(prefs, act_res.candidates, food_res.candidates)
    validation = validate_plan(fallback_stops, prefs)

    assert len(fallback_stops) == 2
    assert validation.valid is True
    assert validation.cost_breakdown is not None
    assert validation.cost_breakdown.total <= 150


async def _async_val(val):
    return val


@pytest.mark.asyncio
async def test_query_overpass_fails_over_from_502_to_healthy_mirror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.agent.tools.osm_client import query_overpass

    urls_called: list[str] = []

    async def mock_post(self, url, **kwargs):
        urls_called.append(url)
        request = httpx.Request("POST", url)
        if len(urls_called) == 1:
            response = httpx.Response(502, request=request)
            raise httpx.HTTPStatusError("502 Bad Gateway", request=request, response=response)
        return httpx.Response(
            200,
            request=request,
            json={
                "elements": [
                    {
                        "type": "node",
                        "id": 999,
                        "lat": 12.97,
                        "lon": 77.59,
                        "tags": {"name": "Cubbon Park", "leisure": "park"},
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)

    elements, err = await query_overpass("[out:json][timeout:5];node(1,2,3,4);out;")

    assert err is None
    assert len(elements) == 1
    assert elements[0]["tags"]["name"] == "Cubbon Park"
    assert len(urls_called) == 2
    assert urls_called[0] != urls_called[1]


@pytest.mark.asyncio
async def test_query_overpass_returns_error_when_all_mirrors_502(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.agent.tools.osm_client import OVERPASS_MIRRORS, query_overpass

    urls_called: list[str] = []

    async def mock_post(self, url, **kwargs):
        urls_called.append(url)
        request = httpx.Request("POST", url)
        response = httpx.Response(502, request=request)
        raise httpx.HTTPStatusError("502 Bad Gateway", request=request, response=response)

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)

    elements, err = await query_overpass("[out:json][timeout:5];node(1,2,3,4);out;")

    assert elements == []
    assert err is not None and "502" in err
    assert len(urls_called) == len(OVERPASS_MIRRORS)
