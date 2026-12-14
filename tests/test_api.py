"""Integration tests for FastAPI routes and /api/plan SSE streaming orchestrator."""

import json
from typing import List

import pytest
from fastapi.testclient import TestClient

from app.agent.tools.osm_client import GeoLocation, WeatherInfo
from app.main import app


def _parse_sse_events(raw_text: str) -> List[dict]:
    events: List[dict] = []
    for chunk in raw_text.split("\n\n"):
        line = chunk.strip()
        if line.startswith("data: "):
            payload = line[len("data: ") :]
            events.append(json.loads(payload))
    return events


@pytest.fixture
def offline_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep integration tests deterministic and offline without external HTTP/LLM calls."""

    async def fake_geocode(city: str):
        return (
            GeoLocation(
                city=city,
                lat=12.9716,
                lon=77.5946,
                south=12.90,
                west=77.52,
                north=13.04,
                east=77.66,
            ),
            None,
        )

    async def fake_overpass(query: str):
        return [], "Live OSM timed out — switched to curated local data"

    async def fake_weather(lat: float, lon: float):
        return (
            WeatherInfo(
                summary="Saturday: 26°C high, 15% rain chance, great for outdoor walks",
                temp_max_c=26.0,
                precipitation_probability=15,
                is_rainy=False,
            ),
            None,
        )

    async def fake_llm_structured(**kwargs):
        return None

    monkeypatch.setattr("app.agent.orchestrator.geocode_city", fake_geocode)
    monkeypatch.setattr("app.agent.tools.get_activities.query_overpass", fake_overpass)
    monkeypatch.setattr("app.agent.tools.get_food_options.query_overpass", fake_overpass)
    monkeypatch.setattr("app.agent.tools.get_activities.fetch_saturday_weather", fake_weather)
    monkeypatch.setattr("app.agent.tools.parse_preferences.invoke_structured_output", fake_llm_structured)
    monkeypatch.setattr("app.agent.orchestrator.invoke_structured_output", fake_llm_structured)
    monkeypatch.setattr("app.agent.tools.generate_final_plan.invoke_structured_output", fake_llm_structured)


def test_health_endpoint() -> None:
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_frontend_static_assets_served() -> None:
    client = TestClient(app)
    root = client.get("/")
    assert root.status_code == 200
    assert "Perfect Saturday Planner" in root.text
    assert "/static/app.js" in root.text
    assert 'type="button" id="btn-submit"' in root.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "streamPlan" in js.text
    assert 'btnSubmit.addEventListener("click"' in js.text

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert ".tab-btn" in css.text


def test_api_plan_happy_path_bangalore_sse(offline_mocks) -> None:
    client = TestClient(app)
    payload = {
        "city": "Bangalore",
        "budget": 2000,
        "available_time": "4 hours",
        "mood": "tired but wants to do something fun",
        "interests": ["food", "music", "walks"],
        "constraints": ["vegetarian", "avoid crowded places"],
    }
    resp = client.post("/api/plan", json=payload)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse_events(resp.text)
    tools_seen = [e.get("tool") for e in events if e.get("type") == "trace"]
    assert "parse_user_preferences" in tools_seen
    assert "get_activity_options" in tools_seen
    assert "get_food_options" in tools_seen
    assert "estimate_cost" in tools_seen
    assert "validate_plan" in tools_seen
    assert "generate_final_plan" in tools_seen

    final_events = [e for e in events if e.get("type") == "final"]
    assert len(final_events) == 1
    plan = final_events[0]["plan"]
    assert plan["status"] == "success"
    assert len(plan["stops"]) >= 2
    assert plan["stops"][0]["time_slot"].startswith("0h 00m")
    assert plan["cost_breakdown"]["within_budget"] is True
    assert plan["cost_breakdown"]["total"] <= 2000
    assert "26°C" in (plan["weather_context"] or "")


def test_api_plan_with_explicit_start_time_uses_clock_slots(offline_mocks) -> None:
    client = TestClient(app)
    payload = {
        "city": "Bangalore",
        "budget": 2000,
        "available_time": "4 hours",
        "start_time": "10:00",
        "mood": "chill",
        "interests": ["food", "walks"],
        "constraints": ["vegetarian"],
    }
    resp = client.post("/api/plan", json=payload)
    assert resp.status_code == 200

    events = _parse_sse_events(resp.text)
    final_events = [e for e in events if e.get("type") == "final"]
    assert len(final_events) == 1
    plan = final_events[0]["plan"]
    assert plan["stops"][0]["time_slot"].startswith("10:00 AM")


def test_api_plan_vague_input_returns_clarify_event(offline_mocks) -> None:
    client = TestClient(app)
    resp = client.post("/api/plan", json={"raw_text": "Plan something chill for me"})
    assert resp.status_code == 200

    events = _parse_sse_events(resp.text)
    clarify_events = [e for e in events if e.get("type") == "clarify"]
    assert len(clarify_events) == 1
    questions = clarify_events[0]["questions"]
    assert 1 <= len(questions) <= 2
    assert not any(e.get("type") == "final" for e in events)

    # Turn 2: Submit answers to clarifying questions and verify final itinerary streams
    clarifications = {}
    for q in questions:
        if "city" in q.lower():
            clarifications[q] = "Bangalore"
        elif "budget" in q.lower():
            clarifications[q] = "1500"
        else:
            clarifications[q] = "3 hours"
    clarifications.setdefault("How much time do you have free?", "3 hours")

    followup_resp = client.post(
        "/api/plan",
        json={"raw_text": "Plan something chill for me", "clarifications": clarifications},
    )
    assert followup_resp.status_code == 200
    followup_events = _parse_sse_events(followup_resp.text)
    final_events = [e for e in followup_events if e.get("type") == "final"]
    assert len(final_events) == 1
    assert final_events[0]["plan"]["status"] == "success"
    assert final_events[0]["plan"]["cost_breakdown"]["total"] <= 1500


def test_api_plan_impossible_constraints_trigger_fallback(offline_mocks) -> None:
    client = TestClient(app)
    payload = {
        "city": "Bangalore",
        "budget": 50,
        "available_time": "30 mins",
        "interests": ["food", "music"],
        "constraints": ["vegetarian"],
    }
    resp = client.post("/api/plan", json=payload)
    assert resp.status_code == 200

    events = _parse_sse_events(resp.text)
    warnings = [e for e in events if e.get("type") == "trace" and e.get("status") == "warning"]
    assert len(warnings) >= 1

    final_events = [e for e in events if e.get("type") == "final"]
    assert len(final_events) == 1
    plan = final_events[0]["plan"]
    assert plan["status"] == "fallback"
    assert plan["fallback_reason"] is not None
    assert plan["cost_breakdown"]["within_budget"] is True
    assert plan["cost_breakdown"]["total"] <= 50


def test_api_plan_free_text_mumbai(offline_mocks) -> None:
    client = TestClient(app)
    resp = client.post(
        "/api/plan",
        json={"raw_text": "I'm in Mumbai with 1500 rupees and 3 hours, want coffee and art, no crowds"},
    )
    assert resp.status_code == 200

    events = _parse_sse_events(resp.text)
    final_events = [e for e in events if e.get("type") == "final"]
    assert len(final_events) == 1
    plan = final_events[0]["plan"]
    assert plan["status"] == "success"
    assert plan["cost_breakdown"]["total"] <= 1500
    assert len(plan["stops"]) >= 2
