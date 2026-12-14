"""Tool 2: Async activity search via Nominatim, Overpass API, Open-Meteo, and curated fallback."""

import asyncio
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.agent.schemas import ParsedPreferences, VenueCandidate
from app.agent.tools.osm_client import (
    GeoLocation,
    extract_neighborhood,
    fetch_saturday_weather,
    geocode_city,
    query_overpass,
)
from app.data.curated_venues import get_curated_venues_for_city


class ActivitySearchResult(BaseModel):
    """Output of get_activity_options including weather and fallback telemetry."""

    candidates: List[VenueCandidate] = Field(default_factory=list)
    weather_context: Optional[str] = None
    is_rainy: bool = False
    used_fallback: bool = False
    trace_notes: List[str] = Field(default_factory=list)


def _map_osm_activity(el: Dict[str, Any], city: str) -> Optional[VenueCandidate]:
    tags = el.get("tags") or {}
    name = tags.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    name = name.strip()

    leisure = tags.get("leisure", "")
    amenity = tags.get("amenity", "")
    shop = tags.get("shop", "")
    tourism = tags.get("tourism", "")

    category = "activity"
    avg_cost = 150.0
    crowd = "low"
    energy = "low"
    indoor_outdoor = "indoor"
    duration = 60
    interests: List[str] = []

    if leisure in {"park", "garden", "nature_reserve"}:
        category = "walk"
        avg_cost = 0.0
        indoor_outdoor = "outdoor"
        interests = ["walks", "nature", "quiet"]
        desc = "Public green space for an unhurried Saturday walk."
    elif shop == "books" or amenity == "library":
        category = "activity"
        avg_cost = 250.0 if shop == "books" else 0.0
        interests = ["books", "quiet", "art"]
        desc = "Independent reading & browsing spot."
    elif amenity in {"music_venue", "theatre"}:
        category = "music"
        avg_cost = 450.0
        crowd = "medium"
        energy = "medium"
        interests = ["music", "culture"]
        desc = "Local music & performance venue."
    elif tourism in {"museum", "gallery"} or amenity == "arts_centre":
        category = "activity"
        avg_cost = 150.0
        interests = ["art", "culture", "quiet"]
        desc = "Calm gallery or cultural exhibition space."
    else:
        return None

    lat = el.get("lat") or (el.get("center") or {}).get("lat")
    lon = el.get("lon") or (el.get("center") or {}).get("lon")
    neighborhood = extract_neighborhood(tags, f"{city} Central")

    return VenueCandidate(
        id=f"osm-{el.get('type', 'node')}-{el.get('id', name[:12])}",
        name=name,
        city=city,
        category=category,  # type: ignore[arg-type]
        neighborhood=neighborhood,
        avg_cost=avg_cost,
        crowd_level=crowd,  # type: ignore[arg-type]
        energy_level=energy,  # type: ignore[arg-type]
        dietary_tags=[],
        indoor_outdoor=indoor_outdoor,  # type: ignore[arg-type]
        typical_duration_minutes=duration,
        interests=interests,
        description=desc,
        source="osm_live",
        lat=float(lat) if lat is not None else None,
        lon=float(lon) if lon is not None else None,
    )


def _build_activity_overpass_query(geo: GeoLocation) -> str:
    bbox = f"{geo.south},{geo.west},{geo.north},{geo.east}"
    return (
        f"[out:json][timeout:5];("
        f'node["leisure"~"park|garden"]["name"]({bbox});'
        f'way["leisure"~"park|garden"]["name"]({bbox});'
        f'node["shop"="books"]["name"]({bbox});'
        f'node["amenity"~"library|arts_centre|music_venue"]["name"]({bbox});'
        f'node["tourism"~"museum|gallery"]["name"]({bbox});'
        f");out center 18;"
    )


def _filter_and_rank_activities(
    candidates: List[VenueCandidate],
    prefs: ParsedPreferences,
    is_rainy: bool,
) -> List[VenueCandidate]:
    pref_interests = {i.lower() for i in prefs.interests}
    filtered: List[VenueCandidate] = []
    seen_names = set()

    for c in candidates:
        if c.category == "food":
            continue
        if prefs.avoid_crowds and c.crowd_level == "high":
            continue
        if prefs.energy_level == "low" and c.energy_level == "high":
            continue
        if is_rainy and c.indoor_outdoor == "outdoor":
            continue

        key = c.name.strip().lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        filtered.append(c)

    def score(v: VenueCandidate) -> Tuple[int, int, float]:
        overlap = len(pref_interests & {i.lower() for i in v.interests})
        category_match = 1 if v.category in pref_interests else 0
        indoor_bonus = 1 if (is_rainy and v.indoor_outdoor == "indoor") else 0
        live_bonus = 1 if v.source == "osm_live" else 0
        # Prefer matching interests, then quiet/low crowd, then lower cost
        return (
            -(overlap * 3 + category_match * 2 + indoor_bonus + live_bonus),
            0 if v.crowd_level == "low" else 1,
            v.avg_cost,
        )

    return sorted(filtered, key=score)


async def get_activity_options(
    prefs: ParsedPreferences,
    geo: Optional[GeoLocation] = None,
) -> ActivitySearchResult:
    """Fetch Saturday activity options from live OSM + Open-Meteo with curated fallback."""
    city = prefs.city or "Bangalore"
    trace_notes: List[str] = []
    used_fallback = False

    if geo is None:
        geo, geo_err = await geocode_city(city)
        if geo_err:
            trace_notes.append(geo_err)
            used_fallback = True

    live_candidates: List[VenueCandidate] = []
    weather_context: Optional[str] = None
    is_rainy = False

    if geo is not None:
        query = _build_activity_overpass_query(geo)
        (elements, osm_err), (weather, weather_err) = await asyncio.gather(
            query_overpass(query),
            fetch_saturday_weather(geo.lat, geo.lon),
        )
        if osm_err:
            trace_notes.append(osm_err)
            used_fallback = True
        if weather_err:
            trace_notes.append(weather_err)
        if weather is not None:
            weather_context = weather.summary
            is_rainy = weather.is_rainy
            if is_rainy:
                trace_notes.append("Rain expected on Saturday — prioritizing indoor activities")

        for el in elements:
            mapped = _map_osm_activity(el, city)
            if mapped is not None:
                live_candidates.append(mapped)

    curated = [v for v in get_curated_venues_for_city(city) if v.category != "food"]

    if len(live_candidates) < 3:
        if not used_fallback:
            trace_notes.append(
                f"Live OSM returned {len(live_candidates)} matching activities — merged curated local spots"
            )
        used_fallback = True
        combined = live_candidates + curated
    else:
        # Keep curated venues available at lower priority for rich neighborhood metadata
        combined = live_candidates + curated

    ranked = _filter_and_rank_activities(combined, prefs, is_rainy=is_rainy)

    # If rainy filter removed everything (edge case), re-include outdoor with a note
    if not ranked and is_rainy:
        ranked = _filter_and_rank_activities(combined, prefs, is_rainy=False)

    return ActivitySearchResult(
        candidates=ranked[:12],
        weather_context=weather_context,
        is_rainy=is_rainy,
        used_fallback=used_fallback,
        trace_notes=trace_notes,
    )


def select_low_cost_fallback_candidates(
    prefs: ParsedPreferences,
    activities: List[VenueCandidate],
    foods: List[VenueCandidate],
) -> List[VenueCandidate]:
    """Select free/ultra-budget stops when normal preferences exceed tight budget/time."""
    budget = prefs.budget if prefs.budget is not None else 0.0
    max_mins = prefs.available_minutes if prefs.available_minutes is not None else 240

    free_or_cheap_acts = sorted(
        [a for a in activities if a.avg_cost <= budget],
        key=lambda v: (v.avg_cost, v.typical_duration_minutes),
    )
    cheap_foods = sorted(
        [f for f in foods if f.avg_cost <= budget],
        key=lambda v: (v.avg_cost, v.typical_duration_minutes),
    )

    # First try finding a 2-stop (activity + food) pair that fits budget and time (prefer same neighborhood)
    best_pair: Optional[List[VenueCandidate]] = None
    best_score: Optional[tuple[int, float, int]] = None
    for act in free_or_cheap_acts:
        for food in cheap_foods:
            same_nb = act.neighborhood.strip().lower() == food.neighborhood.strip().lower()
            hop_cost = 0.0 if same_nb else 150.0
            hop_mins = 0 if same_nb else 20
            total_cost = act.avg_cost + food.avg_cost + hop_cost
            total_mins = act.typical_duration_minutes + food.typical_duration_minutes + hop_mins
            if total_cost <= budget and total_mins <= max_mins:
                candidate_score = (0 if same_nb else 1, total_cost, total_mins)
                if best_score is None or candidate_score < best_score:
                    best_score = candidate_score
                    best_pair = [act, food]

    if best_pair is not None:
        return best_pair

    # Otherwise pick the best single stop fitting budget and time
    for act in free_or_cheap_acts:
        if act.avg_cost <= budget and act.typical_duration_minutes <= max_mins:
            return [act]
    for food in cheap_foods:
        if food.avg_cost <= budget and food.typical_duration_minutes <= max_mins:
            return [food]

    # If tight time window prevented selecting any walk, shorten a free walk to fit available_minutes
    if free_or_cheap_acts and max_mins > 0:
        shortened = free_or_cheap_acts[0].model_copy()
        shortened.typical_duration_minutes = max(15, min(shortened.typical_duration_minutes, max_mins))
        return [shortened]

    return []
