"""Tool 5: Deterministic plan validator enforcing budget, time, dietary, crowd, and cluster rules."""

from typing import List, Sequence, Union

from app.agent.schemas import ParsedPreferences, PlanStop, ValidationResult, VenueCandidate
from app.agent.tools.estimate_cost import DEFAULT_TRANSIT_COST_PER_HOP, estimate_cost

DEFAULT_TRANSIT_MINUTES_PER_HOP = 20


def _get_duration(item: Union[VenueCandidate, PlanStop]) -> int:
    if isinstance(item, VenueCandidate):
        return item.typical_duration_minutes
    return item.duration_minutes


def validate_plan(
    stops: Sequence[Union[VenueCandidate, PlanStop]],
    prefs: ParsedPreferences,
    transit_minutes_per_hop: int = DEFAULT_TRANSIT_MINUTES_PER_HOP,
    transit_cost_per_hop: float = DEFAULT_TRANSIT_COST_PER_HOP,
) -> ValidationResult:
    """Validate candidate stops against budget, time, dietary, crowd/energy, and clustering rules."""
    issues: List[str] = []
    warnings: List[str] = []

    if not stops:
        return ValidationResult(
            valid=False,
            issues=["Plan has no stops."],
        )

    budget_limit = prefs.budget if prefs.budget is not None else 0.0
    cost_breakdown = estimate_cost(
        stops=stops,
        budget_limit=budget_limit,
        transit_cost_per_hop=transit_cost_per_hop,
    )

    if prefs.budget is not None and not cost_breakdown.within_budget:
        issues.append(
            f"Total estimated cost ({cost_breakdown.total:.0f}) exceeds budget "
            f"({cost_breakdown.budget_limit:.0f}) by {cost_breakdown.overage:.0f}."
        )

    total_duration_minutes = sum(_get_duration(stop) for stop in stops)
    transit_buffer_minutes = cost_breakdown.transit_hops * transit_minutes_per_hop
    total_time_minutes = total_duration_minutes + transit_buffer_minutes

    if prefs.available_minutes is not None and total_time_minutes > prefs.available_minutes:
        issues.append(
            f"Total time ({total_time_minutes} mins including {transit_buffer_minutes} mins transit) "
            f"exceeds available window ({prefs.available_minutes} mins)."
        )

    distinct_neighborhoods: List[str] = []
    seen_neighborhoods = set()

    for stop in stops:
        if stop.category != "buffer":
            nb_clean = stop.neighborhood.strip()
            nb_key = nb_clean.lower()
            if nb_clean and nb_key not in seen_neighborhoods:
                seen_neighborhoods.add(nb_key)
                distinct_neighborhoods.append(nb_clean)

        if isinstance(stop, VenueCandidate):
            # Dietary check for food venues
            if stop.category == "food" and prefs.dietary_preferences:
                tags_lower = {tag.lower() for tag in stop.dietary_tags}
                if "vegan" in prefs.dietary_preferences and "vegan" not in tags_lower:
                    issues.append(
                        f"'{stop.name}' does not match vegan dietary constraint."
                    )
                elif (
                    "vegetarian" in prefs.dietary_preferences
                    and not ({"vegetarian", "vegan"} & tags_lower)
                ):
                    issues.append(
                        f"'{stop.name}' does not match vegetarian dietary constraint."
                    )

            # Crowd avoidance check
            if prefs.avoid_crowds and stop.crowd_level == "high":
                issues.append(
                    f"'{stop.name}' has high crowd levels, violating avoid-crowds constraint."
                )

            # Low-energy / tired mood check
            if prefs.energy_level == "low" and stop.energy_level == "high":
                issues.append(
                    f"'{stop.name}' is high-energy, which mismatches your low-energy/tired mood."
                )

    # Geographic clustering check: avoid city-wide hopping in short windows
    if len(distinct_neighborhoods) > 2:
        if prefs.available_minutes is not None and prefs.available_minutes <= 300:
            issues.append(
                f"Stops span {len(distinct_neighborhoods)} neighborhoods "
                f"({', '.join(distinct_neighborhoods)}), causing excessive transit for a "
                f"{prefs.available_minutes}-minute window."
            )
        else:
            warnings.append(
                f"Plan spans {len(distinct_neighborhoods)} neighborhoods; consider clustering closer together."
            )

    return ValidationResult(
        valid=len(issues) == 0,
        issues=issues,
        warnings=warnings,
        total_duration_minutes=total_duration_minutes,
        transit_buffer_minutes=transit_buffer_minutes,
        total_time_minutes=total_time_minutes,
        distinct_neighborhoods=distinct_neighborhoods,
        cost_breakdown=cost_breakdown,
    )
