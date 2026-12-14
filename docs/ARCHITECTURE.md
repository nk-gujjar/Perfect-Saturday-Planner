# Architecture — Perfect Saturday Planner Agent

## 1. System Overview & Design Goals

**Perfect Saturday Planner** is a hosted, full-stack AI agent web application built with **Python + FastAPI** that transforms structured preferences or free-text requests into a realistic, personalized, budget- and time-bounded Saturday itinerary.

### Core Architectural Principles
1. **True Tool-Use Agent (Not a Single Prompt):** An explicit multi-step Python orchestrator executes discrete, inspectable tools (`parse_user_preferences`, `get_activity_options`, `get_food_options`, `estimate_cost`, `validate_plan`, `generate_final_plan`) backed by **Pydantic v2** contracts and deterministic validation guards.
2. **Live Observability (Streaming Trace):** Every reasoning step, tool invocation, intermediate result, and validation retry streams to the UI in real time via **FastAPI `StreamingResponse` (Server-Sent Events)**.
3. **Real Data First, Resilient Fallback Second:** Uses async `httpx` calls to zero-key public APIs (**OpenStreetMap Nominatim + Overpass API** for real venues/parks/cafes and **Open-Meteo** for Saturday weather context) backed by a rich, curated fallback dataset (`app/data/curated_venues.py`) so the app never fails under API rate limits or obscure queries.
4. **2-Hour Build Simplicity:** Single-repository **Python 3.11+ & FastAPI** backend serving both the `/api/plan` SSE endpoint and a clean single-page web UI (`static/`), eliminating CORS issues and deploying as one lightweight service on Render, Railway, or Fly.io.

---

## 2. High-Level System Architecture

```mermaid
flowchart TB
    subgraph Client["Frontend (Served by FastAPI StaticFiles - HTML, Tailwind, Vanilla JS)"]
        UI["Input Modes: Guided Form / Raw JSON / Free-Text"]
        Clarify["Clarifying Question Card (when input is vague)"]
        Trace["Live Streaming Agent Trace Panel"]
        Plan["Itinerary & Trade-off View (Timeline + Cost + Fit Reasons)"]
    end

    subgraph Backend["FastAPI Backend (Python 3.11+ / Uvicorn)"]
        Router["API Router (POST /api/plan, GET /health)"]
        Pydantic["Pydantic v2 Request & Response Schemas"]
        Orch["Async Agent Orchestrator (Tool-Calling Loop + SSE Generator)"]
        Tools["Modular Agent Tools (app/agent/tools/)"]
        LLM["LLM Client (OpenAI / Gemini Async SDK - JSON Mode)"]
    end

    subgraph External["External APIs & Resilient Data Layer (httpx AsyncClient)"]
        Nom["Nominatim Geocoding API (City to Lat/Lon)"]
        OSM["OpenStreetMap Overpass API (Parks, Cafes, Music, Books)"]
        Weather["Open-Meteo API (Saturday Weather Forecast)"]
        Curated["Curated Local Venue Dataset (Resilient Fallback)"]
    end

    UI -->|"POST /api/plan (JSON payload)"| Router
    Clarify -->|"Resubmit with clarification answers"| Router
    Router -->|"Validate input"| Pydantic
    Pydantic --> Orch
    Orch <-->|"Structured Reasoning / Ranking"| LLM
    Orch -->|"Executes tools & yields SSE events"| Tools
    Tools -->|"4s timeout"| Nom
    Nom -->|"Bounding box / coords"| OSM
    Nom -->|"Coords"| Weather
    Tools -->|"Timeout / Sparse fallback"| Curated
    Orch -->|"SSE Stream: trace, clarify, final, error"| Client
```

---

## 3. Agent Decision & Self-Correction State Machine

The orchestrator never blindly trusts an LLM output. Every proposed itinerary passes through deterministic cost and rule checks, triggering an automatic revision or graceful fallback when constraints cannot be satisfied.

```mermaid
stateDiagram-v2
    [*] --> ParsePreferences: Receive PlannerInput

    ParsePreferences --> NeedsClarification: Missing city, budget, or time
    NeedsClarification --> [*]: Emit SSE clarify event (1-2 questions)

    ParsePreferences --> GatherContext: Preferences complete
    state GatherContext {
        [*] --> FetchWeatherAndActivities
        [*] --> FetchFoodOptions
        FetchWeatherAndActivities --> MergeResults
        FetchFoodOptions --> MergeResults
        MergeResults --> [*]
    }

    GatherContext --> ProposeCandidates: Candidate pool ready
    ProposeCandidates --> EstimateAndValidate: Run estimate_cost + validate_plan

    EstimateAndValidate --> GenerateFinalPlan: Validation passed
    EstimateAndValidate --> SelfCorrection: Validation failed (Attempt 1)

    state SelfCorrection {
        [*] --> DiagnoseIssues: Over budget / Over time / Crowd mismatch
        DiagnoseIssues --> ReviseSelection: Re-rank cheaper or closer venues
        ReviseSelection --> [*]
    }

    SelfCorrection --> ReValidate: Re-run estimate_cost + validate_plan
    ReValidate --> GenerateFinalPlan: Validation passed
    ReValidate --> GracefulFallbackMode: Still invalid (Attempt 2 - Impossible constraints)

    GracefulFallbackMode --> GenerateFinalPlan: Select free parks + budget street food
    GenerateFinalPlan --> [*]: Emit SSE final event (FinalPlan JSON)
```

---

## 4. Data Retrieval & Fallback Pipeline

To guarantee both **real-world accuracy** and **100% uptime**, `get_activity_options` and `get_food_options` follow a deterministic waterfall with strict timeouts:

```mermaid
flowchart LR
    Input["ParsedPreferences (City, Interests, Mood, Constraints, Budget)"] --> Geo["Nominatim Geocoder (4s timeout)"]
    Geo -->|"Success (lat, lon)"| ParallelFetch{"Async Parallel Fetch (asyncio.gather)"}
    Geo -->|"Timeout / Unknown City"| FallbackOnly["Use Curated Fallback / Archetype Mode"]

    ParallelFetch --> Overpass["Overpass API Query (Mapped OSM tags + diet tags)"]
    ParallelFetch --> Meteo["Open-Meteo Forecast (Temp & Rain %)"]

    Overpass -->|"200 OK & >= 3 matches"| Filter["Deterministic Filter (Crowd, Energy, Dietary, Price Tier)"]
    Overpass -->|"Timeout / 429 / < 3 matches"| MergeCurated["Merge with Curated Venue Store"]

    MergeCurated --> Filter
    FallbackOnly --> Filter
    Meteo -->|"Rain warning?"| Annotate["Attach Weather Context & Indoor Priority"]
    Filter --> Annotate
    Annotate --> Output["Ranked VenueCandidate List"]
```

---

## 5. Tech Stack

| Layer | Choice | Rationale |
| :--- | :--- | :--- |
| **Backend Framework** | **FastAPI + Uvicorn** (Python 3.11+) | Async-native, automatic OpenAPI docs, fast SSE streaming via `StreamingResponse`, clean dependency injection. |
| **Schemas & Config** | **Pydantic v2 + `pydantic-settings`** | Strict runtime type validation for user inputs, tool contracts, and LLM structured JSON outputs. |
| **HTTP & External APIs** | **`httpx` (`AsyncClient`)** | Non-blocking async requests with strict per-call timeouts to Nominatim, Overpass API, and Open-Meteo. |
| **LLM Integration** | **Official Python SDK (`openai` or `google-genai`)** | Async structured JSON generation / tool reasoning compatible with OpenAI, Gemini, or Groq endpoints. |
| **Frontend UI** | **HTML5 + Tailwind CSS (CDN) + Vanilla JS + Lucide** | Zero build step, served directly by FastAPI `StaticFiles`, consumes `POST /api/plan` SSE stream via `fetch().body.getReader()`. |
| **Testing** | **`pytest` + `pytest-asyncio` + `TestClient`** | Fast unit tests for deterministic cost/validation rules and mocked API failure scenarios. |
| **Hosting** | **Render / Railway / Fly.io (or Docker)** | Single `uvicorn app.main:app` process; live public HTTPS URL in minutes. |

---

## 6. Data Contracts & Pydantic Schemas

### 6.1 User Input Contract (`PlannerInput`)
The `POST /api/plan` endpoint accepts structured fields, free-text conversational input, or a hybrid payload with clarification answers:

```python
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class PlannerInput(BaseModel):
    # Mode A: Structured fields (matches assignment spec)
    city: Optional[str] = None              # e.g. "Bangalore"
    budget: Optional[float] = None          # e.g. 2000 (INR default for Indian cities)
    available_time: Optional[str] = None    # e.g. "4 hours"
    mood: Optional[str] = None              # e.g. "tired but wants to do something fun"
    interests: List[str] = Field(default_factory=list)    # e.g. ["food", "music", "walks"]
    constraints: List[str] = Field(default_factory=list)  # e.g. ["vegetarian", "avoid crowded places"]

    # Mode B: Conversational free-text + optional clarifying answers
    raw_text: Optional[str] = None
    clarifications: Dict[str, str] = Field(default_factory=dict)
```

### 6.2 Final Output Contract (`FinalPlan`)
```python
class PlanStop(BaseModel):
    order: int
    time_slot: str                          # e.g. "4:00 PM - 5:15 PM"
    duration_minutes: int
    title: str
    category: Literal["activity", "food", "walk", "music", "buffer"]
    neighborhood: str
    estimated_cost: float
    why_it_fits: str                        # Explicit tie-back to mood, interests, constraints
    trade_off_note: Optional[str] = None    # e.g. "Quieter edge of Indiranagar; 10-min auto ride"
    source: Literal["osm_live", "curated_fallback"]


class CostBreakdown(BaseModel):
    food: float
    activities: float
    local_transit: float
    total: float
    budget_limit: float
    within_budget: bool


class FinalPlan(BaseModel):
    status: Literal["success", "fallback", "needs_clarification"]
    clarifying_questions: List[str] = Field(default_factory=list)
    summary: str
    weather_context: Optional[str] = None
    stops: List[PlanStop] = Field(default_factory=list)
    cost_breakdown: Optional[CostBreakdown] = None
    validation_notes: List[str] = Field(default_factory=list)
    trade_offs: List[str] = Field(default_factory=list)
    fallback_reason: Optional[str] = None
```

---

## 7. Agent Tools & Orchestration Loop

Rather than a single monolithic prompt, the Python orchestrator executes a **stateful multi-tool async pipeline** where every tool invocation is timed, validated, and streamed to the frontend trace.

### 7.1 Tool Inventory (6 Modular Python Tools)

| # | Tool Name | Module | Responsibilities | Failure / Edge Handling |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `parse_user_preferences` | `parse_preferences.py` | Normalizes city, numeric budget, minutes available, mood energy level (`low`/`medium`/`high`), interests, and hard constraints (dietary, crowd avoidance). Merges `clarifications` if provided. | If critical info (`city`, `budget`, or `available_time`) is missing or ambiguous, returns `needs_clarification` with 1-2 targeted questions. |
| 2 | `get_activity_options` | `get_activities.py` | Geocodes city via Nominatim, fetches Overpass POIs (parks, bookstores, acoustic/vinyl cafes, quiet galleries) + Open-Meteo Saturday weather; filters out `high` crowd spots when avoiding crowds. | Catches `httpx.TimeoutException` / HTTP 429 after 4s, logs fallback in trace, and serves curated city/archetype options. |
| 3 | `get_food_options` | `get_food_options.py` | Queries Overpass (`amenity=cafe\|restaurant`, `diet:vegetarian=yes\|only`) + curated spots matching dietary constraints and remaining budget tier. | Strictly enforces `vegetarian`/`vegan` filters; falls back to verified curated dining spots if live OSM tags are sparse. |
| 4 | `estimate_cost` | `estimate_cost.py` | Deterministically sums food, activity entry/ticket, and intra-city transit (₹0 walkable same neighborhood, ₹120-₹200 per short auto hop). | Flags exact overage amount if `total > budget`. |
| 5 | `validate_plan` | `validate_plan.py` | Deterministic rule engine checking: (1) total duration + transit ≤ `available_minutes`, (2) total cost ≤ `budget`, (3) zero constraint violations (no loud clubs if tired/avoiding crowds; dietary match), (4) geographic clustering. | Returns `ValidationResult(valid=False, issues=[...])`, triggering **1 automatic self-correction retry** by the orchestrator. |
| 6 | `generate_final_plan` | `generate_final_plan.py` | Synthesizes the final time-slotted itinerary, per-stop `why_it_fits` explanations, honest `trade_offs`, and pacing notes via structured LLM output. | If validation still fails after retry (e.g., ₹100 for 6 hours), builds a **Graceful Fallback Plan** (free park walk + budget street chai + transparent explanation). |

### 7.2 Execution Sequence

```mermaid
sequenceDiagram
    participant U as Browser (Vanilla JS SSE Client)
    participant API as FastAPI (/api/plan)
    participant Orch as Agent Orchestrator
    participant Tools as Deterministic & Async Tools
    participant LLM as LLM Reasoner

    U->>API: POST /api/plan (PlannerInput JSON)
    API->>Orch: Start async stream_plan(input)
    Orch-->>U: SSE trace (parse_user_preferences running)
    Orch->>Tools: await parse_user_preferences(input)

    alt Input is vague
        Orch-->>U: SSE clarify (1-2 targeted questions)
    else Preferences complete
        par asyncio.gather (Parallel Async Fetch)
            Orch->>Tools: await get_activity_options(prefs)
            Orch->>Tools: await get_food_options(prefs)
        end
        Orch-->>U: SSE trace (Fetched X activities & Y food spots + weather)
        Orch->>LLM: Propose initial stop sequence + neighborhood cluster
        Orch->>Tools: estimate_cost(candidates)
        Orch->>Tools: validate_plan(candidates, prefs)

        alt Validation Fails (Over budget / Over time / Crowd mismatch)
            Orch-->>U: SSE trace (Validation issue detected -> adjusting plan)
            Orch->>LLM: Revise selection or trigger Low-Cost Fallback
            Orch->>Tools: estimate_cost + validate_plan (Re-check)
        end

        Orch->>Tools: await generate_final_plan(validated_context)
        Orch-->>U: SSE final (FinalPlan JSON)
    end
```

---

## 8. Failure Modes & Graceful Handling Strategy

1. **Impossible or Conflicting Constraints (Primary Demoable Failure Case):**
   - *Example:* `budget: 150`, `available_time: "6 hours"`, `interests: ["fine dining", "live concert"]`.
   - *Behavior:* `validate_plan` rejects paid venues; the orchestrator triggers **Zero/Low-Cost Fallback Mode** (public botanical gardens, free community/park walk, budget street food) and transparently explains the budget trade-off in `fallback_reason` and `trade_offs`.
2. **Vague / Incomplete Input:**
   - *Example:* `"I'm bored this Saturday, help!"`
   - *Behavior:* `parse_user_preferences` detects missing `city` / `budget` / `available_time` and emits a `clarify` SSE event with 1-2 quick-reply questions instead of hallucinating.
3. **External API Timeout / Rate Limit (`httpx.TimeoutException` or HTTP 429):**
   - *Behavior:* 4.0-second timeout on Nominatim/Overpass calls; cleanly catches transport errors, switches to `curated_fallback`, and surfaces `"Live map API slow — switched to verified local dataset"` in the trace.
4. **Unsupported / Unmapped City:**
   - *Behavior:* Nominatim geocodes any global city; if Overpass returns sparse results, the agent builds neighborhood-archetype recommendations clearly labeled as general suggestions rather than fabricated venue names.

---

## 9. Streaming Trace Protocol (SSE)

The `POST /api/plan` FastAPI endpoint returns `StreamingResponse(..., media_type="text/event-stream")` emitting newline-delimited SSE frames (`data: <json>\n\n`):

```json
{"type": "trace", "step": 1, "tool": "parse_user_preferences", "status": "running", "message": "Understanding your mood, constraints, and 4-hour window..."}
{"type": "trace", "step": 1, "tool": "parse_user_preferences", "status": "done", "duration_ms": 145, "summary": "Bangalore • ₹2000 • 4h • Low-energy / quiet • Veg"}
{"type": "trace", "step": 2, "tool": "get_activity_options", "status": "done", "duration_ms": 810, "summary": "Fetched 6 quiet parks & acoustic spots (OSM + curated)"}
{"type": "clarify", "questions": ["Which city will you be in this Saturday?", "What is your approximate budget?"]}
{"type": "final", "plan": {"status": "success", "summary": "...", "stops": []}}
```

This guarantees immediate visual feedback (< 200ms first event) and full transparency into every tool call, fallback trigger, and validation retry.

---

## 10. Repository Structure

```text
perfect-saturday-planner/
├── app/
│   ├── __init__.py
│   ├── main.py                       # FastAPI app initialization, CORS, StaticFiles mount
│   ├── config.py                     # Pydantic BaseSettings (.env config: LLM_API_KEY, model, timeouts)
│   ├── api/
│   │   ├── __init__.py
│   │   └── routes.py                 # GET /health, POST /api/plan (SSE StreamingResponse)
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── orchestrator.py           # Async multi-step agent loop + self-correction retry + SSE yields
│   │   ├── llm.py                    # Async LLM wrapper (OpenAI / Gemini compatible JSON calls)
│   │   ├── prompts.py                # System & synthesis prompts
│   │   ├── schemas.py                # Pydantic v2 contracts (PlannerInput, FinalPlan, TraceEvent)
│   │   └── tools/
│   │       ├── __init__.py
│   │       ├── parse_preferences.py  # Tool 1: Parse JSON/free-text + ambiguity check
│   │       ├── get_activities.py     # Tool 2: Async Nominatim/Overpass + Open-Meteo + fallback
│   │       ├── get_food_options.py   # Tool 3: Dietary & budget-filtered food search
│   │       ├── estimate_cost.py      # Tool 4: Deterministic cost & transit calculator
│   │       ├── validate_plan.py      # Tool 5: Budget, time, crowd & geography validator
│   │       └── generate_final_plan.py# Tool 6: Final itinerary, fit reasons & trade-offs
│   └── data/
│       ├── __init__.py
│       └── curated_venues.py         # Verified fallback venues (Bangalore + major cities)
├── static/
│   ├── index.html                    # Main UI (Input tabs, Live Trace, Itinerary & Trade-offs)
│   ├── app.js                        # Fetch SSE stream reader, Clarification flow, DOM rendering
│   └── styles.css                    # Custom animations & timeline styling (paired with Tailwind CDN)
├── tests/
│   ├── test_tools.py                 # Unit tests for cost, validation, and preference parsing
│   ├── test_fallback.py              # Mocked Overpass timeout & impossible budget fallback tests
│   └── test_api.py                   # FastAPI TestClient SSE stream integration tests
├── docs/
│   ├── ARCHITECTURE.md
│   └── PHASE_WISE_PLAN.md
├── Dockerfile                        # Production Uvicorn container for Render / Railway / Fly.io
├── requirements.txt                  # FastAPI, Uvicorn, Pydantic, httpx, openai/google-genai, pytest
├── .env.example
└── README.md
```
