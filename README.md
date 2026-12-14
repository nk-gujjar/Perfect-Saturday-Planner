# Perfect Saturday Planner

**Live App:** https://perfect-saturday-planner-ino79rgkw-niteshs-projects-2d88481e.vercel.app

A full-stack, tool-using AI agent web application built with **Python + FastAPI + LangChain (`ChatCohere`)** that transforms structured preferences or free-text requests into a realistic, neighborhood-clustered, budget- and time-bounded Saturday itinerary—with live Server-Sent Events (SSE) observability.

## Architecture & Agent Design

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for system diagrams and [docs/PHASE_WISE_PLAN.md](docs/PHASE_WISE_PLAN.md) for the implementation breakdown.

### 6 Modular Agent Tools (`app/agent/tools/`)
1. **`parse_user_preferences`** (`parse_preferences.py`): Normalizes structured JSON, free-text (`ChatCohere` structured extraction + deterministic fallback), and `clarifications`. Detects missing `city`, `budget`, or `available_time` and triggers 1–2 clarifying questions instead of guessing.
2. **`get_activity_options`** (`get_activities.py`): Async geocoding via **OpenStreetMap Nominatim**, POI lookup via **Overpass API**, and Saturday forecast via **Open-Meteo** (`4.0s` strict timeouts), prioritizing indoor spots when rain is expected and merging with `app/data/curated_venues.py` on timeout or sparse results.
3. **`get_food_options`** (`get_food_options.py`): Queries Overpass (`diet:vegetarian` / `diet:vegan`) and curated dining spots filtered by dietary rules, budget ceiling, crowd avoidance, and energy level.
4. **`estimate_cost`** (`estimate_cost.py`): Deterministically sums food, activities, and intra-city transit (`₹0` walkable within the same neighborhood; `₹150` per neighborhood hop).
5. **`validate_plan`** (`validate_plan.py`): Deterministic guard checking budget, total duration + `20 min/hop` transit buffer, dietary compliance, crowd/energy compatibility, and neighborhood clustering. Triggers **1 self-correction retry** or **Graceful Low-Cost Fallback Mode** when constraints are impossible.
6. **`generate_final_plan`** (`generate_final_plan.py`): Synthesizes time-slotted stops, `"Why this fits you"` callouts, and honest trade-offs via `ChatCohere` (with deterministic fallback copy).

## Tech Stack
- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2, `httpx` (`AsyncClient`)
- **LLM:** LangChain `ChatCohere` (`langchain-cohere`, default model `command-a-03-2025`)
- **Frontend:** Vanilla HTML5 + Tailwind CSS (CDN) + Vanilla JS SSE consumer (`static/`)
- **Testing:** `pytest` + `pytest-asyncio` + FastAPI `TestClient`

## Local Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set your Cohere API key in `.env`:

```env
LLM_API_KEY=your_cohere_api_key_here
LLM_MODEL=command-a-03-2025
```

Start the server and open `http://localhost:8000` (or Swagger docs at `http://localhost:8000/docs`):

```bash
uvicorn app.main:app --reload
```

Run the test suite:

```bash
pytest -v
```

## Docker / Cloud Deployment (Render, Railway, Fly.io)

Build and run locally with Docker:

```bash
docker build -t perfect-saturday-planner .
docker run -p 8000:8000 -e LLM_API_KEY=your_cohere_api_key_here -e LLM_MODEL=command-a-03-2025 perfect-saturday-planner
```

For Render / Railway / Fly.io, deploy directly from this repository using the included `Dockerfile` and configure `LLM_API_KEY` (or `COHERE_API_KEY`) and `LLM_MODEL=command-a-03-2025` as environment variables.

## AI Tools Used During Build
Built iteratively using an AI coding agent (**Antigravity**) to scaffold the FastAPI SSE streaming architecture, implement deterministic Pydantic validation guards and `pytest` suites, and integrate `ChatCohere` with live OpenStreetMap and Open-Meteo APIs. All tool outputs, cost calculations, and constraint checks remain deterministic in Python so LLM responses are verified before reaching the user.
