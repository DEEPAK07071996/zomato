"""HTTP entrypoint for health, filters, recommendations, and the web UI."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.data_store import RestaurantStore
from app.recommender import recommend, top_cuisine
from app.schemas import (
    FiltersResponse,
    HealthResponse,
    RecommendationRequest,
    RecommendationResponse,
)

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"

def _configure_logging() -> None:
    app_logger = logging.getLogger("app")
    app_logger.setLevel(logging.INFO)
    if not any(isinstance(handler, logging.StreamHandler) for handler in app_logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        app_logger.addHandler(handler)
    app_logger.propagate = False


_configure_logging()

store = RestaurantStore()


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.load()
    yield


app = FastAPI(title="Restaurant Recommendation API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://zomato-frontend-taupe.vercel.app"],
    allow_origin_regex=r"https://[\w.-]+\.vercel\.app",
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok" if store.ready else "not_ready",
        table_loaded=store.ready,
        row_count=store.row_count,
        detail=store.detail,
        budget_low_max=settings.budget_low_max,
        budget_medium_max=settings.budget_medium_max,
    )


@app.get("/filters", response_model=FiltersResponse)
def filters() -> FiltersResponse:
    _require_ready()
    return FiltersResponse(
        locations=store.locations,
        cuisines=store.cuisines,
        budgets=["low", "medium", "high"],
        rating_min=0,
        rating_max=5,
    )


@app.post("/recommendations", response_model=RecommendationResponse)
def recommendations(body: RecommendationRequest) -> RecommendationResponse:
    _require_ready()
    return recommend(store, body)


@app.get("/cuisines/top", response_model=RecommendationResponse)
def cuisine_top(
    cuisine: str = Query(min_length=1, max_length=80),
    limit: int = Query(default=10, ge=1, le=10),
) -> RecommendationResponse:
    _require_ready()
    text = cuisine.strip()
    if not text:
        raise HTTPException(status_code=422, detail="cuisine must not be empty")
    return top_cuisine(store, text, limit)


def _require_ready() -> None:
    if not store.ready:
        raise HTTPException(
            status_code=503,
            detail="Restaurant table is not loaded. Run scripts/prepare_data.py.",
        )


app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
