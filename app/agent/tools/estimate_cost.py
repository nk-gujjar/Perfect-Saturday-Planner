"""Tool 4: Deterministic cost calculator for food, activities, and intra-city transit."""

from typing import Sequence, Union

from app.agent.schemas import CostBreakdown, PlanStop, VenueCandidate

DEFAULT_TRANSIT_COST_PER_HOP = 150.0  # INR short auto/cab hop between neighborhoods


def _get_stop_cost(item: Union[VenueCandidate, PlanStop]) -> float:
    if isinstance(item, VenueCandidate):
        return float(item.avg_cost)
    return float(item.estimated_cost)


def estimate_cost(
    stops: Sequence[Union[VenueCandidate, PlanStop]],
    budget_limit: float,
    transit_cost_per_hop: float = DEFAULT_TRANSIT_COST_PER_HOP,
) -> CostBreakdown:
    """Deterministically sum food, activity, and neighborhood-hop transit costs."""
    food_total = 0.0
    activities_total = 0.0
    transit_hops = 0

    prev_neighborhood: str | None = None

    for stop in stops:
        if stop.category == "buffer":
            continue

        cost = _get_stop_cost(stop)
        if stop.category == "food":
            food_total += cost
        else:
            activities_total += cost

        neighborhood = stop.neighborhood.strip().lower()
        if prev_neighborhood is not None and neighborhood != prev_neighborhood:
            transit_hops += 1
        prev_neighborhood = neighborhood

    local_transit = round(transit_hops * transit_cost_per_hop, 2)
    total = round(food_total + activities_total + local_transit, 2)
    overage = round(max(0.0, total - budget_limit), 2)

    return CostBreakdown(
        food=round(food_total, 2),
        activities=round(activities_total, 2),
        local_transit=local_transit,
        total=total,
        budget_limit=round(budget_limit, 2),
        within_budget=total <= budget_limit,
        overage=overage,
        transit_hops=transit_hops,
    )
