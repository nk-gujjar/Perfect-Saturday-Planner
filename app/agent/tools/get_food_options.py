"""Tool 3: Async food search via Overpass API + dietary/budget-filtered curated dining."""

from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.agent.schemas import ParsedPreferences, VenueCandidate
from app.agent.tools.osm_client import (
    GeoLocation,
    extract_neighborhood,
    geocode_city,
    query_overpass,
)
from app.data.curated_venues import get_curated_venues_for_city


class FoodSearchResult(BaseModel):
    """Output of get_food_options including fallback telemetry."""

    candidates: List[VenueCandidate] = Field(default_factory=list)
    used_fallback: bool = False
    trace_notes: List[str] = Field(default_factory=list)


def _map_osm_food(el: Dict[str, Any], city: str) -> Optional[VenueCandidate]:
    tags = el.get("tags") or {}
    name = tags.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    name = name.strip()

    amenity = tags.get("amenity", "")
    if amenity not in {"cafe", "restaurant", "tea"}:
        return None

    dietary_tags: List[str] = []
    if str(tags.get("diet:vegan", "")).lower() in {"yes", "only"}:
        dietary_tags.extend(["vegan", "vegetarian"])
    elif str(tags.get("diet:vegetarian", "")).lower() in {"yes", "only"}:
        dietary_tags.append("vegetarian")

    avg_cost = 350.0 if amenity in {"cafe", "tea"} else 550.0
    interests = ["food", "coffee"] if amenity in {"cafe", "tea"} else ["food"]
    lat = el.get("lat") or (el.get("center") or {}).get("lat")
    lon = el.get("lon") or (el.get("center") or {}).get("lon")

    return VenueCandidate(
        id=f"osm-food-{el.get('type', 'node')}-{el.get('id', name[:12])}",
        name=name,
        city=city,
        category="food",
        neighborhood=extract_neighborhood(tags, f"{city} Central"),
        avg_cost=avg_cost,
        crowd_level="low" if amenity in {"cafe", "tea"} else "medium",
        energy_level="low",
        dietary_tags=list(dict.fromkeys(dietary_tags)),
        indoor_outdoor="indoor",
        typical_duration_minutes=60,
        interests=interests,
        description=f"Local {amenity} discovered via OpenStreetMap.",
        source="osm_live",
        lat=float(lat) if lat is not None else None,
        lon=float(lon) if lon is not None else None,
    )


def _build_food_overpass_query(geo: GeoLocation, dietary: List[str]) -> str:
    bbox = f"{geo.south},{geo.west},{geo.north},{geo.east}"
    if "vegan" in dietary:
        diet_filter = '["diet:vegan"~"yes|only"]'
    elif "vegetarian" in dietary:
        diet_filter = '["diet:vegetarian"~"yes|only"]'
    else:
        diet_filter = ""

    return (
        f"[out:json][timeout:5];("
        f'node["amenity"~"cafe|restaurant"]{diet_filter}["name"]({bbox});'
        f'way["amenity"~"cafe|restaurant"]{diet_filter}["name"]({bbox});'
        f");out center 18;"
    )


def _matches_dietary(venue: VenueCandidate, dietary: List[str]) -> bool:
    if not dietary:
        return True
    tags = {t.lower() for t in venue.dietary_tags}
    if "vegan" in dietary:
        return "vegan" in tags
    if "vegetarian" in dietary:
        return bool({"vegetarian", "vegan"} & tags)
    return True


def _filter_and_rank_food(
    candidates: List[VenueCandidate],
    prefs: ParsedPreferences,
) -> List[VenueCandidate]:
    pref_interests = {i.lower() for i in prefs.interests}
    budget = prefs.budget
    filtered: List[VenueCandidate] = []
    seen_names = set()

    for c in candidates:
        if c.category != "food":
            continue
        if not _matches_dietary(c, prefs.dietary_preferences):
            continue
        if prefs.avoid_crowds and c.crowd_level == "high":
            continue
        if prefs.energy_level == "low" and c.energy_level == "high":
            continue
        if budget is not None and c.avg_cost > budget:
            continue

        key = c.name.strip().lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        filtered.append(c)

    def score(v: VenueCandidate) -> Tuple[int, int, float]:
        overlap = len(pref_interests & {i.lower() for i in v.interests})
        live_bonus = 1 if v.source == "osm_live" else 0
        return (
            -(overlap * 2 + live_bonus),
            0 if v.crowd_level == "low" else 1,
            v.avg_cost,
        )

    return sorted(filtered, key=score)


async def get_food_options(
    prefs: ParsedPreferences,
    geo: Optional[GeoLocation] = None,
) -> FoodSearchResult:
    """Fetch dietary- and budget-filtered food options from Overpass + curated dining."""
    city = prefs.city or "Bangalore"
    trace_notes: List[str] = []
    used_fallback = False

    if geo is None:
        geo, geo_err = await geocode_city(city)
        if geo_err:
            trace_notes.append(geo_err)
            used_fallback = True

    live_candidates: List[VenueCandidate] = []
    if geo is not None:
        query = _build_food_overpass_query(geo, prefs.dietary_preferences)
        elements, osm_err = await query_overpass(query)
        if osm_err:
            trace_notes.append(osm_err)
            used_fallback = True
        for el in elements:
            mapped = _map_osm_food(el, city)
            if mapped is not None:
                live_candidates.append(mapped)

    curated_food = [v for v in get_curated_venues_for_city(city) if v.category == "food"]

    if len(live_candidates) < 3:
        if not used_fallback:
            trace_notes.append(
                f"Live OSM returned {len(live_candidates)} matching food spots — merged verified curated dining"
            )
        used_fallback = True

    ranked = _filter_and_rank_food(live_candidates + curated_food, prefs)
    return FoodSearchResult(
        candidates=ranked[:10],
        used_fallback=used_fallback,
        trace_notes=trace_notes,
    )
