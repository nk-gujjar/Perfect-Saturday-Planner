"""Async agent orchestrator with tool execution, self-correction, and SSE streaming."""

import asyncio
import time
from typing import AsyncGenerator, Dict, List, Optional

from app.agent.llm import invoke_structured_output
from app.agent.prompts import LLMStopSelection, SELECTION_SYSTEM_PROMPT
from app.agent.schemas import (
    ParsedPreferences,
    PlannerInput,
    TraceEvent,
    ValidationResult,
    VenueCandidate,
)
from app.agent.tools.estimate_cost import estimate_cost
from app.agent.tools.generate_final_plan import generate_final_plan
from app.agent.tools.get_activities import (
    get_activity_options,
    select_low_cost_fallback_candidates,
)
from app.agent.tools.get_food_options import get_food_options
from app.agent.tools.osm_client import geocode_city
from app.agent.tools.parse_preferences import parse_user_preferences
from app.agent.tools.validate_plan import validate_plan


def _sse_frame(event: TraceEvent) -> str:
    return f"data: {event.model_dump_json()}\n\n"


def _summarize_prefs(prefs: ParsedPreferences) -> str:
    parts = [
        prefs.city or "Unknown city",
        f"₹{prefs.budget:.0f}" if prefs.budget is not None else "No budget",
        f"{prefs.available_minutes}m" if prefs.available_minutes else "No duration",
        f"{prefs.energy_level} energy",
    ]
    if prefs.dietary_preferences:
        parts.append("/".join(prefs.dietary_preferences))
    if prefs.avoid_crowds:
        parts.append("no crowds")
    return " • ".join(parts)


def _deterministic_select_stops(
    prefs: ParsedPreferences,
    activities: List[VenueCandidate],
    foods: List[VenueCandidate],
    strict_fit: bool = False,
) -> List[VenueCandidate]:
    """Select 2-3 interest-matched, neighborhood-clustered stops."""
    all_pool = activities + foods
    if not all_pool:
        return []

    budget = prefs.budget if prefs.budget is not None else 2000.0
    max_mins = prefs.available_minutes if prefs.available_minutes is not None else 240

    # Group by neighborhood to find strongest anchor cluster
    by_nb: Dict[str, List[VenueCandidate]] = {}
    for v in all_pool:
        by_nb.setdefault(v.neighborhood, []).append(v)

    def _cluster_score(items: List[VenueCandidate]) -> tuple[int, int, float]:
        has_food = 1 if any(i.category == "food" for i in items) else 0
        has_act = 1 if any(i.category != "food" for i in items) else 0
        pref_set = {i.lower() for i in prefs.interests}
        interest_hits = sum(
            1 for v in items if (pref_set & {t.lower() for t in v.interests}) or v.category in pref_set
        )
        min_total = min((v.avg_cost for v in items), default=0.0)
        return (-(has_food + has_act), -interest_hits, min_total)

    ranked_nbs = sorted(by_nb.keys(), key=lambda nb: _cluster_score(by_nb[nb]))

    # Candidate ordering: anchor neighborhood first, then next best
    ordered_acts = sorted(
        activities,
        key=lambda a: (
            0 if ranked_nbs and a.neighborhood == ranked_nbs[0] else 1,
            a.avg_cost if strict_fit else 0.0,
        ),
    )
    ordered_foods = sorted(
        foods,
        key=lambda f: (
            0 if ranked_nbs and f.neighborhood == ranked_nbs[0] else 1,
            f.avg_cost if strict_fit else 0.0,
        ),
    )

    chosen: List[VenueCandidate] = []
    # Pick 1 walk/activity, 1 food, and optionally 1 music/secondary activity
    walks = [a for a in ordered_acts if a.category == "walk"]
    others = [a for a in ordered_acts if a.category != "walk"]

    if walks:
        chosen.append(walks[0])
    elif others:
        chosen.append(others[0])

    if ordered_foods:
        # Prefer food in same neighborhood as first stop
        if chosen:
            nb0 = chosen[0].neighborhood.lower()
            same_nb_food = [f for f in ordered_foods if f.neighborhood.lower() == nb0]
            chosen.append(same_nb_food[0] if same_nb_food else ordered_foods[0])
        else:
            chosen.append(ordered_foods[0])

    for extra in others:
        if extra.id in {c.id for c in chosen}:
            continue
        candidate_list = chosen + [extra]
        if strict_fit:
            if validate_plan(candidate_list, prefs).valid:
                chosen.append(extra)
                break
        else:
            # Keep within reasonable time/neighborhood count for initial proposal
            total_mins = sum(c.typical_duration_minutes for c in candidate_list)
            distinct_nbs = {c.neighborhood.lower() for c in candidate_list}
            if total_mins <= max_mins and len(distinct_nbs) <= 2:
                chosen.append(extra)
                break

    if strict_fit and chosen and not validate_plan(chosen, prefs).valid:
        # Try trimming to 2 cheapest valid stops
        for act in ordered_acts:
            for food in ordered_foods:
                pair = [act, food]
                if validate_plan(pair, prefs).valid:
                    return pair
        for act in ordered_acts:
            if validate_plan([act], prefs).valid:
                return [act]

    return chosen


async def _propose_candidate_sequence(
    prefs: ParsedPreferences,
    activities: List[VenueCandidate],
    foods: List[VenueCandidate],
    revision_issues: Optional[List[str]] = None,
) -> List[VenueCandidate]:
    """Use ChatCohere to propose 2-4 stops from retrieved pool, with deterministic fallback."""
    pool = activities + foods
    by_id = {v.id: v for v in pool}

    if pool:
        prompt_context = {
            "city": prefs.city,
            "budget": prefs.budget,
            "available_minutes": prefs.available_minutes,
            "energy_level": prefs.energy_level,
            "interests": prefs.interests,
            "dietary_preferences": prefs.dietary_preferences,
            "avoid_crowds": prefs.avoid_crowds,
            "revision_issues_to_fix": revision_issues or [],
            "candidates": [
                {
                    "id": v.id,
                    "name": v.name,
                    "category": v.category,
                    "neighborhood": v.neighborhood,
                    "avg_cost": v.avg_cost,
                    "crowd_level": v.crowd_level,
                    "energy_level": v.energy_level,
                    "dietary_tags": v.dietary_tags,
                    "duration_minutes": v.typical_duration_minutes,
                    "interests": v.interests,
                }
                for v in pool[:16]
            ],
        }
        llm_choice = await invoke_structured_output(
            system_prompt=SELECTION_SYSTEM_PROMPT,
            user_prompt=f"Select 2 to 4 stops for this user:\n{prompt_context}",
            schema=LLMStopSelection,
            temperature=0.1,
        )
        if llm_choice and llm_choice.selected_ids:
            picked = [by_id[vid] for vid in llm_choice.selected_ids if vid in by_id]
            # Deduplicate while preserving order
            deduped: List[VenueCandidate] = []
            seen = set()
            for item in picked:
                if item.id not in seen:
                    seen.add(item.id)
                    deduped.append(item)
            if len(deduped) >= 2:
                return deduped[:4]

    return _deterministic_select_stops(
        prefs=prefs,
        activities=activities,
        foods=foods,
        strict_fit=bool(revision_issues),
    )


async def run_planner_stream(payload: PlannerInput) -> AsyncGenerator[str, None]:
    """Execute the multi-tool Saturday planner loop and yield real-time SSE frames."""
    try:
        # Step 1: Parse & validate user preferences
        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=1,
                tool="parse_user_preferences",
                status="running",
                message="Parsing your city, budget, available window, mood, and constraints...",
            )
        )
        t0 = time.perf_counter()
        prefs = await parse_user_preferences(payload)
        dur_ms = int((time.perf_counter() - t0) * 1000)

        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=1,
                tool="parse_user_preferences",
                status="done",
                duration_ms=dur_ms,
                summary=_summarize_prefs(prefs),
            )
        )

        if prefs.needs_clarification:
            yield _sse_frame(
                TraceEvent(
                    type="clarify",
                    questions=prefs.clarifying_questions,
                    message="Need a couple of quick details before building your Saturday plan.",
                )
            )
            return

        # Step 2: Parallel fetch (Activities + Weather & Food Options)
        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=2,
                tool="get_activity_options",
                status="running",
                message=f"Fetching Saturday activities, parks, and weather for {prefs.city}...",
            )
        )
        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=3,
                tool="get_food_options",
                status="running",
                message=f"Searching {'/'.join(prefs.dietary_preferences) or 'local'} dining spots within budget...",
            )
        )

        t1 = time.perf_counter()
        geo, geo_err = await geocode_city(prefs.city or "Bangalore")
        act_res, food_res = await asyncio.gather(
            get_activity_options(prefs, geo=geo),
            get_food_options(prefs, geo=geo),
        )
        fetch_ms = int((time.perf_counter() - t1) * 1000)

        act_notes = ([geo_err] if geo_err else []) + act_res.trace_notes
        live_act_count = sum(1 for c in act_res.candidates if c.source == "osm_live")
        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=2,
                tool="get_activity_options",
                status="warning" if act_res.used_fallback and live_act_count == 0 else "done",
                duration_ms=fetch_ms,
                summary=(
                    f"Found {len(act_res.candidates)} activities ({live_act_count} live OSM)"
                    + (f" • {act_res.weather_context}" if act_res.weather_context else "")
                ),
                message="; ".join(dict.fromkeys(act_notes)) if act_notes else None,
            )
        )

        live_food_count = sum(1 for c in food_res.candidates if c.source == "osm_live")
        food_notes = food_res.trace_notes
        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=3,
                tool="get_food_options",
                status="warning" if food_res.used_fallback and live_food_count == 0 else "done",
                duration_ms=fetch_ms,
                summary=f"Found {len(food_res.candidates)} food spots ({live_food_count} live OSM)",
                message="; ".join(dict.fromkeys(food_notes)) if food_notes else None,
            )
        )

        # Step 3: Propose initial candidate stops
        selected_stops = await _propose_candidate_sequence(
            prefs=prefs,
            activities=act_res.candidates,
            foods=food_res.candidates,
        )

        # Step 4: Estimate Cost & Validate Plan
        t2 = time.perf_counter()
        budget_limit = prefs.budget if prefs.budget is not None else 0.0
        cost = estimate_cost(selected_stops, budget_limit=budget_limit)
        validation: ValidationResult = validate_plan(selected_stops, prefs)
        val_ms = int((time.perf_counter() - t2) * 1000)

        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=4,
                tool="estimate_cost",
                status="done" if cost.within_budget else "warning",
                duration_ms=val_ms,
                summary=(
                    f"Estimated ₹{cost.total:.0f} / ₹{cost.budget_limit:.0f} "
                    f"(Food ₹{cost.food:.0f} • Activities ₹{cost.activities:.0f} • Transit ₹{cost.local_transit:.0f})"
                ),
            )
        )

        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=5,
                tool="validate_plan",
                status="done" if validation.valid else "warning",
                duration_ms=val_ms,
                summary=(
                    f"Verified {len(selected_stops)} stops ({validation.total_time_minutes} mins)"
                    if validation.valid
                    else "Constraint violation detected — triggering self-correction"
                ),
                message="; ".join(validation.issues) if not validation.valid else None,
            )
        )

        fallback_reason: Optional[str] = None

        # Step 5: Self-correction loop (1 retry -> Graceful Fallback Mode)
        if not validation.valid:
            t_retry = time.perf_counter()
            revised_stops = await _propose_candidate_sequence(
                prefs=prefs,
                activities=act_res.candidates,
                foods=food_res.candidates,
                revision_issues=validation.issues,
            )
            revised_validation = validate_plan(revised_stops, prefs)
            retry_ms = int((time.perf_counter() - t_retry) * 1000)

            if revised_validation.valid:
                selected_stops = revised_stops
                validation = revised_validation
                yield _sse_frame(
                    TraceEvent(
                        type="trace",
                        step=5,
                        tool="validate_plan",
                        status="done",
                        duration_ms=retry_ms,
                        summary=(
                            f"Self-correction succeeded: ₹{validation.cost_breakdown.total:.0f} "
                            f"and {validation.total_time_minutes} mins"
                            if validation.cost_breakdown
                            else "Self-correction succeeded"
                        ),
                    )
                )
            else:
                # Activate Graceful Low-Cost Fallback Mode
                fallback_stops = select_low_cost_fallback_candidates(
                    prefs=prefs,
                    activities=act_res.candidates,
                    foods=food_res.candidates,
                )
                if not fallback_stops:
                    # Ultimate zero-cost safe park walk
                    zero_cost = [a for a in act_res.candidates if a.avg_cost <= budget_limit]
                    if zero_cost:
                        fallback_stops = [zero_cost[0]]

                selected_stops = fallback_stops or selected_stops[:1]
                validation = validate_plan(selected_stops, prefs)
                fallback_reason = (
                    f"Activated low-cost fallback mode because original constraints "
                    f"({'; '.join(revised_validation.issues)}) could not fit within ₹{budget_limit:.0f} "
                    f"or {prefs.available_minutes} mins."
                )
                yield _sse_frame(
                    TraceEvent(
                        type="trace",
                        step=5,
                        tool="validate_plan",
                        status="warning",
                        duration_ms=retry_ms,
                        summary="Switched to Graceful Low-Cost Fallback Mode (free park + budget dining)",
                        message=fallback_reason,
                    )
                )

        # Step 6: Generate Final Plan
        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=6,
                tool="generate_final_plan",
                status="running",
                message="Synthesizing time slots, fit reasons, and honest trade-offs...",
            )
        )
        t3 = time.perf_counter()
        final_plan = await generate_final_plan(
            prefs=prefs,
            selected_stops=selected_stops,
            validation=validation,
            weather_context=act_res.weather_context,
            fallback_reason=fallback_reason,
        )
        gen_ms = int((time.perf_counter() - t3) * 1000)

        yield _sse_frame(
            TraceEvent(
                type="trace",
                step=6,
                tool="generate_final_plan",
                status="done",
                duration_ms=gen_ms,
                summary=f"Ready ({len(final_plan.stops)} stops • status: {final_plan.status})",
            )
        )

        yield _sse_frame(TraceEvent(type="final", plan=final_plan))
    except Exception as exc:
        yield _sse_frame(
            TraceEvent(
                type="error",
                status="error",
                message=f"Planner failed unexpectedly: {exc}",
            )
        )
