"""FastAPI routes for health check and streaming Saturday planning."""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.agent.orchestrator import run_planner_stream
from app.agent.schemas import PlannerInput

router = APIRouter()


@router.get("/health", tags=["system"])
async def health_check() -> dict[str, str]:
    """Lightweight liveness check endpoint."""
    return {"status": "ok"}


@router.post("/api/plan", tags=["planner"])
async def create_saturday_plan(payload: PlannerInput) -> StreamingResponse:
    """Run the multi-step Saturday planner agent and stream SSE trace + final itinerary."""
    return StreamingResponse(
        run_planner_stream(payload),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
