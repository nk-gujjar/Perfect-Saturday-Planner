"""Unit tests for Phase 1 schemas, curated venues, and deterministic tools."""

import pytest

from app.agent.llm import get_chat_cohere
from app.agent.schemas import ParsedPreferences, PlannerInput, VenueCandidate
from app.agent.tools.estimate_cost import estimate_cost
from app.agent.tools.parse_preferences import (
    LLMExtractedPreferences,
    parse_available_time_to_minutes,
    parse_user_preferences,
)
from app.agent.tools.validate_plan import validate_plan
from app.config import Settings
from app.data.curated_venues import get_curated_venues_for_city


def _make_venue(
    *,
    id: str = "v1",
    name: str = "Test Venue",
    category: str = "activity",
    neighborhood: str = "Indiranagar",
    avg_cost: float = 300.0,
    crowd_level: str = "low",
    energy_level: str = "low",
    dietary_tags: list[str] | None = None,
    duration: int = 60,
) -> VenueCandidate:
    return VenueCandidate(
        id=id,
        name=name,
        city="Bangalore",
        category=category,  # type: ignore[arg-type]
        neighborhood=neighborhood,
        avg_cost=avg_cost,
        crowd_level=crowd_level,  # type: ignore[arg-type]
        energy_level=energy_level,  # type: ignore[arg-type]
        dietary_tags=dietary_tags or [],
        typical_duration_minutes=duration,
    )


@pytest.mark.asyncio
async def test_parse_structured_assignment_input() -> None:
    payload = PlannerInput(
        city="Bangalore",
        budget=2000,
        available_time="4 hours",
        mood="tired but wants to do something fun",
        interests=["food", "music", "walks"],
        constraints=["vegetarian", "avoid crowded places"],
    )
    prefs = await parse_user_preferences(payload, use_llm=False)

    assert prefs.needs_clarification is False
    assert prefs.city == "Bangalore"
    assert prefs.budget == 2000
    assert prefs.available_minutes == 240
    assert prefs.energy_level == "low"
    assert prefs.avoid_crowds is True
    assert "vegetarian" in prefs.dietary_preferences


@pytest.mark.asyncio
async def test_parse_vague_input_requests_clarification() -> None:
    payload = PlannerInput(raw_text="Plan something chill for me this Saturday")
    prefs = await parse_user_preferences(payload, use_llm=False)

    assert prefs.needs_clarification is True
    assert 1 <= len(prefs.clarifying_questions) <= 2
    assert "city" in prefs.missing_fields
    assert prefs.energy_level == "low"


@pytest.mark.asyncio
async def test_parse_merges_clarifications() -> None:
    payload = PlannerInput(
        raw_text="Plan something chill for me",
        clarifications={
            "Which city will you be in this Saturday?": "Bangalore",
            "What is your approximate budget?": "₹1500",
            "How much time do you have free?": "3 hours",
        },
    )
    prefs = await parse_user_preferences(payload, use_llm=False)

    assert prefs.needs_clarification is False
    assert prefs.city == "Bangalore"
    assert prefs.budget == 1500.0
    assert prefs.available_minutes == 180


@pytest.mark.asyncio
async def test_parse_free_text_mumbai() -> None:
    payload = PlannerInput(
        raw_text="I'm in Mumbai with 1500 rupees and 3 hours, want coffee and art, no crowds"
    )
    prefs = await parse_user_preferences(payload, use_llm=False)

    assert prefs.needs_clarification is False
    assert prefs.city == "Mumbai"
    assert prefs.budget == 1500.0
    assert prefs.available_minutes == 180
    assert prefs.avoid_crowds is True
    assert "coffee" in prefs.interests
    assert "art" in prefs.interests


@pytest.mark.asyncio
async def test_parse_non_vegetarian_does_not_trigger_veg() -> None:
    payload = PlannerInput(
        city="Bangalore",
        budget=1500,
        available_time="3 hours",
        constraints=["non-vegetarian"],
    )
    prefs = await parse_user_preferences(payload, use_llm=False)
    assert prefs.dietary_preferences == []


def test_parse_time_variants() -> None:
    assert parse_available_time_to_minutes("4 hours")[0] == 240
    assert parse_available_time_to_minutes("2h 30m")[0] == 150
    assert parse_available_time_to_minutes("90 mins")[0] == 90
    assert parse_available_time_to_minutes("half day")[0] == 240


def test_estimate_cost_walkable_vs_cross_neighborhood() -> None:
    same_nb = [
        _make_venue(id="1", category="walk", neighborhood="Cubbon Park", avg_cost=0),
        _make_venue(id="2", category="food", neighborhood="Cubbon Park", avg_cost=450),
    ]
    walkable_cost = estimate_cost(same_nb, budget_limit=1000)
    assert walkable_cost.transit_hops == 0
    assert walkable_cost.local_transit == 0.0
    assert walkable_cost.total == 450.0
    assert walkable_cost.within_budget is True

    cross_nb = [
        _make_venue(id="1", category="walk", neighborhood="Cubbon Park", avg_cost=0),
        _make_venue(id="2", category="food", neighborhood="Indiranagar", avg_cost=550),
        _make_venue(id="3", category="music", neighborhood="Jayanagar", avg_cost=300),
    ]
    hop_cost = estimate_cost(cross_nb, budget_limit=1000)
    assert hop_cost.transit_hops == 2
    assert hop_cost.local_transit == 300.0
    assert hop_cost.total == 1150.0
    assert hop_cost.within_budget is False
    assert hop_cost.overage == 150.0


def test_validate_plan_passes_valid_bangalore_plan() -> None:
    prefs = ParsedPreferences(
        city="Bangalore",
        budget=2000,
        available_minutes=240,
        energy_level="low",
        dietary_preferences=["vegetarian"],
        avoid_crowds=True,
    )
    stops = [
        _make_venue(
            id="w1",
            name="Cubbon Park Walk",
            category="walk",
            neighborhood="Cubbon Park",
            avg_cost=0,
            duration=60,
        ),
        _make_venue(
            id="f1",
            name="Green Theory",
            category="food",
            neighborhood="Cubbon Park",
            avg_cost=650,
            dietary_tags=["vegetarian", "vegan"],
            duration=75,
        ),
        _make_venue(
            id="m1",
            name="Atta Galatta Acoustic",
            category="music",
            neighborhood="Indiranagar",
            avg_cost=300,
            duration=65,
        ),
    ]
    result = validate_plan(stops, prefs)
    assert result.valid is True
    assert result.issues == []
    assert result.total_time_minutes == 220  # 200 mins + 1 hop (20 mins)
    assert result.cost_breakdown is not None
    assert result.cost_breakdown.total == 1100.0  # 0 + 650 + 300 + 150 transit


def test_validate_plan_catches_over_budget() -> None:
    prefs = ParsedPreferences(city="Bangalore", budget=500, available_minutes=240)
    stops = [
        _make_venue(id="f1", category="food", neighborhood="Indiranagar", avg_cost=650),
    ]
    result = validate_plan(stops, prefs)
    assert result.valid is False
    assert any("exceeds budget" in issue for issue in result.issues)


def test_validate_plan_catches_over_time() -> None:
    prefs = ParsedPreferences(city="Bangalore", budget=2000, available_minutes=120)
    stops = [
        _make_venue(id="1", neighborhood="Cubbon Park", duration=70),
        _make_venue(id="2", neighborhood="Indiranagar", duration=60),
    ]
    # 70 + 60 + 20 transit = 150 > 120
    result = validate_plan(stops, prefs)
    assert result.valid is False
    assert any("exceeds available window" in issue for issue in result.issues)


def test_validate_plan_catches_crowd_and_energy_mismatch() -> None:
    prefs = ParsedPreferences(
        city="Bangalore",
        budget=2000,
        available_minutes=240,
        energy_level="low",
        avoid_crowds=True,
    )
    stops = [
        _make_venue(
            id="loud",
            name="100ft Road Brewpub",
            category="music",
            neighborhood="Indiranagar",
            avg_cost=1200,
            crowd_level="high",
            energy_level="high",
        )
    ]
    result = validate_plan(stops, prefs)
    assert result.valid is False
    assert any("high crowd" in issue for issue in result.issues)
    assert any("high-energy" in issue for issue in result.issues)


def test_validate_plan_catches_dietary_violation() -> None:
    prefs = ParsedPreferences(
        city="Bangalore",
        budget=2000,
        available_minutes=240,
        dietary_preferences=["vegetarian"],
    )
    stops = [
        _make_venue(
            id="nonveg",
            name="BBQ Grill",
            category="food",
            neighborhood="Indiranagar",
            avg_cost=800,
            dietary_tags=[],
        )
    ]
    result = validate_plan(stops, prefs)
    assert result.valid is False
    assert any("vegetarian" in issue for issue in result.issues)


def test_validate_plan_catches_excessive_neighborhood_scatter() -> None:
    prefs = ParsedPreferences(city="Bangalore", budget=3000, available_minutes=240)
    stops = [
        _make_venue(id="1", neighborhood="Cubbon Park", duration=40, avg_cost=0),
        _make_venue(id="2", neighborhood="Indiranagar", duration=40, avg_cost=200),
        _make_venue(id="3", neighborhood="Jayanagar", duration=40, avg_cost=200),
    ]
    result = validate_plan(stops, prefs)
    assert result.valid is False
    assert any("neighborhoods" in issue for issue in result.issues)


def test_curated_venues_lookup_and_archetype_fallback() -> None:
    blr = get_curated_venues_for_city("Bengaluru")
    assert len(blr) >= 10
    assert all(v.city == "Bangalore" for v in blr)

    unknown = get_curated_venues_for_city("Pune")
    assert len(unknown) >= 3
    assert all(v.is_archetype is True and v.city == "Pune" for v in unknown)


def test_cohere_settings_and_chat_cohere_instantiation(monkeypatch: pytest.MonkeyPatch) -> None:
    s1 = Settings(llm_api_key="test-key", llm_model="gpt-4o-mini")
    assert s1.effective_cohere_api_key == "test-key"
    assert s1.effective_cohere_model == "command-a-03-2025"

    s2 = Settings(cohere_api_key="cohere-key", llm_model="command-r-plus-08-2024")
    assert s2.effective_cohere_api_key == "cohere-key"
    assert s2.effective_cohere_model == "command-r-plus-08-2024"

    monkeypatch.setattr("app.agent.llm.get_settings", lambda: s1)
    llm = get_chat_cohere()
    assert llm is not None
    assert llm.model == "command-a-03-2025"


@pytest.mark.asyncio
async def test_parse_uses_chatcohere_structured_output(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_invoke_structured_output(**kwargs):
        return LLMExtractedPreferences(
            city="Bangalore",
            budget=1800.0,
            available_time="4 hours",
            mood="tired",
            interests=["books", "coffee"],
            constraints=["vegetarian"],
        )

    monkeypatch.setattr(
        "app.agent.tools.parse_preferences.invoke_structured_output",
        fake_invoke_structured_output,
    )
    prefs = await parse_user_preferences(
        PlannerInput(raw_text="Looking for a quiet veg afternoon around bookstores"),
        use_llm=True,
    )
    assert prefs.needs_clarification is False
    assert prefs.city == "Bangalore"
    assert prefs.budget == 1800.0
    assert prefs.available_minutes == 240
    assert prefs.energy_level == "low"
    assert "vegetarian" in prefs.dietary_preferences


@pytest.mark.asyncio
async def test_duration_only_does_not_assume_4pm_start_time() -> None:
    prefs = await parse_user_preferences(
        PlannerInput(
            city="Bangalore",
            budget=2000,
            available_time="4 hours",
        ),
        use_llm=False,
    )
    assert prefs.available_minutes == 240
    assert prefs.start_hour is None

    explicit = await parse_user_preferences(
        PlannerInput(
            city="Bangalore",
            budget=2000,
            available_time="4 hours",
            start_time="10:30",
        ),
        use_llm=False,
    )
    assert explicit.start_hour == 10
    assert explicit.start_minute == 30

    freetext = await parse_user_preferences(
        PlannerInput(
            raw_text="In Mumbai with 1500 rupees and 4 hours starting at 11am, want coffee and art",
        ),
        use_llm=False,
    )
    assert freetext.start_hour == 11
    assert freetext.start_minute == 0
