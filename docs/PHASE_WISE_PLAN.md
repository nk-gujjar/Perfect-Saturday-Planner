# Phase-Wise Implementation Plan — Perfect Saturday Planner (Python + FastAPI)

**Target Total Build Time:** ~2 Hours (Strictly scoped for maximum product thinking, real tool orchestration, clean Python engineering, and live deployment)

---

## Timeline Overview

| Phase | Focus | Time Budget | Key Deliverable |
| :--- | :--- | :--- | :--- |
| **Phase 0** | Python & FastAPI Bootstrap | 10 mins | Virtualenv, `requirements.txt`, FastAPI skeleton, `/health` route, `.env` wired |
| **Phase 1** | Pydantic Schemas, Curated Data & Deterministic Tools | 25 mins | Pydantic v2 contracts + `parse_user_preferences`, `estimate_cost`, `validate_plan` + unit tests |
| **Phase 2** | Real Data Integration (`httpx`) & Failure Guards | 20 mins | Async OpenStreetMap Nominatim/Overpass + Open-Meteo calls with 4s timeout fallback |
| **Phase 3** | Agent Orchestrator & FastAPI SSE Endpoint | 25 mins | `POST /api/plan` `StreamingResponse`, `asyncio.gather` tool loop, validation retry |
| **Phase 4** | Frontend UI (Static SPA served by FastAPI) | 25 mins | Interactive Tailwind UI with 3 input tabs, live SSE trace, clarifying cards & timeline |
| **Phase 5** | Pytest QA, Deployment & Submission Docs | 15 mins | `pytest` verification, Render/Railway live URL, `README.md`, AI-usage summary |

---

## Phase 0: Python & FastAPI Bootstrap (0:00 – 0:10)

### Objectives
Set up a clean, dependency-pinned Python 3.11+ FastAPI repository ready for local hot-reload and one-command cloud deployment.

### Tasks
1. Create Python virtual environment and install dependencies in `requirements.txt`:
   - Core: `fastapi`, `uvicorn[standard]`, `pydantic>=2.0`, `pydantic-settings`, `httpx`
   - LLM SDK: `openai` (or `google-genai`)
   - Testing: `pytest`, `pytest-asyncio`
2. Create `.env.example` and `.env` with `LLM_API_KEY`, `LLM_BASE_URL` (optional for OpenAI-compatible providers like Groq/Gemini), and `LLM_MODEL`.
3. Scaffold `app/main.py` and `app/config.py` with `GET /health` and static file mounting.
4. Verify `uvicorn app.main:app --reload` boots cleanly on `http://localhost:8000`.

### Exit Criteria
- `GET http://localhost:8000/health` returns `{"status": "ok"}`.
- `GET http://localhost:8000/docs` renders interactive FastAPI Swagger UI.

---

## Phase 1: Pydantic Schemas, Curated Data & Deterministic Tools (0:10 – 0:35)

### Objectives
Build the backbone of the agent so all core logic and validation rules are isolated, strongly typed Python functions—not one giant prompt.

### Tasks
1. **Define Contracts (`app/agent/schemas.py`):**
   - `PlannerInput` (supports both exact assignment JSON and `raw_text`), `ParsedPreferences`, `VenueCandidate`, `PlanStop`, `CostBreakdown`, `ValidationResult`, `FinalPlan`, and `TraceEvent`.
2. **Build Curated Fallback Dataset (`app/data/curated_venues.py`):**
   - Add realistic, vibe-tagged venues for **Bangalore** (Indiranagar, Cubbon Park, Church Street, Jayanagar, Koramangala quiet pockets) plus general city archetypes.
   - Include metadata critical for realistic planning: `neighborhood`, `avg_cost`, `crowd_level` (`low` | `medium` | `high`), `energy_level` (`low` | `medium` | `high`), `dietary_tags` (`vegetarian`, `vegan`), `indoor_outdoor`, and `typical_duration_minutes`.
3. **Implement Core Tools (`app/agent/tools/`):**
   - `parse_preferences.py` (`parse_user_preferences`): Normalizes structured JSON or parses free-text via lightweight LLM structured JSON call. Detects missing `city`, `budget`, or `available_time` to trigger `needs_clarification`.
   - `estimate_cost.py` (`estimate_cost`): Sums food + activity + realistic intra-city transit estimates (₹0 if walkable within the same neighborhood, ₹120–₹200 per short auto hop).
   - `validate_plan.py` (`validate_plan`): Hard-checks budget ceiling, `total_duration + transit_buffer <= available_minutes`, dietary match (`vegetarian`), mood/crowd match (rejects `high` crowd if `avoid crowded places` is set), and neighborhood clustering.
4. **Write Initial Unit Tests (`tests/test_tools.py`):**
   - Test `estimate_cost` and `validate_plan` against over-budget, over-time, and crowd-mismatch inputs.

### Exit Criteria
- `pytest tests/test_tools.py` passes cleanly.
- `estimate_cost` and `validate_plan` deterministically catch invalid plans.

---

## Phase 2: Real Data Integration (`httpx`) & Failure Handling (0:35 – 0:55)

### Objectives
Deliver **"Real data instead of mocks"** and **"Graceful failure handling"** using async `httpx` with strict timeouts and deterministic fallbacks.

### Tasks
1. **Build `get_activity_options` (`app/agent/tools/get_activities.py`):**
   - Geocode `city` via **Nominatim** (`https://nominatim.openstreetmap.org/search`) with a custom `User-Agent` header and `timeout=4.0`.
   - Query **Overpass API** (`https://overpass-api.de/api/interpreter`) around the city bounding box for OSM tags mapped to user `interests` and `mood` (`leisure=park|garden` for walks, `amenity=cafe|music_venue|library|arts_centre`, `shop=books`).
   - Query **Open-Meteo** (`https://api.open-meteo.com/v1/forecast`) for Saturday temperature and precipitation probability so outdoor walks are swapped or warned if raining.
   - Filter unsuitable crowd/energy options and merge with `curated_venues.py` when Overpass returns sparse results or fails.
2. **Build `get_food_options` (`app/agent/tools/get_food_options.py`):**
   - Query Overpass for cafes/restaurants (`diet:vegetarian=yes|only` when vegetarian constraint is active), filtered by price tier vs. remaining budget, merged with curated verified dining spots.
3. **Implement Graceful Fallback Logic:**
   - **API failure:** Catch `httpx.TimeoutException` and `httpx.HTTPStatusError` (e.g., 429/504) and emit trace message `"Live OSM timed out — switched to curated local data"`.
   - **Zero-match / Impossible constraints:** Build a dedicated low/zero-cost fallback selector (free parks, scenic walks, budget street chai) when budget is too tight for paid activities/dining.
4. **Add Fallback Tests (`tests/test_fallback.py`):**
   - Mock `httpx` timeout and verify clean fallback without uncaught exceptions.

### Exit Criteria
- Running `get_activity_options` for `"Bangalore"` returns real Bangalore OSM venues + weather context, and cleanly falls back under simulated timeouts.

---

## Phase 3: Agent Orchestrator & FastAPI SSE Streaming Endpoint (0:55 – 1:20)

### Objectives
Wire all 6 tools into a genuine async Python agent loop with self-correction and real-time SSE trace streaming via FastAPI.

### Tasks
1. **Implement `generate_final_plan` (`app/agent/tools/generate_final_plan.py`):**
   - Uses async LLM client (`app/agent/llm.py`) with Pydantic JSON validation to sequence 2–4 geographically coherent stops, write specific `why_it_fits` explanations referencing mood/constraints, and articulate honest **trade-offs** (e.g., *"Chose a quiet courtyard cafe in Indiranagar over a live-band pub because you're tired and avoiding crowds; ₹150 under budget leaving buffer for an auto ride"*).
2. **Build Async Agent Orchestrator (`app/agent/orchestrator.py`):**
   - Implement `async def run_planner_stream(payload: PlannerInput) -> AsyncGenerator[str, None]`:
   - Step 1: Call `parse_user_preferences` -> if vague, yield `clarify` SSE event (1–2 questions) and stop.
   - Step 2: Run `get_activity_options` and `get_food_options` concurrently via `asyncio.gather`; yield trace events with counts & source (`osm_live` vs `curated_fallback`).
   - Step 3: Ask LLM to propose an initial candidate sequence from retrieved venues.
   - Step 4: Call `estimate_cost` and `validate_plan`.
   - Step 5 (**Self-Correction Loop**): If `validate_plan` returns `valid=False`, yield a trace warning (`"Plan exceeded budget by ₹350 — revising selection..."`) and re-run selection with tighter constraints or activate **Graceful Fallback Mode**.
   - Step 6: Call `generate_final_plan` and yield `final` SSE payload.
3. **Create `/api/plan` Route (`app/api/routes.py`):**
   - Return `StreamingResponse(run_planner_stream(payload), media_type="text/event-stream")` with `Cache-Control: no-cache` headers.

### Exit Criteria
- `curl -N -X POST http://localhost:8000/api/plan -H "Content-Type: application/json" -d '{"city":"Bangalore","budget":2000,"available_time":"4 hours"}'` streams step-by-step tool trace events and finishes with a validated `FinalPlan` JSON payload.

---

## Phase 4: Frontend UI — Input, Live Trace & Plan Display (1:20 – 1:45)

### Objectives
Build a clean, intuitive single-page web UI served directly by FastAPI (`static/index.html` + `static/app.js`) that showcases the agent's live reasoning and product craft.

### Tasks
1. **Input Panel (`static/index.html`):**
   - **Quick Presets** at the top:
     - *"Assignment Default (Bangalore, ₹2000, 4h, Tired)"*
     - *"Vague Prompt (Triggers Clarifying Qs)"*
     - *"Impossible Budget (₹150 — Triggers Fallback)"*
   - **3 Seamless Tabs:**
     1. **Guided Form** (City, Budget, Time, Mood, Interest chips, Constraint chips)
     2. **Free-Text Prompt** (Conversational input)
     3. **Raw JSON** (Lets evaluators paste the exact JSON test case directly)
2. **SSE Stream Consumer (`static/app.js`):**
   - Use `fetch('/api/plan', { method: 'POST', ... })` + `response.body.getReader()` + `TextDecoder` to parse live `data: {...}\n\n` SSE frames in real time.
3. **Live Streaming Trace Panel:**
   - Real-time collapsible timeline showing each tool called (`parse_user_preferences` -> `get_activity_options` -> `get_food_options` -> `estimate_cost` -> `validate_plan` -> `generate_final_plan`), status spinner/checkmark, latency in ms, and validation retries.
4. **Clarifying Question Card:**
   - Renders 1–2 concise questions when `clarify` event arrives, captures answers, and resubmits to `/api/plan` with `clarifications`.
5. **Itinerary & Trade-off View:**
   - Header summary + weather badge + status pill (`Verified Plan` or `Fallback Plan`).
   - Vertical timeline of stops with time slot, neighborhood, cost, source badge (`Live OSM` / `Curated`), **"Why this fits you"** callout, and **"Trade-off"** note.
   - Budget breakdown bar (`Food + Activities + Local Transit vs. Budget`).

### Exit Criteria
- Evaluators can open `http://localhost:8000`, click the Bangalore JSON preset (or enter free text), watch the live agent trace stream, and inspect the personalized itinerary.

---

## Phase 5: Pytest QA, Deployment & Submission Package (1:45 – 2:00)

### Objectives
Verify all required behaviors and failure cases via automated tests and on a live public URL, then finalize submission docs.

### Tasks
1. **Test 4 Verification Scenarios End-to-End (`pytest` + Manual Browser QA):**
   - **Happy Path (Assignment Payload):** Bangalore, ₹2000, 4h, tired, `["food", "music", "walks"]`, `["vegetarian", "avoid crowded places"]` -> realistic neighborhood-clustered plan, ≤ ₹2000, ≤ 4h, no crowded venues.
   - **Vague Input:** `"Plan something chill for me"` -> agent asks 1–2 clarifying questions, then generates plan on reply.
   - **Impossible Constraint / Failure Case:** `budget: 100` or `available_time: "30 mins"` -> `validate_plan` catches violation, trace shows self-correction, graceful fallback plan returned.
   - **Free-text Input:** `"I'm in Mumbai with 1500 rupees and 3 hours, want coffee and art, no crowds"` -> correctly parsed and planned.
2. **Deploy FastAPI Service (Render / Railway / Fly.io):**
   - Add `Dockerfile` (`uvicorn app.main:app --host 0.0.0.0 --port $PORT`), push repo to GitHub, configure `LLM_API_KEY`, and smoke-test the public HTTPS URL in an incognito browser.
3. **Write `README.md`:**
   - Live URL, architecture summary (referencing `docs/ARCHITECTURE.md`), tool list, local setup instructions (`python -m venv .venv`, `pip install -r requirements.txt`, `uvicorn app.main:app --reload`, `pytest`), and **2–3 lines on how AI tools were used during the build**.
4. **(Optional) Record <2-min Loom Demo:**
   - Show live URL -> run assignment JSON -> highlight streaming trace + trade-offs -> trigger vague/failure case.

### Exit Criteria
- `pytest` passes all unit, fallback, and API tests.
- Public hosted URL works without local setup.
- GitHub repo contains clean Python/FastAPI code, `docs/ARCHITECTURE.md`, `docs/PHASE_WISE_PLAN.md`, `Dockerfile`, and `README.md`.
