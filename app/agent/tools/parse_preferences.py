"""Tool 1: Parse and normalize structured or free-text Saturday planner preferences."""

import re
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.agent.llm import invoke_structured_output
from app.agent.schemas import ParsedPreferences, PlannerInput


class LLMExtractedPreferences(BaseModel):
    """Structured preferences extracted from free-text via ChatCohere."""

    city: Optional[str] = Field(description="City name if mentioned, otherwise null.")
    budget: Optional[float] = Field(description="Numeric budget amount if mentioned, otherwise null.")
    available_time: Optional[str] = Field(description="Available duration string such as '4 hours', otherwise null.")
    mood: Optional[str] = Field(description="User mood or energy level such as 'tired' or 'chill', otherwise null.")
    interests: List[str] = Field(description="List of activity or food interests.")
    constraints: List[str] = Field(description="List of dietary or crowd constraints.")

KNOWN_CITIES = [
    "Bangalore",
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "New Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
    "Kolkata",
    "Jaipur",
    "Goa",
    "Kochi",
    "London",
    "New York",
    "San Francisco",
    "Singapore",
    "Tokyo",
    "Paris",
]

INTEREST_KEYWORDS = {
    "food": ["food", "eat", "dining", "lunch", "dinner", "brunch", "snacks", "street food"],
    "coffee": ["coffee", "cafe", "cafes", "chai", "tea"],
    "music": ["music", "acoustic", "vinyl", "jazz", "concert", "live music", "indie"],
    "walks": ["walk", "walks", "stroll", "park", "garden", "nature", "outdoors"],
    "books": ["book", "books", "bookstore", "bookstores", "reading", "library"],
    "art": ["art", "gallery", "museum", "exhibition", "culture", "heritage"],
}


def _dedupe_lower(items: List[str]) -> List[str]:
    seen = set()
    result = []
    for item in items:
        cleaned = item.strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def parse_start_time(
    explicit_start_time: Optional[str],
    *texts: Optional[str],
) -> Tuple[Optional[int], int]:
    """Extract an explicit start time (hour 0-23, minute 0-59) without confusing durations like '4 hours'."""

    def _parse_clock_str(val: str, allow_bare_24h: bool) -> Optional[Tuple[int, int]]:
        s = val.strip().lower()
        if not s:
            return None

        # Named times of day
        named = {
            "morning": (10, 0),
            "brunch": (11, 0),
            "lunch": (12, 30),
            "afternoon": (14, 0),
            "evening": (17, 0),
            "dinner": (19, 30),
            "night": (20, 0),
        }
        for keyword, hm in named.items():
            if re.search(rf"\b{keyword}\b", s):
                return hm

        # Explicit 12-hour clock with am/pm: "10am", "4:30 pm"
        m12 = re.search(r"\b(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(am|pm)\b", s)
        if m12:
            hr = int(m12.group(1))
            mn = int(m12.group(2) or 0)
            meridiem = m12.group(3)
            if meridiem == "am":
                hr = 0 if hr == 12 else hr
            else:
                hr = 12 if hr == 12 else hr + 12
            return hr, mn

        # 24-hour HH:MM (e.g. "14:30" or "from 10:00" in free-text)
        pattern_24 = (
            r"\b([01]?\d|2[0-3]):([0-5]\d)\b"
            if allow_bare_24h
            else r"\b(?:from|at|starting(?:\s+at)?)\s+([01]?\d|2[0-3]):([0-5]\d)\b"
        )
        m24 = re.search(pattern_24, s)
        if m24:
            return int(m24.group(1)), int(m24.group(2))

        if allow_bare_24h:
            bare = re.fullmatch(r"([01]?\d|2[0-3])", s)
            if bare:
                return int(bare.group(1)), 0

        return None

    if explicit_start_time:
        parsed = _parse_clock_str(explicit_start_time, allow_bare_24h=True)
        if parsed is not None:
            return parsed

    for text in texts:
        if text:
            parsed = _parse_clock_str(text, allow_bare_24h=False)
            if parsed is not None:
                return parsed

    return None, 0


def parse_available_time_to_minutes(text: Optional[str]) -> Tuple[Optional[int], Optional[str]]:
    """Parse a human time duration string like '4 hours' or '90 mins' into minutes."""
    if not text:
        return None, None
    raw = text.strip()
    lower = raw.lower()

    if "half day" in lower or "half-day" in lower:
        return 240, "4 hours"
    if "full day" in lower or "full-day" in lower:
        return 480, "8 hours"

    # Pattern like "2h 30m" or "2 hours 30 mins"
    hm_match = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\s*(?:and\s*)?(\d+)\s*(?:m|min|mins|minute|minutes)",
        lower,
    )
    if hm_match:
        hours = float(hm_match.group(1))
        mins = int(hm_match.group(2))
        total = int(round(hours * 60 + mins))
        return (total, hm_match.group(0)) if total > 0 else (None, None)

    hours_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b", lower)
    if hours_match:
        hours = float(hours_match.group(1))
        total = int(round(hours * 60))
        return (total, hours_match.group(0)) if total > 0 else (None, None)

    mins_match = re.search(r"(\d+)\s*(?:m|min|mins|minute|minutes)\b", lower)
    if mins_match:
        total = int(mins_match.group(1))
        return (total, mins_match.group(0)) if total > 0 else (None, None)

    return None, None


def _extract_budget_from_text(text: str) -> Tuple[Optional[float], str]:
    lower = text.lower()
    currency = "INR"
    if "$" in text or "usd" in lower or "dollar" in lower:
        currency = "USD"
    elif "€" in text or "eur" in lower or "euro" in lower:
        currency = "EUR"

    patterns = [
        r"(?:₹|rs\.?|inr|\$|€)\s*(\d+(?:,\d{3})*(?:\.\d+)?)",
        r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:rupees|rs|inr|dollars|usd|euros|eur)\b",
        r"budget\s*(?:is|of|:)?\s*(\d+(?:,\d{3})*(?:\.\d+)?)",
    ]
    for pattern in patterns:
        match = re.search(pattern, lower)
        if match:
            value = float(match.group(1).replace(",", ""))
            return value, currency
    return None, currency


def _extract_city_from_text(text: str) -> Optional[str]:
    lower = text.lower()
    for city in KNOWN_CITIES:
        if re.search(rf"\b{re.escape(city.lower())}\b", lower):
            return "Bangalore" if city.lower() == "bengaluru" else city

    in_match = re.search(r"\bin\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)\b", text)
    if in_match:
        candidate = in_match.group(1).strip()
        if candidate.lower() not in {"saturday", "sunday", "morning", "evening", "afternoon"}:
            return candidate
    return None


def _extract_energy_and_mood(mood: Optional[str], raw_text: Optional[str]) -> Tuple[Optional[str], str]:
    combined = " ".join(part for part in [mood, raw_text] if part).lower()
    low_markers = ["tired", "exhausted", "low", "chill", "relaxed", "calm", "quiet", "lazy", "peaceful", "unhurried"]
    high_markers = ["energetic", "active", "hype", "party", "adventurous", "upbeat", "pumped"]

    energy = "medium"
    if any(marker in combined for marker in low_markers):
        energy = "low"
    elif any(marker in combined for marker in high_markers):
        energy = "high"

    resolved_mood = mood
    if not resolved_mood and raw_text:
        for marker in low_markers + high_markers:
            if re.search(rf"\b{re.escape(marker)}\b", combined):
                resolved_mood = marker
                break
    return resolved_mood, energy


def _extract_constraints_and_diet(
    explicit_constraints: List[str],
    raw_text: Optional[str],
) -> Tuple[List[str], List[str], bool]:
    constraints = list(explicit_constraints)
    text = (raw_text or "").lower()

    if re.search(r"(?<!non-)(?<!non\s)\bvegan\b", text):
        constraints.append("vegan")
    elif re.search(r"(?<!non-)(?<!non\s)\bvegetarian\b|\bveg\b", text):
        constraints.append("vegetarian")

    if any(phrase in text for phrase in ["avoid crowd", "avoid crowded", "no crowd", "no crowds", "not crowded", "quiet"]):
        constraints.append("avoid crowded places")

    deduped = _dedupe_lower(constraints)
    lower_joined = " ".join(c.lower() for c in deduped)

    dietary: List[str] = []
    if re.search(r"(?<!non-)(?<!non\s)\bvegan\b", lower_joined):
        dietary.append("vegan")
    if re.search(r"(?<!non-)(?<!non\s)\bvegetarian\b|\bveg\b", lower_joined):
        dietary.append("vegetarian")

    avoid_crowds = any(
        token in lower_joined
        for token in ["avoid crowd", "avoid crowded", "no crowd", "not crowded", "quiet"]
    )
    return deduped, _dedupe_lower(dietary), avoid_crowds


def _apply_clarifications(payload: PlannerInput) -> PlannerInput:
    """Merge clarification answers into a copy of PlannerInput."""
    if not payload.clarifications:
        return payload

    updated = payload.model_copy(deep=True)
    extra_text_parts: List[str] = []

    for key, answer in payload.clarifications.items():
        ans = (answer or "").strip()
        if not ans:
            continue
        k_lower = key.lower()
        if "city" in k_lower or "where" in k_lower or "location" in k_lower:
            updated.city = updated.city or ans
        elif "budget" in k_lower or "spend" in k_lower or "cost" in k_lower or "money" in k_lower:
            parsed_val, _ = _extract_budget_from_text(ans)
            if parsed_val is not None:
                updated.budget = parsed_val
            else:
                num_match = re.search(r"\d+(?:\.\d+)?", ans.replace(",", ""))
                if num_match:
                    updated.budget = float(num_match.group(0))
        elif "time" in k_lower or "long" in k_lower or "hour" in k_lower or "duration" in k_lower:
            mins, _ = parse_available_time_to_minutes(ans)
            if mins is not None:
                updated.available_time = ans
            else:
                num_match = re.search(r"(\d+(?:\.\d+)?)", ans)
                if num_match:
                    updated.available_time = f"{num_match.group(1)} hours"
        elif "mood" in k_lower or "vibe" in k_lower:
            updated.mood = updated.mood or ans
        else:
            extra_text_parts.append(ans)

    if extra_text_parts:
        combined_extra = " ".join(extra_text_parts)
        updated.raw_text = f"{updated.raw_text or ''} {combined_extra}".strip()

    return updated


async def _try_llm_parse(raw_text: str) -> Optional[LLMExtractedPreferences]:
    """Use LangChain ChatCohere structured output to parse complex free-text preferences."""
    system_prompt = (
        "You extract Saturday outing preferences from user text into structured fields. "
        "Only include city, budget, available_time, mood, interests, and constraints that are "
        "explicitly stated or clearly implied. Leave unknown fields as null or empty lists."
    )
    user_prompt = f"Extract Saturday planning preferences from:\n{raw_text}"
    return await invoke_structured_output(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        schema=LLMExtractedPreferences,
        temperature=0.0,
    )


async def parse_user_preferences(
    payload: PlannerInput,
    use_llm: bool = True,
) -> ParsedPreferences:
    """Normalize structured or free-text planner input and detect missing critical fields."""
    merged = _apply_clarifications(payload)
    raw_text = (merged.raw_text or "").strip()

    llm_data: Optional[LLMExtractedPreferences] = None
    if use_llm and raw_text and (not merged.city or merged.budget is None or not merged.available_time):
        llm_data = await _try_llm_parse(raw_text)

    city = merged.city or (llm_data.city if llm_data else None)
    if not city and raw_text:
        city = _extract_city_from_text(raw_text)
    if isinstance(city, str):
        city = city.strip()
        if city.lower() == "bengaluru":
            city = "Bangalore"
        elif city and city.islower():
            city = city.title()

    budget = merged.budget
    currency = "INR"
    if budget is None and llm_data and llm_data.budget is not None:
        budget = float(llm_data.budget)
    if raw_text:
        extracted_budget, detected_currency = _extract_budget_from_text(raw_text)
        currency = detected_currency
        if budget is None:
            budget = extracted_budget

    time_str = merged.available_time or (llm_data.available_time if llm_data else None)
    available_minutes, available_time_label = parse_available_time_to_minutes(
        time_str if isinstance(time_str, str) else None
    )
    if available_minutes is None and raw_text:
        available_minutes, available_time_label = parse_available_time_to_minutes(raw_text)

    start_hour, start_minute = parse_start_time(
        merged.start_time,
        merged.available_time,
        raw_text,
    )

    mood_input = merged.mood or (llm_data.mood if llm_data else None)
    mood, energy_level = _extract_energy_and_mood(mood_input, raw_text)

    interests = list(merged.interests)
    if llm_data and llm_data.interests:
        interests.extend(llm_data.interests)
    if raw_text:
        lower_raw = raw_text.lower()
        for interest, keywords in INTEREST_KEYWORDS.items():
            if any(re.search(rf"\b{re.escape(kw)}\b", lower_raw) for kw in keywords):
                interests.append(interest)
    interests = _dedupe_lower(interests)

    raw_constraints = list(merged.constraints)
    if llm_data and llm_data.constraints:
        raw_constraints.extend(llm_data.constraints)
    constraints, dietary_preferences, avoid_crowds = _extract_constraints_and_diet(
        raw_constraints, raw_text
    )

    missing_fields: List[str] = []
    questions: List[str] = []
    if not city:
        missing_fields.append("city")
        questions.append("Which city will you be in this Saturday?")
    if budget is None:
        missing_fields.append("budget")
        questions.append("What is your approximate budget for the outing (e.g., ₹2000)?")
    if available_minutes is None:
        missing_fields.append("available_time")
        questions.append("How much time do you have free (e.g., 4 hours)?")

    # Keep clarifying prompts focused to 1-2 questions max
    questions = questions[:2]

    return ParsedPreferences(
        city=city or None,
        budget=budget,
        currency=currency,
        available_minutes=available_minutes,
        available_time_label=available_time_label,
        start_hour=start_hour,
        start_minute=start_minute,
        mood=mood,
        energy_level=energy_level,  # type: ignore[arg-type]
        interests=interests,
        constraints=constraints,
        dietary_preferences=dietary_preferences,
        avoid_crowds=avoid_crowds,
        needs_clarification=len(missing_fields) > 0,
        clarifying_questions=questions,
        missing_fields=missing_fields,
    )
