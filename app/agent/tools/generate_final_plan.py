"""Tool 6: Synthesize time-slotted FinalPlan with fit reasons and honest trade-offs."""

from datetime import datetime, timedelta
from typing import Dict, List, Optional

from app.agent.llm import invoke_structured_output
from app.agent.prompts import LLMPlanSynthesis, SYNTHESIS_SYSTEM_PROMPT
from app.agent.schemas import (
    FinalPlan,
    ParsedPreferences,
    PlanStop,
    ValidationResult,
    VenueCandidate,
)
from app.agent.tools.validate_plan import DEFAULT_TRANSIT_MINUTES_PER_HOP


def _format_time_slot(start_dt: datetime, duration_minutes: int) -> tuple[str, datetime]:
    end_dt = start_dt + timedelta(minutes=duration_minutes)

    def _fmt(dt: datetime) -> str:
        hour_12 = dt.hour % 12 or 12
        ampm = "AM" if dt.hour < 12 else "PM"
        return f"{hour_12}:{dt.minute:02d} {ampm}"

    return f"{_fmt(start_dt)} - {_fmt(end_dt)}", end_dt


def _format_relative_slot(start_minutes: int, duration_minutes: int) -> tuple[str, int]:
    end_minutes = start_minutes + duration_minutes

    def _fmt_rel(total_mins: int) -> str:
        hours, mins = divmod(total_mins, 60)
        return f"{hours}h {mins:02d}m"

    return f"{_fmt_rel(start_minutes)} – {_fmt_rel(end_minutes)}", end_minutes


def _default_why_it_fits(venue: VenueCandidate, prefs: ParsedPreferences) -> str:
    reasons: List[str] = []
    if prefs.energy_level == "low" and venue.energy_level == "low":
        reasons.append("matches your low-energy mood with an unhurried pace")
    if prefs.avoid_crowds and venue.crowd_level == "low":
        reasons.append("keeps crowds minimal")
    if venue.category == "food" and prefs.dietary_preferences:
        reasons.append(f"offers verified {'/'.join(prefs.dietary_preferences)} options")
    matched = [i for i in prefs.interests if i.lower() in {t.lower() for t in venue.interests} or i.lower() == venue.category]
    if matched:
        reasons.append(f"hits your interest in {', '.join(matched)}")

    if reasons:
        joined = "; ".join(reasons)
        return f"{venue.description} Fits because it {joined}."
    return venue.description or f"Well-paced {venue.category} stop in {venue.neighborhood}."


def _default_trade_off_note(
    venue: VenueCandidate,
    prev_neighborhood: Optional[str],
) -> Optional[str]:
    notes: List[str] = []
    if prev_neighborhood and prev_neighborhood.lower() != venue.neighborhood.lower():
        notes.append(f"~20-min auto hop from {prev_neighborhood} (₹150 buffer)")
    elif prev_neighborhood:
        notes.append(f"Walkable within {venue.neighborhood} (₹0 transit)")
    if venue.crowd_level == "medium":
        notes.append("moderately busy on weekends—arrive earlier in the slot for quieter seating")
    return "; ".join(notes) if notes else None


def _build_default_synthesis(
    prefs: ParsedPreferences,
    stops: List[VenueCandidate],
    validation: ValidationResult,
    fallback_reason: Optional[str],
) -> tuple[str, List[str]]:
    city = prefs.city or "your city"
    neighborhoods = ", ".join(validation.distinct_neighborhoods) or "one pocket"
    cost = validation.cost_breakdown

    if fallback_reason:
        summary = (
            f"Built a low-cost fallback Saturday plan in {city} ({neighborhoods}) "
            f"keeping total estimated spend at ₹{cost.total:.0f} within your ₹{cost.budget_limit:.0f} budget."
            if cost
            else f"Built a low-cost fallback Saturday plan in {city}."
        )
    else:
        summary = (
            f"A relaxed, {len(stops)}-stop Saturday plan in {city} clustered around {neighborhoods}, "
            f"taking ~{validation.total_time_minutes} mins and an estimated ₹{cost.total:.0f} "
            f"(within your ₹{cost.budget_limit:.0f} budget)."
            if cost
            else f"A relaxed, {len(stops)}-stop Saturday plan in {city} clustered around {neighborhoods}."
        )

    trade_offs: List[str] = []
    if prefs.avoid_crowds or prefs.energy_level == "low":
        trade_offs.append(
            "Skipped high-energy pubs and peak-queue dining spots in favor of quieter, low-stimulation venues."
        )
    if len(validation.distinct_neighborhoods) <= 1:
        trade_offs.append(
            "Clustered all stops in a single neighborhood to eliminate cross-city traffic and ₹150+ transit hops."
        )
    else:
        trade_offs.append(
            f"Limited movement to {len(validation.distinct_neighborhoods)} nearby neighborhoods with a "
            f"{validation.transit_buffer_minutes}-minute transit buffer."
        )
    if cost and cost.budget_limit > cost.total:
        trade_offs.append(
            f"Left ₹{cost.budget_limit - cost.total:.0f} under your ceiling as a buffer for tips or extra coffee."
        )
    if fallback_reason:
        trade_offs.append(fallback_reason)

    return summary, trade_offs


async def generate_final_plan(
    prefs: ParsedPreferences,
    selected_stops: List[VenueCandidate],
    validation: ValidationResult,
    weather_context: Optional[str] = None,
    fallback_reason: Optional[str] = None,
    start_hour: Optional[int] = None,
) -> FinalPlan:
    """Synthesize final time-slotted itinerary via ChatCohere with deterministic fallback copy."""
    prompt_payload = {
        "city": prefs.city,
        "mood": prefs.mood,
        "energy_level": prefs.energy_level,
        "interests": prefs.interests,
        "constraints": prefs.constraints,
        "dietary_preferences": prefs.dietary_preferences,
        "avoid_crowds": prefs.avoid_crowds,
        "weather_context": weather_context,
        "fallback_reason": fallback_reason,
        "cost_breakdown": validation.cost_breakdown.model_dump() if validation.cost_breakdown else None,
        "stops": [
            {
                "venue_id": s.id,
                "name": s.name,
                "category": s.category,
                "neighborhood": s.neighborhood,
                "avg_cost": s.avg_cost,
                "crowd_level": s.crowd_level,
                "duration_minutes": s.typical_duration_minutes,
                "description": s.description,
            }
            for s in selected_stops
        ],
    }

    llm_synthesis = await invoke_structured_output(
        system_prompt=SYNTHESIS_SYSTEM_PROMPT,
        user_prompt=f"Synthesize personalized itinerary explanations for:\n{prompt_payload}",
        schema=LLMPlanSynthesis,
        temperature=0.2,
    )

    llm_notes_by_id: Dict[str, tuple[str, Optional[str]]] = {}
    if llm_synthesis:
        for item in llm_synthesis.stop_notes:
            llm_notes_by_id[item.venue_id] = (item.why_it_fits, item.trade_off_note)

    plan_stops: List[PlanStop] = []
    effective_start_hour = start_hour if start_hour is not None else prefs.start_hour
    cursor = (
        datetime(2026, 12, 19, effective_start_hour, prefs.start_minute)
        if effective_start_hour is not None
        else None
    )
    elapsed_minutes = 0
    prev_neighborhood: Optional[str] = None

    for idx, venue in enumerate(selected_stops, start=1):
        if prev_neighborhood and prev_neighborhood.lower() != venue.neighborhood.lower():
            if cursor is not None:
                cursor += timedelta(minutes=DEFAULT_TRANSIT_MINUTES_PER_HOP)
            else:
                elapsed_minutes += DEFAULT_TRANSIT_MINUTES_PER_HOP

        if cursor is not None:
            time_slot, cursor = _format_time_slot(cursor, venue.typical_duration_minutes)
        else:
            time_slot, elapsed_minutes = _format_relative_slot(
                elapsed_minutes, venue.typical_duration_minutes
            )
        llm_why, llm_trade = llm_notes_by_id.get(venue.id, (None, None))

        plan_stops.append(
            PlanStop(
                order=idx,
                time_slot=time_slot,
                duration_minutes=venue.typical_duration_minutes,
                title=venue.name,
                category=venue.category,
                neighborhood=venue.neighborhood,
                estimated_cost=venue.avg_cost,
                why_it_fits=llm_why or _default_why_it_fits(venue, prefs),
                trade_off_note=llm_trade or _default_trade_off_note(venue, prev_neighborhood),
                source=venue.source,
            )
        )
        prev_neighborhood = venue.neighborhood

    default_summary, default_trade_offs = _build_default_synthesis(
        prefs=prefs,
        stops=selected_stops,
        validation=validation,
        fallback_reason=fallback_reason,
    )

    validation_notes = list(validation.warnings)
    if validation.valid:
        validation_notes.append(
            f"All constraints verified ({validation.total_time_minutes} mins total across "
            f"{len(validation.distinct_neighborhoods)} neighborhood(s))."
        )
    else:
        validation_notes.extend(validation.issues)

    return FinalPlan(
        status="fallback" if fallback_reason else "success",
        summary=(llm_synthesis.summary if llm_synthesis and llm_synthesis.summary else default_summary),
        weather_context=weather_context,
        stops=plan_stops,
        cost_breakdown=validation.cost_breakdown,
        validation_notes=validation_notes,
        trade_offs=(
            llm_synthesis.trade_offs
            if llm_synthesis and llm_synthesis.trade_offs
            else default_trade_offs
        ),
        fallback_reason=fallback_reason,
    )
