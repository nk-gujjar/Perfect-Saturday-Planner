"""Pydantic v2 data contracts for inputs, tools, validation, and SSE outputs."""

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class PlannerInput(BaseModel):
    """Unified input payload supporting structured JSON, free-text, and clarifications."""

    city: Optional[str] = None
    budget: Optional[float] = Field(default=None, ge=0)
    available_time: Optional[str] = None
    start_time: Optional[str] = None
    mood: Optional[str] = None
    interests: List[str] = Field(default_factory=list)
    constraints: List[str] = Field(default_factory=list)
    raw_text: Optional[str] = None
    clarifications: Dict[str, str] = Field(default_factory=dict)


class ParsedPreferences(BaseModel):
    """Normalized user preferences produced by parse_user_preferences."""

    city: Optional[str] = None
    budget: Optional[float] = None
    currency: str = "INR"
    available_minutes: Optional[int] = None
    available_time_label: Optional[str] = None
    start_hour: Optional[int] = None
    start_minute: int = 0
    mood: Optional[str] = None
    energy_level: Literal["low", "medium", "high"] = "medium"
    interests: List[str] = Field(default_factory=list)
    constraints: List[str] = Field(default_factory=list)
    dietary_preferences: List[str] = Field(default_factory=list)
    avoid_crowds: bool = False
    needs_clarification: bool = False
    clarifying_questions: List[str] = Field(default_factory=list)
    missing_fields: List[str] = Field(default_factory=list)


class VenueCandidate(BaseModel):
    """A candidate activity, walk, music, or food venue with planning metadata."""

    id: str
    name: str
    city: str
    category: Literal["activity", "food", "walk", "music", "buffer"]
    neighborhood: str
    avg_cost: float = Field(ge=0)
    crowd_level: Literal["low", "medium", "high"] = "medium"
    energy_level: Literal["low", "medium", "high"] = "medium"
    dietary_tags: List[str] = Field(default_factory=list)
    indoor_outdoor: Literal["indoor", "outdoor", "both"] = "both"
    typical_duration_minutes: int = Field(default=60, gt=0)
    interests: List[str] = Field(default_factory=list)
    description: str = ""
    source: Literal["osm_live", "curated_fallback"] = "curated_fallback"
    lat: Optional[float] = None
    lon: Optional[float] = None
    is_archetype: bool = False


class PlanStop(BaseModel):
    """A scheduled stop in the final Saturday itinerary."""

    order: int = Field(ge=1)
    time_slot: str
    duration_minutes: int = Field(gt=0)
    title: str
    category: Literal["activity", "food", "walk", "music", "buffer"]
    neighborhood: str
    estimated_cost: float = Field(ge=0)
    why_it_fits: str
    trade_off_note: Optional[str] = None
    source: Literal["osm_live", "curated_fallback"] = "curated_fallback"


class CostBreakdown(BaseModel):
    """Deterministic cost breakdown across food, activities, and local transit."""

    food: float = Field(ge=0)
    activities: float = Field(ge=0)
    local_transit: float = Field(ge=0)
    total: float = Field(ge=0)
    budget_limit: float = Field(ge=0)
    within_budget: bool
    overage: float = Field(default=0.0, ge=0)
    transit_hops: int = Field(default=0, ge=0)


class ValidationResult(BaseModel):
    """Deterministic validation result for a proposed sequence of stops."""

    valid: bool
    issues: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    total_duration_minutes: int = 0
    transit_buffer_minutes: int = 0
    total_time_minutes: int = 0
    distinct_neighborhoods: List[str] = Field(default_factory=list)
    cost_breakdown: Optional[CostBreakdown] = None


class FinalPlan(BaseModel):
    """Final structured Saturday itinerary returned to the user."""

    status: Literal["success", "fallback", "needs_clarification"]
    clarifying_questions: List[str] = Field(default_factory=list)
    summary: str
    weather_context: Optional[str] = None
    stops: List[PlanStop] = Field(default_factory=list)
    cost_breakdown: Optional[CostBreakdown] = None
    validation_notes: List[str] = Field(default_factory=list)
    trade_offs: List[str] = Field(default_factory=list)
    fallback_reason: Optional[str] = None


class TraceEvent(BaseModel):
    """SSE event emitted by the agent orchestrator."""

    type: Literal["trace", "clarify", "final", "error"]
    step: Optional[int] = None
    tool: Optional[str] = None
    status: Optional[Literal["running", "done", "warning", "error"]] = None
    duration_ms: Optional[int] = None
    message: Optional[str] = None
    summary: Optional[str] = None
    questions: List[str] = Field(default_factory=list)
    plan: Optional[FinalPlan] = None
