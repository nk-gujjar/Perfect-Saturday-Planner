"""Prompts and structured output schemas for LangChain ChatCohere reasoning steps."""

from typing import List, Optional
from pydantic import BaseModel, Field


class LLMStopSelection(BaseModel):
    """Structured selection of 2-4 candidate venue IDs proposed by ChatCohere."""

    selected_ids: List[str] = Field(
        description="Ordered list of 2 to 4 venue IDs from the provided candidate pool."
    )
    rationale: str = Field(
        description="Brief explanation of why these stops cluster well and fit the user's constraints."
    )


class LLMStopCopy(BaseModel):
    """Per-stop personalized explanation and trade-off note."""

    venue_id: str = Field(description="Exact ID of the venue stop.")
    why_it_fits: str = Field(
        description="1-2 sentence explanation tying the stop to the user's mood, interests, and constraints."
    )
    trade_off_note: Optional[str] = Field(
        description="Honest trade-off note (e.g., quieter pocket vs nightlife, short auto hop), or null."
    )


class LLMPlanSynthesis(BaseModel):
    """Final itinerary narrative synthesis produced by ChatCohere."""

    summary: str = Field(
        description="2-sentence upbeat, realistic summary of the Saturday plan."
    )
    stop_notes: List[LLMStopCopy] = Field(
        description="Personalized explanation and trade-off for each selected stop."
    )
    trade_offs: List[str] = Field(
        description="2-3 honest top-level trade-offs made to respect mood, crowd, time, and budget."
    )


SELECTION_SYSTEM_PROMPT = """You are an expert Saturday city planner.
Select 2 to 4 stops from the provided candidate pool that create a realistic, unhurried Saturday itinerary.
Rules:
1. Only return venue IDs that exist verbatim in the candidate pool.
2. Strictly obey budget, available_minutes (include 20 minutes transit per neighborhood change and ₹150 transit cost per neighborhood hop), dietary preferences, and avoid_crowds.
3. Cluster stops in 1 or at most 2 nearby neighborhoods so the user spends time enjoying places rather than commuting.
4. Balance at least 1 food/coffee stop with 1-2 activity/walk/music stops when candidates allow."""


SYNTHESIS_SYSTEM_PROMPT = """You are a thoughtful local concierge writing a personalized Saturday itinerary.
Rules:
1. Be honest and specific about trade-offs (e.g., choosing a quiet courtyard cafe over a lively pub because the user is tired or avoiding crowds, or keeping a ₹150 transit buffer).
2. Explicitly reference the user's mood, interests, and constraints in each stop's why_it_fits note.
3. Keep each note concise (1-2 sentences) and grounded strictly in the provided venue facts and cost breakdown—never invent prices or venues."""
